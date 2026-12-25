"""Which models and language options the fallback asks its vendors for.
Request-shape only; no vendor account is available here."""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cartesia_client import CartesiaTTS
from deepgram_client import DeepgramStreamingSTT


def _tts(language):
    async def chunks():
        yield b"\0\0"

    tts = CartesiaTTS("key", "voice", language=language)
    tts._client = MagicMock()
    tts._client.tts.generate = AsyncMock(return_value=MagicMock(iter_bytes=chunks))
    return tts


@pytest.mark.asyncio
@pytest.mark.parametrize("language, text, model, sent", [
    ("en", "Hello", "sonic-2", None),
    ("ar", "مرحبا", "sonic-3.5", "ar"),
    ("ar", "Hello", "sonic-3.5", "en"),
])
async def test_tts(language, text, model, sent):
    tts = _tts(language)
    assert [chunk async for chunk in tts.synthesize(text)]
    kwargs = tts._client.tts.generate.await_args.kwargs
    assert kwargs["model_id"] == model and kwargs.get("language") == sent


@pytest.mark.asyncio
@pytest.mark.parametrize("language, model, sent", [("en", "nova-2", None), ("ar", "nova-3", "ar-AE")])
async def test_stt(language, model, sent):
    stt = DeepgramStreamingSTT("key", language=language)
    stt._client = MagicMock()
    stt._client.listen.v1.connect.return_value = MagicMock(__aenter__=AsyncMock(), __aexit__=AsyncMock())
    async with stt:
        pass
    kwargs = stt._client.listen.v1.connect.call_args.kwargs
    assert kwargs["model"] == model and kwargs.get("language") == sent
