import asyncio
import sys
import wave
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "gemini-client"))

from gemini_live_client import AudioChunk, Interrupted, TranscriptChunk, TurnComplete
from orchestrator import CallOrchestrator

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "compliance"))
from fair_housing_filter import COMPLIANT_REDIRECT_RESPONSE  # noqa: E402


class FakeRoom:
    name = "fair-housing-test-room"


def _write_response_clip(path: Path) -> None:
    with wave.open(str(path), "wb") as clip:
        clip.setnchannels(1)
        clip.setsampwidth(2)
        clip.setframerate(24000)
        clip.writeframes(b"\0" * 960 * 2)


@pytest.fixture
def orchestrator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CallOrchestrator:
    clip_path = tmp_path / "redirect.wav"
    _write_response_clip(clip_path)
    monkeypatch.setattr("orchestrator.FAIR_HOUSING_AUDIO_PATH", clip_path)

    # These tests are about enforcement specifically, so they opt in.
    # The production default is shadow mode (FAIR_HOUSING_ENFORCE): the
    # filter had never executed on a real call, because the signal it
    # keyed off is never sent -- see tests/test_utterance_delimiting.py.
    orch = CallOrchestrator(room=FakeRoom(), gemini_session=MagicMock(), fair_housing_enforce=True)
    source = MagicMock()
    source.capture_frame = AsyncMock()
    orch._publish_source = source
    return orch


@pytest.mark.asyncio
async def test_only_finished_caller_transcript_can_trigger_redirect(orchestrator: CallOrchestrator) -> None:
    orchestrator._record_transcript_chunk(TranscriptChunk(speaker="caller", text="Are the local residents ", finished=False))
    orchestrator._record_transcript_chunk(TranscriptChunk(speaker="agent", text="Hello.", finished=True))

    orchestrator._publish_source.clear_queue.assert_not_called()
    assert orchestrator._fair_housing_response_task is None

    orchestrator._record_transcript_chunk(TranscriptChunk(speaker="caller", text="mostly white?", finished=True))

    orchestrator._publish_source.clear_queue.assert_called_once()
    assert orchestrator._suppress_gemini_audio is True
    assert orchestrator._fair_housing_response_task is not None
    await asyncio.gather(*orchestrator._tasks)


@pytest.mark.asyncio
async def test_non_steering_caller_question_does_not_trigger_redirect(orchestrator: CallOrchestrator) -> None:
    # Async because an ordinary caller turn arms the ack filler, which
    # schedules a task -- _record_transcript_chunk is sync but is only ever
    # called from inside the event loop in production.
    orchestrator._record_transcript_chunk(
        TranscriptChunk(speaker="caller", text="Is there a church nearby?", finished=True)
    )
    # The ack is armed by the VAD's speech offset, not by the transcript
    # marker, which gemini-3.8-live never sends.
    orchestrator._on_caller_speech_ended()

    orchestrator._publish_source.clear_queue.assert_not_called()
    assert orchestrator._fair_housing_response_task is None
    assert orchestrator._ack_filler is not None  # a normal turn gets the latency bridge
    orchestrator._stop_ack_filler()
    orchestrator._cancel_utterance_settle()


@pytest.mark.asyncio
async def test_steering_question_does_not_also_arm_the_ack_filler(orchestrator: CallOrchestrator) -> None:
    """The redirect *is* the response. Arming an ack on top of it would
    queue a second voice behind the compliant audio."""
    orchestrator._record_transcript_chunk(
        TranscriptChunk(speaker="caller", text="Are the local residents mostly white?", finished=True)
    )

    assert orchestrator._fair_housing_response_task is not None
    assert orchestrator._ack_filler is None


@pytest.mark.asyncio
async def test_redirect_plays_recorded_audio_and_is_persisted(orchestrator: CallOrchestrator) -> None:
    orchestrator._record_transcript_chunk(
        TranscriptChunk(speaker="caller", text="Are the local residents mostly white?", finished=True)
    )

    await asyncio.gather(*orchestrator._tasks)

    orchestrator._publish_source.capture_frame.assert_awaited()
    assert orchestrator._publish_source.capture_frame.await_count == 2
    first_frame = orchestrator._publish_source.capture_frame.await_args_list[0].args[0]
    assert first_frame.sample_rate == 24000
    assert first_frame.num_channels == 1
    assert first_frame.samples_per_channel == 480
    # Against the constant, not a copy of its wording: the redirect text
    # is owned by fair_housing_filter and changed once already (it used
    # to promise community data this system cannot fetch).
    assert any(
        line == f"Agent: {COMPLIANT_REDIRECT_RESPONSE}" for line in orchestrator._transcript_lines
    )
    assert orchestrator._fair_housing_response_task is None
    assert orchestrator._agent_speaking is False


@pytest.mark.asyncio
async def test_redirect_audio_is_cancelled_on_barge_in(orchestrator: CallOrchestrator) -> None:
    started = asyncio.Event()

    async def hold_audio_frame(_frame) -> None:
        started.set()
        await asyncio.Future()

    orchestrator._publish_source.capture_frame = AsyncMock(side_effect=hold_audio_frame)
    orchestrator._record_transcript_chunk(
        TranscriptChunk(speaker="caller", text="Are the local residents mostly white?", finished=True)
    )
    await started.wait()

    orchestrator._handle_predictive_speech_start()
    await asyncio.gather(*orchestrator._tasks, return_exceptions=True)

    orchestrator._publish_source.clear_queue.assert_called()
    assert orchestrator._fair_housing_response_task is None
    assert orchestrator._agent_speaking is False


@pytest.mark.asyncio
async def test_gemini_audio_is_discarded_until_redirect_turn_completes(orchestrator: CallOrchestrator) -> None:
    class FakeSession:
        async def receive_events(self):
            yield AudioChunk(data=b"\0" * 960)
            yield TurnComplete()

    orchestrator._gemini = FakeSession()
    orchestrator._suppress_gemini_audio = True

    await orchestrator._run_forward_gemini_audio_to_room()

    orchestrator._publish_source.capture_frame.assert_not_awaited()
    assert orchestrator._suppress_gemini_audio is False


@pytest.mark.asyncio
async def test_gemini_interruption_releases_audio_suppression(orchestrator: CallOrchestrator) -> None:
    class FakeSession:
        async def receive_events(self):
            yield Interrupted()

    orchestrator._gemini = FakeSession()
    orchestrator._suppress_gemini_audio = True

    await orchestrator._run_forward_gemini_audio_to_room()

    assert orchestrator._suppress_gemini_audio is False
