"""Generate one spoken sample per Gemini prebuilt voice, to choose from by ear.

Why this exists
---------------
`GEMINI_VOICE_NAME` picks one of Gemini's 30 prebuilt voices, and Google
documents each only by a single word (`Warm`, `Firm`, `Breezy`...). Those
words are not enough to choose a voice a stranger will trust on a phone
call about the largest purchase of their life, and **Google does not
publish a gender for any of them** -- the only way to know how a voice
reads is to listen to it saying this agency's own words.

So: one short, realistic receptionist turn per voice, same script and
same delivery instruction throughout, so the only variable is the voice
itself. Written to `voice_samples/<Voice>-<Descriptor>.wav`.

This is a selection aid, not a runtime path, and not the filler-clip
generator -- that one is `../orchestrator/generate_filler_clips.py`, and
it must be re-run after changing `GEMINI_VOICE_NAME`, or the filler clips
will be in the *old* voice while the agent speaks in the new one.

Usage
-----
    cd services/gemini-client
    python generate_voice_samples.py                    # the shortlist
    python generate_voice_samples.py --all              # all 30
    python generate_voice_samples.py --voices Kore Leda
    python generate_voice_samples.py --list             # no API calls

Needs GEMINI_API_KEY in the environment. Each voice is one short Live
session; `--all` is 30 of them.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import wave
from pathlib import Path

from gemini_live_client import PREBUILT_VOICES, AudioChunk, GeminiLiveSession, TurnComplete

SAMPLE_RATE_HZ = 24000  # Gemini Live's native output rate
OUTPUT_DIR = Path(__file__).resolve().parent / "voice_samples"

# Gemini is conversational by default -- without a hard instruction it
# answers the script instead of performing it. The delivery notes are the
# brief a real agency would give a receptionist.
SYSTEM_INSTRUCTION = (
    "You are a text-to-speech engine, not a conversational assistant. "
    "The user message is a script. Speak it aloud exactly as written, once. "
    "Delivery: warm and welcoming, confident and reassuring, the voice of an "
    "experienced real estate agent a caller immediately trusts. Unhurried, "
    "friendly, never salesy or breathless. "
    "Do not greet, acknowledge, explain, answer, add words, or omit words. "
    "Say only the script."
)

# Long enough to judge warmth and pacing, and deliberately real work: a
# greeting, a spoken number (voices differ a lot on these), and a close.
SCRIPT = (
    "Thanks for calling Austin Realty, this is Natasha. "
    "I'd be glad to help you find the right home. "
    "There's a three bedroom in Round Rock at four hundred and twenty thousand "
    "that just came on the market, and I think it's worth a look. "
    "Would you like me to tell you a bit more about it?"
)

# A starting point for a female-sounding agent voice, not an authority.
# Google publishes no gender for these, so this reflects how they are
# commonly perceived plus the descriptors that suit a warm, confident
# agency voice. Confirm by ear, and use --all if none of these land.
FEMALE_LEANING_SHORTLIST = [
    "Sulafat",      # Warm
    "Achernar",     # Soft
    "Vindemiatrix",  # Gentle
    "Despina",      # Smooth
    "Autonoe",      # Bright
    "Aoede",        # Breezy
    "Callirrhoe",   # Easy-going
    "Erinome",      # Clear
    "Kore",         # Firm
    "Leda",         # Youthful
    "Laomedeia",    # Upbeat
    "Gacrux",       # Mature
    "Pulcherrima",  # Forward
    "Zephyr",       # Bright
]


async def _speak(voice_name: str, model: str | None) -> bytes:
    """One connect-speak-disconnect round trip, so no sample inherits
    conversational state from the one before it."""
    audio = bytearray()
    async with GeminiLiveSession(
        model=model,
        system_instruction=SYSTEM_INSTRUCTION,
        voice_name=voice_name,
    ) as session:
        await session.send_text(SCRIPT)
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


async def _generate(voices: list[str], model: str | None) -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    failures = 0
    for index, voice in enumerate(voices, start=1):
        descriptor = PREBUILT_VOICES.get(voice, "?")
        path = OUTPUT_DIR / f"{voice}-{descriptor}.wav"
        try:
            pcm = await _speak(voice, model)
        except Exception as exc:  # one bad voice must not lose the rest
            print(f"  [{index}/{len(voices)}] FAILED {voice}: {exc}", flush=True)
            failures += 1
            continue
        if not pcm:
            print(f"  [{index}/{len(voices)}] FAILED {voice}: no audio returned", flush=True)
            failures += 1
            continue
        _write_wav(path, pcm)
        seconds = len(pcm) / 2 / SAMPLE_RATE_HZ
        print(f"  [{index}/{len(voices)}] {path.name:<28} {seconds:5.2f}s", flush=True)
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="All 30 prebuilt voices.")
    parser.add_argument("--voices", nargs="+", metavar="NAME", help="Specific voices.")
    parser.add_argument("--model", default=None, help="Override $GEMINI_LIVE_MODEL.")
    parser.add_argument("--list", action="store_true", help="Print the voices and exit.")
    args = parser.parse_args()

    if args.list:
        for name, descriptor in sorted(PREBUILT_VOICES.items()):
            mark = "*" if name in FEMALE_LEANING_SHORTLIST else " "
            print(f" {mark} {name:<16} {descriptor}")
        print("\n* = in the default shortlist (perception, not documented gender)")
        return 0

    if args.voices:
        voices = args.voices
        unknown = [v for v in voices if v not in PREBUILT_VOICES]
        if unknown:
            print(f"Not in PREBUILT_VOICES: {unknown} -- see --list", file=sys.stderr)
            return 2
    elif args.all:
        voices = sorted(PREBUILT_VOICES)
    else:
        voices = FEMALE_LEANING_SHORTLIST

    if "GEMINI_API_KEY" not in os.environ:
        print("GEMINI_API_KEY is not set.", file=sys.stderr)
        return 2

    print(f"{len(voices)} voice(s) -> {OUTPUT_DIR}", flush=True)
    failures = asyncio.run(_generate(voices, args.model))
    if failures:
        print(f"\n{failures} failed -- re-run with --voices to retry just those.", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
