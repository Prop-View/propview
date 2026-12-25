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
import sys
import wave
from dataclasses import dataclass
from pathlib import Path

from livekit import rtc

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "compliance"))
from fair_housing_filter import RESIDENTS_REDIRECT_RESPONSE, RESIDENTS_REDIRECT_RESPONSE_AR  # noqa: E402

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

# The "who lives there" refusal for markets where US fair housing law does
# not apply. US/English calls keep fair_housing_audio/fair_housing_redirect.wav.
RESIDENTS_REDIRECT = SystemClip("residents_redirect", RESIDENTS_REDIRECT_RESPONSE)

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
    RESIDENTS_REDIRECT,
)

# ---------------------------------------------------------------------
# Arabic
# ---------------------------------------------------------------------
# Polite plural throughout, so no line assumes the caller's gender.
# DRAFT: written by a developer and not yet checked by a native speaker
# or a UAE lawyer. Bump OPENING_SCRIPT_VERSION_AR and re-render
# (`generate_system_clips.py --language ar`) after any edit.
OPENING_SCRIPT_VERSION_AR = "2026-12-17.ar.v1"
ARABIC_DIR = "ar"

_ARABIC_TEXTS: dict[str, str] = {
    OPENING.name: (
        "شكراً لاتصالكم. قبل أن نبدأ، نود إعلامكم بأنكم تتحدثون مع مساعد آلي يعمل بالذكاء الاصطناعي، "
        "وبأن هذه المكالمة تُحوَّل إلى نص مكتوب لنتمكن من مساعدتكم. "
        "إشعار الخصوصية متوفر عند الطلب، ويمكنكم طلب التحدث مع موظف في أي وقت."
    ),
    TRANSFER_CONNECTING.name: "بالتأكيد. سأحوّلكم الآن إلى أحد أعضاء فريقنا، يرجى الانتظار.",
    KILL_SWITCH_TRANSFER.name: "المساعد الآلي غير متاح حالياً. سأحوّلكم إلى أحد أعضاء فريقنا، يرجى الانتظار.",
    KILL_SWITCH_GOODBYE.name: "المساعد الآلي غير متاح حالياً. يرجى معاودة الاتصال بعد قليل. شكراً لكم، مع السلامة.",
    DURATION_WARNING.name: "للعلم، اقتربنا من نهاية الوقت المخصص لهذه المكالمة، فلنبدأ بإنهاء ما تبقى.",
    DURATION_END_TRANSFER.name: "انتهى الوقت المخصص لهذه المكالمة. سأحوّلكم إلى أحد أعضاء فريقنا، يرجى الانتظار.",
    DURATION_END_GOODBYE.name: "انتهى الوقت المخصص لهذه المكالمة. شكراً لاتصالكم، ويسعدنا اتصالكم في أي وقت. مع السلامة.",
    IDLE_PROMPT.name: "هل ما زلتم على الخط؟",
    IDLE_GOODBYE.name: "لم أسمع منكم شيئاً منذ فترة، لذلك سأنهي المكالمة الآن. يسعدنا اتصالكم في أي وقت. مع السلامة.",
    INJECTION_STEER.name: "يمكنني المساعدة فقط في الأسئلة عن العقارات والمعاينات والمواعيد. ما الذي تبحثون عنه اليوم؟",
    PAN_WARNING.name: "حفاظاً على أمانكم، يرجى عدم ذكر أرقام البطاقات أو الحسابات البنكية. نحن لا نستقبل أي مدفوعات في هذه المكالمة.",
    AI_IDENTITY_CORRECTION.name: "للتوضيح، أنا مساعد آلي يعمل بالذكاء الاصطناعي ولست شخصاً. يمكنني تحويلكم إلى أحد أعضاء فريقنا إن رغبتم.",
    RESIDENTS_REDIRECT.name: RESIDENTS_REDIRECT_RESPONSE_AR,
}


def localized(clip: SystemClip, language: str) -> SystemClip:
    """`clip` in the language the caller is using. Its name becomes
    "ar/<name>", which is also its path under system_audio/."""
    if language != "ar":
        return clip
    return SystemClip(f"{ARABIC_DIR}/{clip.name}", _ARABIC_TEXTS[clip.name])


ALL_ARABIC_CLIPS: tuple[SystemClip, ...] = tuple(localized(clip, "ar") for clip in ALL_CLIPS)


def opening_clips(call_language: str) -> tuple[SystemClip, ...]:
    """What plays before the agent speaks. An Arabic call plays the notice
    in both languages: nothing is known about the caller yet, and a
    disclosure they cannot understand discloses nothing."""
    if call_language == "ar":
        return (localized(OPENING, "ar"), OPENING)
    return (OPENING,)


def opening_version(call_language: str) -> str:
    if call_language == "ar":
        return f"{OPENING_SCRIPT_VERSION_AR}+{OPENING_SCRIPT_VERSION}"
    return OPENING_SCRIPT_VERSION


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
