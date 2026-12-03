"""
PROP-202: Silero VAD sidecar for predictive turn-taking / barge-in.

Runs in-process -- imported directly into the orchestrator's caller-audio
forwarding loop -- rather than as a separately-deployed networked service.
At an 80ms barge-in budget (PROP-203/204's target), an HTTP/RPC hop on
every 32ms audio window would burn a meaningful slice of that budget for
no benefit; this is the same call orchestrator.py already made for the
resampler (LiveKit's in-process audio path wins over a literal network
hop). "Sidecar" here means a logically separate, independently-testable
unit -- not a separate OS process. If this ever needs to scale off the
orchestrator's CPU (the plan's GPU-cost mitigation on Deepak's side is
"run quantized ONNX on CPU workers" -- plural), the class boundary here
is exactly where a gRPC/HTTP wrapper would go without touching callers.

Uses the `silero-vad` PyPI package, which bundles the ONNX model directly
(no runtime download), with onnx=True per the plan's mitigation for
PROP-202's "GPU compute overhead" risk.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
from silero_vad import VADIterator, load_silero_vad

SAMPLE_RATE_HZ = 16000
WINDOW_SAMPLES = 512  # Silero VAD v5+'s required fixed window at 16kHz (32ms)
WINDOW_BYTES = WINDOW_SAMPLES * 2  # 16-bit PCM

# How long speech must persist before `speech_started` is reported.
#
# Silero's VADIterator triggers on the *first* 32ms window above
# threshold, which makes it a hair trigger for barge-in: a cough, a
# keyboard knock, a breath or a scrap of room noise fires it just as
# readily as a caller actually cutting in. On the 2026-12-03 Tier 3 call
# that cost us 12 false barge-ins out of 13 -- each one clearing the
# playout queue mid-word while the agent was speaking, which is heard as
# a sentence breaking apart and then resuming from the middle.
#
# Requiring speech to persist costs barge-in latency one-for-one, so this
# is a real trade against PROP-203's 80ms target and is deliberately not
# set higher than it needs to be. 200ms comfortably outlasts a knock or a
# breath while staying well under the length of any real spoken syllable,
# so a caller genuinely interrupting still cuts the agent off inside a
# quarter-second.
DEFAULT_MIN_SPEECH_DURATION_MS = 200


@dataclass
class SpeechEvent:
    kind: Literal["speech_started", "speech_ended"]
    sample_offset: int  # samples since this detector's stream started (or was last reset())


class SpeechActivityDetector:
    """Feed it raw 16kHz mono PCM16 bytes as they arrive, in whatever
    chunk size the caller happens to deliver (LiveKit frames won't
    generally line up with Silero's fixed 512-sample window) -- it
    buffers internally and yields a SpeechEvent for each start/end
    transition Silero detects.

    One instance per call: VADIterator carries hysteresis state
    (`triggered`, `temp_end`) across windows, so instances must not be
    shared between concurrent calls.
    """

    def __init__(
        self,
        threshold: float = 0.5,
        min_silence_duration_ms: int = 100,
        speech_pad_ms: int = 30,
        min_speech_duration_ms: int = DEFAULT_MIN_SPEECH_DURATION_MS,
    ):
        model = load_silero_vad(onnx=True)
        self._iterator = VADIterator(
            model,
            threshold=threshold,
            sampling_rate=SAMPLE_RATE_HZ,
            min_silence_duration_ms=min_silence_duration_ms,
            speech_pad_ms=speech_pad_ms,
        )
        self._byte_buffer = bytearray()
        # Silero has no min-speech-duration of its own, so hold a start
        # back until it has survived this many windows. 0 restores the
        # raw hair-trigger behaviour.
        self._min_speech_windows = math.ceil(
            min_speech_duration_ms * SAMPLE_RATE_HZ / 1000 / WINDOW_SAMPLES
        )
        self._pending_start: SpeechEvent | None = None
        self._windows_since_start = 0
        self._speech_open = False  # a start was actually reported, so an end has a pair

    def process(self, pcm16_bytes: bytes) -> list[SpeechEvent]:
        self._byte_buffer.extend(pcm16_bytes)
        events: list[SpeechEvent] = []
        while len(self._byte_buffer) >= WINDOW_BYTES:
            window_bytes = bytes(self._byte_buffer[:WINDOW_BYTES])
            del self._byte_buffer[:WINDOW_BYTES]
            pcm = np.frombuffer(window_bytes, dtype=np.int16).astype(np.float32) / 32768.0

            result = self._iterator(pcm)

            # A held-back start matures into a real one once speech has
            # lasted long enough. The offset reported is still the true
            # onset, not the moment we decided to believe it.
            if self._pending_start is not None:
                self._windows_since_start += 1
                if self._windows_since_start >= self._min_speech_windows:
                    events.append(self._pending_start)
                    self._pending_start = None
                    self._speech_open = True

            if result is None:
                continue

            if "start" in result:
                start = SpeechEvent(kind="speech_started", sample_offset=result["start"])
                if self._min_speech_windows <= 1:
                    events.append(start)
                    self._speech_open = True
                else:
                    self._pending_start = start
                    self._windows_since_start = 0
            elif self._pending_start is not None:
                # Speech ended before it ever qualified -- a blip, not a
                # turn. Drop the pair; reporting the end alone would leave
                # callers with an unmatched event.
                self._pending_start = None
            elif self._speech_open:
                events.append(SpeechEvent(kind="speech_ended", sample_offset=result["end"]))
                self._speech_open = False
        return events

    def reset(self) -> None:
        """Clears hysteresis state and any partial window -- call between calls
        if an instance is ever reused (main.py currently makes a fresh one per
        call instead)."""
        self._iterator.reset_states()
        self._byte_buffer.clear()
        self._pending_start = None
        self._windows_since_start = 0
        self._speech_open = False
