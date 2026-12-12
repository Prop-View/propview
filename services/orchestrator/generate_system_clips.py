"""Regenerate system_audio/*.wav from the texts in system_clips.py.

Same method and the same safeguards as generate_fair_housing_clip.py,
for the same reason: these recordings replace or precede the agent's
own voice, so each must be (a) the production voice and (b) exactly the
scripted words. Every render is transcribed back and rejected if the
wording drifts, then pitch-checked against the committed tool_* clips.

    cd services/orchestrator
    python -u generate_system_clips.py --voice Kore            # all clips
    python -u generate_system_clips.py --voice Kore opening_disclosure
    python -u generate_system_clips.py --dry-run
    python -u generate_system_clips.py --engine say             # interim, macOS only

`--engine say` renders with macOS `say` (voice Samantha) instead of
Gemini. It exists because on 2026-12-11 the Gemini Live endpoint returned
HTTP 404 for every configured model on the available key, and a
deterministic disclosure in a different voice is far better than none.
It is an interim measure: those clips are audibly a different speaker
from the agent. Re-render with the Gemini engine as soon as a working
key is available.

Needs a real GEMINI_API_KEY. Re-run after editing any text in
system_clips.py (and bump OPENING_SCRIPT_VERSION if the opening changed)
or whenever GEMINI_VOICE_NAME changes.
"""

from __future__ import annotations

import argparse
import asyncio
import difflib
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

from generate_fair_housing_clip import PITCH_ATTEMPTS, PITCH_TOLERANCE_HZ, SIMILARITY_FLOOR, WORD_COUNT_TOLERANCE, _transcribe, _words
from generate_filler_clips import _reference_pitch_from_disk, _speak, _trim_silence, _write_wav, median_f0_hz
from system_clips import ALL_CLIPS, SAMPLE_RATE_HZ, SYSTEM_AUDIO_DIR, SystemClip


def _wording_matches(heard: str, script: str) -> tuple[bool, str]:
    spoken, scripted = _words(heard), _words(script)
    ratio = len(spoken) / max(1, len(scripted))
    similarity = difflib.SequenceMatcher(None, spoken, scripted).ratio()
    if abs(ratio - 1) > WORD_COUNT_TOLERANCE:
        return False, f"{len(spoken)} words vs {len(scripted)} scripted"
    if similarity < SIMILARITY_FLOOR:
        return False, f"only {similarity:.0%} similar to the script"
    return True, f"{similarity:.0%} match"


async def _render(clip: SystemClip, voice: str, model: str | None, reference: float | None) -> bool:
    print(f"\n{clip.name}: {clip.text!r}")
    best: tuple[float, bytes] | None = None
    for attempt in range(1, PITCH_ATTEMPTS + 1):
        try:
            pcm = _trim_silence(await _speak(clip.text, voice, model))
        except Exception as error:  # noqa: BLE001 -- report and move to the next clip
            print(f"  attempt {attempt}: failed: {error}")
            continue
        if not pcm:
            print(f"  attempt {attempt}: no audio returned")
            continue
        hz = median_f0_hz(pcm)
        drift = abs(hz - reference) if (hz and reference) else 0.0
        print(f"  attempt {attempt}: {len(pcm) / 2 / SAMPLE_RATE_HZ:.2f}s, "
              f"{f'{hz:.0f} Hz' if hz else 'pitch unmeasurable'}")
        heard = _transcribe(pcm)
        if heard is not None:
            ok, detail = _wording_matches(heard, clip.text)
            print(f"    heard: {heard!r}\n    wording: {detail}")
            if not ok:
                print("    rejected: re-rendering")
                continue
        if best is None or drift < best[0]:
            best = (drift, pcm)
        if drift <= PITCH_TOLERANCE_HZ:
            break
    if best is None:
        print("  NOT written: no acceptable render (existing file, if any, left in place)", file=sys.stderr)
        return False
    SYSTEM_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    _write_wav(clip.path, best[1])
    print(f"  wrote {clip.path.name}" + (f"  (WARNING: {best[0]:.0f} Hz off reference)" if best[0] > PITCH_TOLERANCE_HZ else ""))
    return True


SAY_VOICE = "Samantha"


def _render_with_say(clip: SystemClip) -> bool:
    """macOS `say` -> 24kHz mono PCM16 WAV via afconvert."""
    print(f"\n{clip.name} (say/{SAY_VOICE}): {clip.text!r}")
    with tempfile.TemporaryDirectory() as tmp:
        aiff = Path(tmp) / "clip.aiff"
        wav = Path(tmp) / "clip.wav"
        try:
            subprocess.run(["say", "-v", SAY_VOICE, "-o", str(aiff), clip.text], check=True)
            subprocess.run(
                ["afconvert", "-f", "WAVE", "-d", f"LEI16@{SAMPLE_RATE_HZ}", "-c", "1", str(aiff), str(wav)],
                check=True,
            )
        except (OSError, subprocess.CalledProcessError) as error:
            print(f"  NOT written: {error}", file=sys.stderr)
            return False
        with wave.open(str(wav), "rb") as rendered:
            pcm = rendered.readframes(rendered.getnframes())
    SYSTEM_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    _write_wav(clip.path, _trim_silence(pcm))
    print(f"  wrote {clip.path.name} ({len(pcm) / 2 / SAMPLE_RATE_HZ:.2f}s)")
    return True


async def _generate(clips: list[SystemClip], voice: str, model: str | None) -> int:
    reference = _reference_pitch_from_disk()
    failures = 0
    for clip in clips:
        if not await _render(clip, voice, model, reference):
            failures += 1
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", help="Clip names to render (default: all).")
    parser.add_argument("--voice", default=os.environ.get("GEMINI_VOICE_NAME"))
    parser.add_argument("--model", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--engine", choices=["gemini", "say"], default="gemini")
    args = parser.parse_args()

    by_name = {clip.name: clip for clip in ALL_CLIPS}
    unknown = [name for name in args.names if name not in by_name]
    if unknown:
        print(f"Unknown clip(s): {unknown}. Known: {sorted(by_name)}", file=sys.stderr)
        return 2
    clips = [by_name[name] for name in args.names] if args.names else list(ALL_CLIPS)

    if args.dry_run:
        for clip in clips:
            print(f"{clip.path.name:<32} <- {clip.text!r}")
        return 0
    if args.engine == "say":
        failures = sum(0 if _render_with_say(clip) else 1 for clip in clips)
        return 1 if failures else 0
    if not args.voice:
        print("Refusing to generate with Gemini's unnamed default voice: set GEMINI_VOICE_NAME or pass --voice.",
              file=sys.stderr)
        return 2
    failures = asyncio.run(_generate(clips, args.voice, args.model))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
