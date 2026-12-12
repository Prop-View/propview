"""
Pre-rendered system announcements the orchestrator plays itself, in
place of (or ahead of) the model's own speech.

Why recordings and not the model: every one of these is something the
call *must* say, word for word, regardless of what the model decides --
the opening disclosure above all (PV-DISC-01). Instructing Gemini to say
a script verbatim is not deterministic (the generator script below has
caught Gemini duplicating and improvising sentences even when told to
read one), and a per-call TTS request would add latency and a new
failure dependency at the exact moment the call starts. A committed WAV
plays the same words every time, on the Gemini path and the fallback
path alike, because the orchestrator plays it and neither engine is
involved.

The texts below are the single source of truth. `system_audio/<name>.wav`
must be the spoken recording of each -- regenerate with
`python generate_system_clips.py` after editing any text here, and bump
OPENING_SCRIPT_VERSION whenever the opening's wording changes (it is
written into every consent record as the evidence of what was said).

None of the clips names the agency. Agency names are per-tenant and a
recording cannot carry one safely; the agency is named by the agent's
own greeting, which follows the opening immediately (system_prompt.py
owns that wording).
"""

from __future__ import annotations

import logging
import wave
from dataclasses import dataclass
from pathlib import Path

from livekit import rtc

logger = logging.getLogger("system_clips")

SYSTEM_AUDIO_DIR = Path(__file__).resolve().parent / "system_audio"
SAMPLE_RATE_HZ = 24000
FRAME_MS = 20
FRAME_SAMPLES = SAMPLE_RATE_HZ * FRAME_MS // 1000
FRAME_BYTES = FRAME_SAMPLES * 2

# Bump on ANY change to OPENING_DISCLOSURE's wording and re-render the
# clip. Stored in consent_records.evidence.opening_version.
OPENING_SCRIPT_VERSION = "2026-12-11.v1"

# "Transcribed", not "recorded": this system keeps no audio recording
# anywhere (no LiveKit egress is configured; only text transcripts reach
# Postgres). Saying "recorded" would be a false statement in the one
# sentence that exists to be truthful.
OPENING_DISCLOSURE = (
    "Thanks for calling. Before we start, please know that you're speaking "
    "with an automated AI assistant, and this call is transcribed so we can "
    "help you. Our privacy notice is available on request, and you can ask "
    "to speak with a person at any time."
)


@dataclass(frozen=True)
class SystemClip:
    name: str
    text: str

    @property
    def path(self) -> Path:
        return SYSTEM_AUDIO_DIR / f"{self.name}.wav"


OPENING = SystemClip("opening_disclosure", OPENING_DISCLOSURE)
TRANSFER_CONNECTING = SystemClip(
    "transfer_connecting", "Of course. I'm connecting you with a member of our team now, please hold."
)
KILL_SWITCH_TRANSFER = SystemClip(
    "ai_unavailable_transfer",
    "Our automated assistant isn't available right now. I'm connecting you with a member of our team, please hold.",
)
KILL_SWITCH_GOODBYE = SystemClip(
    "ai_unavailable_goodbye",
    "Our automated assistant isn't available right now. Please call back a little later. Thank you, goodbye.",
)
DURATION_WARNING = SystemClip(
    "duration_warning", "Just so you know, we're almost at the time limit for this call, so let's start wrapping up."
)
DURATION_END_TRANSFER = SystemClip(
    "duration_end_transfer",
    "We've reached the time limit for this call. I'm connecting you with a member of our team, please hold.",
)
DURATION_END_GOODBYE = SystemClip(
    "duration_end_goodbye",
    "We've reached the time limit for this call. Thank you for calling, and please call back any time. Goodbye.",
)
IDLE_PROMPT = SystemClip("idle_prompt", "Are you still there?")
IDLE_GOODBYE = SystemClip(
    "idle_goodbye",
    "I haven't heard anything for a while, so I'll end the call now. Please call back any time. Goodbye.",
)
INJECTION_STEER = SystemClip(
    "injection_steer",
    "I can only help with questions about our homes, viewings, and appointments. What can I help you find today?",
)
PAN_WARNING = SystemClip(
    "pan_warning",
    "For your security, please don't read out card or bank numbers. We never take payments on this call.",
)
AI_IDENTITY_CORRECTION = SystemClip(
    "ai_identity_correction",
    "Just to be clear, I'm an automated AI assistant, not a person. I can connect you with someone from our team if you'd like.",
)

ALL_CLIPS: tuple[SystemClip, ...] = (
    OPENING,
    TRANSFER_CONNECTING,
    KILL_SWITCH_TRANSFER,
    KILL_SWITCH_GOODBYE,
    DURATION_WARNING,
    DURATION_END_TRANSFER,
    DURATION_END_GOODBYE,
    IDLE_PROMPT,
    IDLE_GOODBYE,
    INJECTION_STEER,
    PAN_WARNING,
    AI_IDENTITY_CORRECTION,
)


def load_clip_pcm(path: Path) -> bytes | None:
    """The clip's PCM16 bytes, or None (logged) if it is missing or not
    24kHz mono 16-bit. Never raises: a missing announcement must degrade
    the call, not end it -- each caller decides what degrading means."""
    try:
        with wave.open(str(path), "rb") as audio_file:
            audio_format = (audio_file.getframerate(), audio_file.getnchannels(), audio_file.getsampwidth())
            if audio_format != (SAMPLE_RATE_HZ, 1, 2):
                logger.error("System clip %s has the wrong format %s", path.name, audio_format)
                return None
            return audio_file.readframes(audio_file.getnframes())
    except (FileNotFoundError, wave.Error, EOFError, OSError):
        logger.error("System clip %s is missing or unreadable", path)
        return None


async def play_pcm(source, pcm: bytes) -> None:
    """Capture `pcm` onto a LiveKit AudioSource in 20ms frames.

    capture_frame() blocks once the source's queue is full, so this runs
    at roughly real time after the first second; the last ~second is
    still queued when it returns (see wait_for_playout)."""
    for offset in range(0, len(pcm), FRAME_BYTES):
        frame_data = pcm[offset : offset + FRAME_BYTES]
        if len(frame_data) != FRAME_BYTES:
            break
        await source.capture_frame(
            rtc.AudioFrame(
                data=frame_data,
                sample_rate=SAMPLE_RATE_HZ,
                num_channels=1,
                samples_per_channel=FRAME_SAMPLES,
            )
        )


async def wait_for_playout(source, timeout_seconds: float = 3.0) -> None:
    """Best-effort wait until everything captured has actually been heard.
    Never raises -- a hang-up or transfer after a goodbye clip must still
    happen if this cannot be waited on."""
    import asyncio

    try:
        await asyncio.wait_for(source.wait_for_playout(), timeout=timeout_seconds)
    except Exception:  # noqa: BLE001 -- includes test doubles that are not awaitable
        pass
