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

# Anchors a one-word clip to the register the voice uses in conversation.
# Without it the model reads an isolated interjection as a standalone
# exclamation, which lands well outside its own speaking pitch.
ACK_DELIVERY_NOTE = (
    " This line is a quiet back-channel murmur, the sound a listener makes "
    "in the middle of someone else's sentence. Keep it level and low-key, "
    "at exactly the pitch and volume of your ordinary speaking voice -- "
    "never bright, surprised, or exclaimed."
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

# Arabic sets, written to filler_audio/ar/ (`--language ar`).
TOOL_PHRASES_AR = [
    "لحظة من فضلكم، أتحقق من ذلك.",
    "ثوانٍ وأبحث لكم عن المعلومة.",
    "لحظة واحدة لأطلع على التفاصيل.",
    "دعوني أرى ما المتوفر لدينا.",
]
ACK_PHRASES_AR = ["نعم.", "تمام.", "طيب.", "واضح."]

# A lone interjection is the hardest thing here to render consistently.
# A whole sentence gives Gemini enough context to settle into the voice's
# normal register; "Okay." on its own does not, and the pitch of a 0.4s
# one-word clip drifts far more between renders than a 2s sentence does
# (the same per-generation variance that decided the Gacrux/Kore voice
# question). On the 2026-12-05 call one ack was audibly "a completely
# different voice" mid-conversation.
#
# Measured on the clips in use at the time: the acks spanned 179-289 Hz
# while the tool clips, which are full sentences in the same voice, sat
# at 205-245 Hz. So the ack set is checked against the register the tool
# clips establish, and an outlier is re-rendered rather than shipped.
ACK_PITCH_TOLERANCE_HZ = 35
ACK_PITCH_ATTEMPTS = 4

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


def median_f0_hz(pcm: bytes) -> float | None:
    """Median fundamental frequency, by autocorrelation over voiced
    frames. An objective stand-in for "does this sound like the same
    speaker" -- this script cannot listen to its own output, and a human
    only notices a mismatched clip once it has reached a real caller."""
    import array

    samples = array.array("h")
    samples.frombytes(pcm)
    if sys.byteorder == "big":
        samples.byteswap()

    window = int(SAMPLE_RATE_HZ * 0.04)
    hop = int(SAMPLE_RATE_HZ * 0.02)
    min_lag = int(SAMPLE_RATE_HZ / 400)  # 400 Hz ceiling
    max_lag = int(SAMPLE_RATE_HZ / 70)  # 70 Hz floor
    pitches = []
    for start in range(0, max(0, len(samples) - window), hop):
        frame = samples[start : start + window]
        energy = sum(v * v for v in frame) / len(frame)
        if energy < 2_000_000:
            continue  # unvoiced or silent -- no pitch to measure
        mean = sum(frame) / len(frame)
        centred = [v - mean for v in frame]
        best_lag, best = 0, 0.0
        for lag in range(min_lag, min(max_lag, len(centred) - 1)):
            score = sum(centred[i] * centred[i + lag] for i in range(0, len(centred) - lag, 2))
            if score > best:
                best, best_lag = score, lag
        if best_lag:
            pitches.append(SAMPLE_RATE_HZ / best_lag)
    if not pitches:
        return None
    pitches.sort()
    return pitches[len(pitches) // 2]


async def _speak(
    phrase: str, voice_name: str, model: str | None, is_ack: bool = False, language: str = "en"
) -> bytes:
    """One connect-speak-disconnect round trip. A fresh session per phrase
    keeps each clip free of conversational carry-over from the last one."""
    audio = bytearray()
    async with GeminiLiveSession(
        model=model,
        system_instruction=TTS_SYSTEM_INSTRUCTION + (ACK_DELIVERY_NOTE if is_ack else ""),
        voice_name=voice_name,
        # The client pins en-US by default; "" lets it read Arabic.
        language_code="" if language == "ar" else None,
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


async def _generate(
    kinds: list[str], voice_name: str, model: str | None, dry_run: bool, language: str = "en"
) -> int:
    sets = {
        "tool": (TOOL_PREFIX, TOOL_PHRASES_AR if language == "ar" else TOOL_PHRASES),
        "ack": (ACK_PREFIX, ACK_PHRASES_AR if language == "ar" else ACK_PHRASES),
    }
    failures = 0
    reference_hz: float | None = None
    for kind in kinds:
        prefix, phrases = sets[kind]
        is_ack = kind == "ack"
        if is_ack and not dry_run:
            reference_hz = reference_hz or _reference_pitch_from_disk()
            if reference_hz is None:
                print("  (no tool clips to set a reference pitch -- acks generated unchecked)")
            else:
                print(f"  reference pitch {reference_hz:.0f} Hz (+/-{ACK_PITCH_TOLERANCE_HZ})")
        rendered: list[float] = []
        for index, phrase in enumerate(phrases, start=1):
            path = (FILLER_DIR / "ar" if language == "ar" else FILLER_DIR) / f"{prefix}{index}.wav"
            path.parent.mkdir(parents=True, exist_ok=True)
            if dry_run:
                print(f"  would write {path.name:<16} <- {phrase!r}")
                continue

            # An ack that lands outside the voice's conversational
            # register is re-rendered: pitch varies between renders, so
            # another attempt is a real chance at a better one.
            attempts = ACK_PITCH_ATTEMPTS if (is_ack and reference_hz) else 1
            best_pcm, best_hz, best_miss = None, None, None
            error: Exception | None = None
            for attempt in range(1, attempts + 1):
                try:
                    pcm = _trim_silence(await _speak(phrase, voice_name, model, is_ack=is_ack, language=language))
                except Exception as exc:  # one bad phrase should not lose the rest
                    error = exc
                    break
                if not pcm:
                    continue
                hz = median_f0_hz(pcm)
                miss = abs(hz - reference_hz) if (hz and reference_hz) else 0.0
                if best_miss is None or miss < best_miss:
                    best_pcm, best_hz, best_miss = pcm, hz, miss
                if miss <= ACK_PITCH_TOLERANCE_HZ:
                    break
                print(f"    {path.name} attempt {attempt}: {hz:.0f} Hz, {miss:.0f} Hz off -- re-rendering")

            if error is not None:
                print(f"  FAILED {path.name}: {error}")
                failures += 1
                continue
            if not best_pcm:
                print(f"  FAILED {path.name}: Gemini returned no audio")
                failures += 1
                continue

            _write_wav(path, best_pcm)
            seconds = len(best_pcm) / 2 / SAMPLE_RATE_HZ
            pitch_note = f"{best_hz:5.0f} Hz" if best_hz else "  -- Hz"
            flag = ""
            if best_miss and best_miss > ACK_PITCH_TOLERANCE_HZ:
                # Kept, because a missing clip is worse than a mismatched
                # one -- but said plainly, so it gets listened to.
                flag = f"  <-- still {best_miss:.0f} Hz off, check by ear"
            print(f"  {path.name:<16} {seconds:5.2f}s  {pitch_note}  {phrase!r}{flag}")
            if best_hz:
                rendered.append(best_hz)

        if kind == "tool" and rendered:
            rendered.sort()
            reference_hz = rendered[len(rendered) // 2]
    return failures


def _reference_pitch_from_disk() -> float | None:
    """The tool clips are full sentences in the same voice, so they show
    what its ordinary speaking register actually is."""
    pitches = []
    for path in sorted(FILLER_DIR.glob(f"{TOOL_PREFIX}*.wav")):
        with wave.open(str(path), "rb") as w:
            hz = median_f0_hz(w.readframes(w.getnframes()))
        if hz:
            pitches.append(hz)
    if not pitches:
        return None
    pitches.sort()
    return pitches[len(pitches) // 2]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--voice",
        default=os.environ.get("GEMINI_VOICE_NAME"),
        help="Prebuilt Gemini voice (default: $GEMINI_VOICE_NAME). See PREBUILT_VOICES.",
    )
    parser.add_argument("--model", default=None, help="Override $GEMINI_LIVE_MODEL.")
    parser.add_argument("--kind", choices=["tool", "ack", "both"], default="both")
    parser.add_argument("--language", choices=["en", "ar"], default="en")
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
    failures = asyncio.run(_generate(kinds, args.voice, args.model, args.dry_run, args.language))
    if failures:
        print(f"\n{failures} clip(s) failed -- re-run to retry just those.", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
