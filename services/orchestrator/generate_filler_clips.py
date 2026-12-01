"""Regenerate the vocal-filler clips in the agent's own Gemini voice.

Why this exists
---------------
`vocal_filler.py` plays pre-recorded audio straight onto the LiveKit
`AudioSource` to mask latency. The original clips were produced with
macOS `say` -- a noticeably different speaker from Gemini's own TTS
voice. That was tolerable when filler only ever covered a ~1s tool call
*after* the agent had already begun responding, but it stops being
tolerable once filler is the **first** thing a caller hears back (see
`ack_*` below): a stranger's voice answering you, then the real agent
taking over, sounds worse than the silence it replaced.

So: generate them with the same prebuilt voice the live call uses, via a
one-shot `send_text()` turn per phrase. Gemini Live emits 24kHz mono
PCM16, which is exactly `vocal_filler.SAMPLE_RATE_HZ` -- no resampling.

This is a build-time script, not a runtime path. Filler is deliberately
pre-recorded rather than synthesized live, because synthesizing on demand
would itself cost the latency the filler is there to hide.

Usage
-----
    cd services/orchestrator
    python generate_filler_clips.py                 # uses GEMINI_VOICE_NAME
    python generate_filler_clips.py --voice Sulafat
    python generate_filler_clips.py --kind ack      # only the short acks
    python generate_filler_clips.py --dry-run       # show what it would write

Re-run this whenever `GEMINI_VOICE_NAME` changes for production. The clips
are committed, so a deploy never depends on a Gemini call succeeding.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gemini-client"))

from gemini_live_client import AudioChunk, GeminiLiveSession, TurnComplete  # noqa: E402

from vocal_filler import ACK_PREFIX, FILLER_DIR, SAMPLE_RATE_HZ, TOOL_PREFIX  # noqa: E402

# Gemini is a conversational model, not a TTS endpoint -- without a hard
# instruction it answers the phrase instead of reading it.
TTS_SYSTEM_INSTRUCTION = (
    "You are a text-to-speech engine, not a conversational assistant. "
    "The user message is a script. Speak it aloud exactly as written, once, "
    "with a warm, natural, unhurried phone-receptionist delivery. "
    "Do not greet, acknowledge, explain, answer, add words, or omit words. "
    "Say only the script."
)

# Played when a *tool call* runs long. The agent has already started the
# turn, so these can commit to an action ("let me check").
TOOL_PHRASES = [
    "Let me check that for you.",
    "One moment while I look that up.",
    "Sure, give me just a second to pull that up.",
    "Let me take a look at what we have.",
]

# Played when Gemini is simply slow to begin responding at all. The agent
# does not yet know what the answer is -- or even whether a tool is
# involved -- so these must be pure acknowledgements. Anything that
# promises an action would be a lie if Gemini comes back with a question.
# Short on purpose: this is a bridge, not an utterance.
ACK_PHRASES = [
    "Mm-hmm.",
    "Okay.",
    "Right.",
    "Got it.",
]

# A sample counts as silence below this absolute PCM16 amplitude (~0.3% of
# full scale). Gemini pads turns with near-silence; for an ack clip that
# padding is dead air at exactly the moment latency is the problem.
SILENCE_THRESHOLD = 100
SILENCE_PAD_MS = 40  # keep a little, so the clip does not start clipped


def _trim_silence(pcm: bytes) -> bytes:
    import array

    samples = array.array("h")
    samples.frombytes(pcm)
    if sys.byteorder == "big":
        samples.byteswap()

    loud = [i for i, s in enumerate(samples) if abs(s) > SILENCE_THRESHOLD]
    if not loud:
        return pcm  # all quiet -- caller will see the duration and judge

    pad = SAMPLE_RATE_HZ * SILENCE_PAD_MS // 1000
    start = max(0, loud[0] - pad)
    end = min(len(samples), loud[-1] + pad)
    trimmed = samples[start:end]
    if sys.byteorder == "big":
        trimmed.byteswap()
    return trimmed.tobytes()


async def _speak(phrase: str, voice_name: str, model: str | None) -> bytes:
    """One connect-speak-disconnect round trip. A fresh session per phrase
    keeps each clip free of conversational carry-over from the last one."""
    audio = bytearray()
    async with GeminiLiveSession(
        model=model,
        system_instruction=TTS_SYSTEM_INSTRUCTION,
        voice_name=voice_name,
    ) as session:
        await session.send_text(phrase)
        async for event in session.receive_events():
            if isinstance(event, AudioChunk):
                audio.extend(event.data)
            elif isinstance(event, TurnComplete):
                break
    return bytes(audio)


def _write_wav(path: Path, pcm: bytes) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE_HZ)
        w.writeframes(pcm)


async def _generate(kinds: list[str], voice_name: str, model: str | None, dry_run: bool) -> int:
    sets = {
        "tool": (TOOL_PREFIX, TOOL_PHRASES),
        "ack": (ACK_PREFIX, ACK_PHRASES),
    }
    failures = 0
    for kind in kinds:
        prefix, phrases = sets[kind]
        for index, phrase in enumerate(phrases, start=1):
            path = FILLER_DIR / f"{prefix}{index}.wav"
            if dry_run:
                print(f"  would write {path.name:<16} <- {phrase!r}")
                continue
            try:
                pcm = _trim_silence(await _speak(phrase, voice_name, model))
            except Exception as exc:  # one bad phrase should not lose the rest
                print(f"  FAILED {path.name}: {exc}")
                failures += 1
                continue
            if not pcm:
                print(f"  FAILED {path.name}: Gemini returned no audio")
                failures += 1
                continue
            _write_wav(path, pcm)
            seconds = len(pcm) / 2 / SAMPLE_RATE_HZ
            print(f"  {path.name:<16} {seconds:5.2f}s  {phrase!r}")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--voice",
        default=os.environ.get("GEMINI_VOICE_NAME"),
        help="Prebuilt Gemini voice (default: $GEMINI_VOICE_NAME). See PREBUILT_VOICES.",
    )
    parser.add_argument("--model", default=None, help="Override $GEMINI_LIVE_MODEL.")
    parser.add_argument("--kind", choices=["tool", "ack", "both"], default="both")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not args.voice and not args.dry_run:
        print(
            "Refusing to generate with Gemini's unnamed default voice: set "
            "GEMINI_VOICE_NAME or pass --voice, so the clips provably match "
            "the voice the call actually uses.",
            file=sys.stderr,
        )
        return 2

    kinds = ["tool", "ack"] if args.kind == "both" else [args.kind]
    FILLER_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Voice: {args.voice}  ->  {FILLER_DIR}")
    failures = asyncio.run(_generate(kinds, args.voice, args.model, args.dry_run))
    if failures:
        print(f"\n{failures} clip(s) failed -- re-run to retry just those.", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
