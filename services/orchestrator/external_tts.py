"""Speak the agent's replies with an external TTS server instead of Gemini's voice.

EXPERIMENTAL / TEST MODE. Enabled with ``EXTERNAL_TTS=voicestudio``.

Gemini Live still listens, reasons and calls tools exactly as before; only
its *audio* is discarded. Gemini's own output transcription (the text of
what it is saying) is split into sentences and each sentence is spoken by a
local VoiceStudio server (OpenAI-compatible ``POST /v1/audio/speech``,
streamed as 24 kHz mono PCM16 -- the same format the agent track already
publishes, so no resampling).

Why this is test-only (measured 2026-12-15 on the dev Mac, OmniVoice engine,
warm): 6-14 s before the first audio of a one-sentence reply, generation
roughly 3x slower than real time. Good for judging how a voice sounds in a
real conversation; not usable with real callers until VoiceStudio runs on
hardware that can synthesize faster than real time.

Barge-in: ``cancel()`` drops pending sentences, aborts the in-flight HTTP
stream and lets the orchestrator clear the AudioSource queue, so a caller
can still talk over the agent.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from typing import Callable

import httpx
from livekit import rtc

logger = logging.getLogger("orchestrator.external_tts")

SAMPLE_RATE_HZ = 24000
FRAME_SAMPLES = SAMPLE_RATE_HZ // 50  # 20 ms
FRAME_BYTES = FRAME_SAMPLES * 2

# A sentence ends at . ! ? (optionally followed by a closing quote) and
# whitespace. Kept simple on purpose: a wrong split costs a slightly
# unnatural pause, never wrong words.
_SENTENCE_END = re.compile(r"(.+?[.!?][\"')\]]?)(\s+|$)", re.S)


def voicestudio_from_env(source: rtc.AudioSource, on_speaking: Callable[[bool], None]) -> "ExternalTTSSpeaker | None":
    if os.environ.get("EXTERNAL_TTS", "").strip().lower() != "voicestudio":
        return None
    return ExternalTTSSpeaker(
        source,
        base_url=os.environ.get("VOICESTUDIO_URL", "http://localhost:3900"),
        model=os.environ.get("VOICESTUDIO_MODEL", "omnivoice"),
        instruct=os.environ.get("VOICESTUDIO_INSTRUCT", "female, young adult, high pitch") or None,
        voice=os.environ.get("VOICESTUDIO_VOICE") or None,
        seed=int(os.environ.get("VOICESTUDIO_SEED", "42")),
        on_speaking=on_speaking,
    )


class ExternalTTSSpeaker:
    def __init__(
        self,
        source: rtc.AudioSource,
        *,
        base_url: str,
        model: str,
        instruct: str | None,
        voice: str | None,
        seed: int,
        on_speaking: Callable[[bool], None],
    ):
        self._source = source
        self._url = base_url.rstrip("/") + "/v1/audio/speech"
        self._model = model
        self._instruct = instruct
        self._voice = voice
        self._seed = seed
        self._on_speaking = on_speaking
        self._buffer = ""
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=5.0))
        self._worker: asyncio.Task | None = None
        self._generation = 0  # bumped by cancel(); stale audio from an older generation is dropped

    def start(self) -> None:
        self._worker = asyncio.create_task(self._run())
        logger.info(
            "External TTS enabled (VoiceStudio %s, model=%s, instruct=%r) -- TEST MODE, expect multi-second delays",
            self._url, self._model, self._instruct,
        )

    def feed(self, text: str) -> None:
        """A piece of the agent's live transcript; complete sentences are queued."""
        self._buffer += text
        while True:
            match = _SENTENCE_END.match(self._buffer)
            if not match or not match.group(2):
                break  # no complete sentence yet (or it may still be growing)
            sentence = match.group(1).strip()
            self._buffer = self._buffer[match.end():]
            if sentence:
                self._queue.put_nowait(sentence)

    def flush(self) -> None:
        """End of the agent's turn: speak whatever is left."""
        rest = self._buffer.strip()
        self._buffer = ""
        if rest:
            self._queue.put_nowait(rest)

    def cancel(self) -> None:
        """Barge-in: drop everything not yet spoken."""
        self._generation += 1
        self._buffer = ""
        while not self._queue.empty():
            self._queue.get_nowait()
        if self._worker is not None:
            # Restart the worker so an in-flight HTTP stream is aborted now.
            self._worker.cancel()
            self._worker = asyncio.create_task(self._run())
        self._source.clear_queue()
        self._on_speaking(False)

    async def aclose(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
        await self._client.aclose()

    async def _run(self) -> None:
        try:
            while True:
                sentence = await self._queue.get()
                generation = self._generation
                self._on_speaking(True)
                try:
                    await self._speak(sentence, generation)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 -- one failed sentence must not kill the call
                    logger.exception("VoiceStudio TTS failed for one sentence")
                if self._queue.empty() and generation == self._generation:
                    await self._source.wait_for_playout()
                    if self._queue.empty():
                        self._on_speaking(False)
        except asyncio.CancelledError:
            pass

    async def _speak(self, sentence: str, generation: int) -> None:
        body: dict = {
            "model": self._model,
            "input": sentence,
            "response_format": "pcm",
            "stream_format": "audio",
            "seed": self._seed,
        }
        if self._instruct:
            body["instruct"] = self._instruct
        if self._voice:
            body["voice"] = self._voice
        for _attempt in range(30):
            async with self._client.stream("POST", self._url, json=body) as resp:
                if resp.status_code == 429:  # VoiceStudio's single worker is busy; safe to retry
                    await resp.aread()
                    await asyncio.sleep(0.5)
                    continue
                resp.raise_for_status()
                pending = b""
                async for chunk in resp.aiter_bytes():
                    if generation != self._generation:
                        return
                    pending += chunk
                    while len(pending) >= FRAME_BYTES:
                        frame, pending = pending[:FRAME_BYTES], pending[FRAME_BYTES:]
                        await self._source.capture_frame(
                            rtc.AudioFrame(frame, SAMPLE_RATE_HZ, 1, FRAME_SAMPLES)
                        )
                if pending and generation == self._generation:
                    pending += b"\x00" * (FRAME_BYTES - len(pending))
                    await self._source.capture_frame(rtc.AudioFrame(pending, SAMPLE_RATE_HZ, 1, FRAME_SAMPLES))
                return
