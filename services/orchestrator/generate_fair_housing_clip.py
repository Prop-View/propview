"""Regenerate fair_housing_audio/fair_housing_redirect.wav.

The Fair Housing redirect is the one thing in this system that replaces
the model's own speech with a recording, so the recording has to be the
same voice the caller has been listening to and the same words the
system prompt tells the model to say. Neither was true before this
script existed, because nothing generated the clip reproducibly:

- The committed clip measured **176 Hz**. The production voice (Kore,
  CLAUDE.md s26) speaks at 205-233 Hz in the committed `tool_*` clips.
  The clip predated the voice decision, so enforcement would have cut
  the agent off and answered in a different voice -- at the single most
  sensitive moment in the call.
- Its wording was a third independent copy of a sentence that also
  lives in fair_housing_filter.py and system_prompt.py.

So the text is imported from the filter rather than written here, and
the rendered pitch is checked against the tool clips the same way
generate_filler_clips.py checks the ack clips.

Run it whenever GEMINI_VOICE_NAME changes or COMPLIANT_REDIRECT_RESPONSE
is edited:

    cd services/orchestrator && python -u generate_fair_housing_clip.py

Needs a real GEMINI_API_KEY. Writes nothing on --dry-run.
"""

from __future__ import annotations

import argparse
import asyncio
import difflib
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "compliance"))

from arabic_text import normalize_arabic  # noqa: E402
from fair_housing_filter import COMPLIANT_REDIRECT_RESPONSE  # noqa: E402

from generate_filler_clips import (  # noqa: E402
    _reference_pitch_from_disk,
    _speak,
    _trim_silence,
    _write_wav,
    median_f0_hz,
)
from vocal_filler import SAMPLE_RATE_HZ  # noqa: E402

CLIP_PATH = Path(__file__).resolve().parent / "fair_housing_audio" / "fair_housing_redirect.wav"

# Wider than the ack clips' 35 Hz: this is a full sentence, which gives
# the model plenty of context to settle into the voice's register, so a
# render that still lands outside this is wrong rather than merely
# unlucky.
PITCH_TOLERANCE_HZ = 30
PITCH_ATTEMPTS = 3

# No ACK_DELIVERY_NOTE equivalent: this is an ordinary spoken sentence,
# not an interjection, and the default TTS instruction already asks for
# a natural phone-receptionist delivery. It should sound like the agent
# simply saying this, because that is what the caller must believe.

# Model used only to listen to what was actually rendered. Not the Live
# model -- this is a one-shot audio-in, text-out call.
TRANSCRIBE_MODEL = os.environ.get("GEMINI_TRANSCRIBE_MODEL", "gemini-3.8-flash")

# A render is rejected if its transcript drifts from the script by more
# than this. Both bounds matter and catch different failures: the word
# ratio catches a duplicated or dropped sentence (the first real render
# of this clip said "That's a fair housing rule I have to follow."
# twice, which the pitch check happily passed), while the similarity
# ratio catches substituted or improvised wording.
WORD_COUNT_TOLERANCE = 0.15
SIMILARITY_FLOOR = 0.80


def _words(text: str) -> list[str]:
    # Arabic is folded first: a transcriber drops the vowel marks and
    # hamzas the script carries, which is not a wording difference.
    return re.findall(r"[a-z0-9'\u0621-\u064A]+", normalize_arabic(text.lower()))


def _transcribe(pcm: bytes) -> str | None:
    """What the rendered audio actually says, or None if the check could
    not be run. Best-effort by design: GEMINI_TRANSCRIBE_MODEL returns
    503 under load often enough (CLAUDE.md s19) that a failure here must
    not block regenerating a clip."""
    import wave as _wave
    from io import BytesIO

    from google import genai
    from google.genai import types

    buffer = BytesIO()
    with _wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE_HZ)
        w.writeframes(pcm)
    try:
        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        response = client.models.generate_content(
            model=TRANSCRIBE_MODEL,
            contents=[
                types.Part.from_bytes(data=buffer.getvalue(), mime_type="audio/wav"),
                "Transcribe this audio verbatim. Output only the words spoken, nothing else.",
            ],
        )
        return (response.text or "").strip() or None
    except Exception as error:  # noqa: BLE001 -- advisory check, never fatal
        print(f"    (could not verify wording: {error})")
        return None


def _wording_matches(heard: str) -> tuple[bool, str]:
    spoken, script = _words(heard), _words(COMPLIANT_REDIRECT_RESPONSE)
    ratio = len(spoken) / len(script)
    similarity = difflib.SequenceMatcher(None, spoken, script).ratio()
    if abs(ratio - 1) > WORD_COUNT_TOLERANCE:
        return False, f"{len(spoken)} words vs {len(script)} scripted"
    if similarity < SIMILARITY_FLOOR:
        return False, f"only {similarity:.0%} similar to the script"
    return True, f"{similarity:.0%} match"


async def _generate(voice_name: str, model: str | None, dry_run: bool) -> int:
    print(f"text: {COMPLIANT_REDIRECT_RESPONSE!r}\n")
    if dry_run:
        print("--dry-run: nothing generated.")
        return 0

    reference = _reference_pitch_from_disk()
    if reference:
        print(f"reference pitch from tool_*.wav: {reference:.0f} Hz "
              f"(tolerance +/-{PITCH_TOLERANCE_HZ} Hz)\n")
    else:
        print("No tool_*.wav clips to compare against; skipping the pitch check.\n")

    best: tuple[float, bytes] | None = None
    for attempt in range(1, PITCH_ATTEMPTS + 1):
        pcm = _trim_silence(await _speak(COMPLIANT_REDIRECT_RESPONSE, voice_name, model))
        if not pcm:
            print(f"  attempt {attempt}: no audio returned")
            continue
        seconds = len(pcm) / 2 / SAMPLE_RATE_HZ
        hz = median_f0_hz(pcm)
        drift = abs(hz - reference) if (hz and reference) else 0.0
        measured = f"{hz:.0f} Hz ({drift:+.0f} off reference)" if (hz and reference) else "pitch unmeasurable"
        print(f"  attempt {attempt}: {seconds:.2f}s, {measured}")

        heard = _transcribe(pcm)
        if heard is not None:
            ok, detail = _wording_matches(heard)
            print(f"    heard: {heard!r}\n    wording: {detail}")
            if not ok:
                # Never keep a render that says the wrong thing, however
                # well it matches on pitch -- this clip is played to a
                # caller in place of the agent's own speech.
                print("    rejected: re-rendering")
                continue

        if best is None or drift < best[0]:
            best = (drift, pcm)
        if drift <= PITCH_TOLERANCE_HZ:
            break

    if best is None:
        print("\nNo acceptable render after "
              f"{PITCH_ATTEMPTS} attempts; clip NOT written (the existing one "
              "is left in place).", file=sys.stderr)
        return 1

    drift, pcm = best
    CLIP_PATH.parent.mkdir(parents=True, exist_ok=True)
    _write_wav(CLIP_PATH, pcm)
    print(f"\nwrote {CLIP_PATH}")
    if reference and drift > PITCH_TOLERANCE_HZ:
        # Written anyway: a missing clip means enforcement has nothing to
        # play at all, which is worse than one that is slightly off. But
        # it is flagged, because this clip interrupts the agent and a
        # mismatch is audible exactly when it matters most.
        print(f"WARNING: closest render was {drift:.0f} Hz off the reference. "
              f"Listen to it before relying on it, and re-run if it sounds "
              f"like a different speaker.", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--voice",
        default=os.environ.get("GEMINI_VOICE_NAME"),
        help="Prebuilt Gemini voice (default: $GEMINI_VOICE_NAME).",
    )
    parser.add_argument("--model", default=None, help="Override $GEMINI_LIVE_MODEL.")
    parser.add_argument("--dry-run", action="store_true", help="Print the text and exit.")
    args = parser.parse_args()

    if not args.voice and not args.dry_run:
        print(
            "Refusing to generate with Gemini's unnamed default voice: set "
            "GEMINI_VOICE_NAME or pass --voice, so the clip provably matches "
            "the voice the call actually uses.",
            file=sys.stderr,
        )
        return 2

    return asyncio.run(_generate(args.voice, args.model, args.dry_run))


if __name__ == "__main__":
    sys.exit(main())
