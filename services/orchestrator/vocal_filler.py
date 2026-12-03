"""
PROP-305: Interactive Vocal Filler generator.

Masks tool-call latency (DB queries, calendar lookups, etc.) with natural
filler speech, per the plan's threshold of calls expected to exceed 500ms.
Plays a pre-recorded clip directly onto the agent's LiveKit
`AudioSource` -- bypassing Gemini entirely, since Gemini itself is
synchronously blocked waiting for the function response for the duration
of the tool call and can't simultaneously generate other speech in that
same turn (there is no "say something while you wait" affordance in the
function-calling protocol `gemini_live_client.py` uses).

Clips are pre-recorded, not generated live via TTS: generating filler
audio on the fly would itself take real time, defeating the entire point
of a fast, guaranteed-available filler. They're bundled as 24kHz mono
PCM16 WAV (matching `orchestrator.py`'s `GEMINI_OUTPUT_RATE_HZ`) so they
capture directly onto the same `AudioSource` Gemini's own audio uses, no
resampling needed.

Two clip sets, distinguished by filename prefix, because they are played
at different moments and must say different things:

* ``tool_*`` -- a tool call is running long. The agent has already begun
  its turn, so these can commit to an action ("let me check that").
* ``ack_*``  -- Gemini has not started responding at all yet. Nothing is
  known about the answer, or even whether a tool is involved, so these
  are pure acknowledgements ("mm-hmm", "okay"). A clip promising an
  action here would be a lie if Gemini comes back with a question.

Both sets are generated in the call's own Gemini voice by
``generate_filler_clips.py`` -- see that script for why matching the
voice matters more for ``ack_*`` than it ever did for ``tool_*``.
"""

from __future__ import annotations

import array
import asyncio
import logging
import random
import sys
import wave
from pathlib import Path
from typing import Callable

from livekit import rtc

logger = logging.getLogger("orchestrator.vocal_filler")

FILLER_DIR = Path(__file__).resolve().parent / "filler_audio"
SAMPLE_RATE_HZ = 24000
FRAME_MS = 20
SAMPLES_PER_FRAME = SAMPLE_RATE_HZ * FRAME_MS // 1000
BYTES_PER_FRAME = SAMPLES_PER_FRAME * 2  # 16-bit mono

TOOL_PREFIX = "tool_"
ACK_PREFIX = "ack_"


def _apply_gain(pcm: bytes, gain: float) -> bytes:
    """Scale PCM16 amplitude. Used to tuck a backchannel cue *under* a
    caller who is still talking: at full volume "mm-hmm" reads as the
    agent trying to take the turn, which is the opposite of the point."""
    if gain >= 1.0:
        return pcm
    samples = array.array("h")
    samples.frombytes(pcm)
    if sys.byteorder == "big":
        samples.byteswap()
    for i, sample in enumerate(samples):
        samples[i] = max(-32768, min(32767, int(sample * gain)))
    if sys.byteorder == "big":
        samples.byteswap()
    return samples.tobytes()

_filler_clips_cache: dict[str, list[bytes]] = {}


def _load_filler_clips(prefix: str) -> list[bytes]:
    clips = []
    for path in sorted(FILLER_DIR.glob(f"{prefix}*.wav")):
        with wave.open(str(path), "rb") as w:
            if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (SAMPLE_RATE_HZ, 1, 2):
                logger.warning("Skipping %s -- not 24kHz mono 16-bit PCM", path.name)
                continue
            clips.append(w.readframes(w.getnframes()))
    return clips


def _get_filler_clips(prefix: str) -> list[bytes]:
    if prefix not in _filler_clips_cache:
        clips = _load_filler_clips(prefix)
        if not clips:
            logger.warning(
                "No %s*.wav clips in %s -- that filler is disabled. Run generate_filler_clips.py.",
                prefix,
                FILLER_DIR,
            )
        _filler_clips_cache[prefix] = clips
    return _filler_clips_cache[prefix]


class VocalFillerPlayer:
    """Starts a background task that plays one random filler clip onto
    `publish_source`, but only if it's still running after `delay_seconds`
    -- callers race this against the actual tool call and `stop()` it the
    moment a real result is ready, so a fast (<500ms) tool call never
    triggers filler speech at all."""

    def __init__(
        self,
        publish_source: rtc.AudioSource,
        delay_seconds: float = 0.5,
        prefix: str = TOOL_PREFIX,
        gain: float = 1.0,
        should_play: Callable[[], bool] | None = None,
    ):
        self._publish_source = publish_source
        self._delay_seconds = delay_seconds
        self._prefix = prefix
        self._gain = gain
        # Re-checked *after* the delay, not before it: whether playing is
        # still the right thing can change during the wait (the agent
        # started speaking, the turn moved on).
        self._should_play = should_play
        self._task: asyncio.Task | None = None
        # Set True only once a frame has actually been accepted by the
        # AudioSource -- not merely when the delay elapsed. Callers use it
        # to decide whether there is filler audio in the playout queue
        # worth cutting, and `capture_frame` back-pressures, so "the timer
        # fired" and "our audio is in the queue" are genuinely different
        # moments when the agent was already speaking.
        self.played = False

    def start(self) -> None:
        self._task = asyncio.create_task(self._wait_then_play())

    async def _wait_then_play(self) -> None:
        await asyncio.sleep(self._delay_seconds)
        if self._should_play is not None and not self._should_play():
            return
        clips = _get_filler_clips(self._prefix)
        if not clips:
            return
        clip = _apply_gain(random.choice(clips), self._gain)
        logger.info("Silence exceeded %.1fs -- playing %s filler audio", self._delay_seconds, self._prefix)
        for i in range(0, len(clip), BYTES_PER_FRAME):
            chunk = clip[i : i + BYTES_PER_FRAME]
            if len(chunk) < BYTES_PER_FRAME:
                break  # drop a trailing partial frame rather than pad it
            frame = rtc.AudioFrame(
                data=chunk, sample_rate=SAMPLE_RATE_HZ, num_channels=1, samples_per_channel=SAMPLES_PER_FRAME
            )
            await self._publish_source.capture_frame(frame)
            self.played = True

    async def stop(self) -> None:
        """Cancels playback immediately (mid-clip if needed) -- call once
        the real tool result is ready, before sending Gemini's response
        back into the room, so filler audio never overlaps the real
        answer."""
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
