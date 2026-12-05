"""The ack filler bridges the silence between the caller finishing a
sentence and Gemini producing its first audio frame.

These tests are about *lifecycle*, not playback -- `test_vocal_filler.py`
already covers the player itself. What matters here is that exactly one
filler is ever armed, and that every path which makes an ack wrong
(real audio arriving, a tool call taking over with its own clip set,
barge-in) actually disarms it. A leaked ack is audible: it speaks over
the agent's real answer.

Run: python -m pytest tests/test_ack_filler.py -v
"""

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "gemini-client"))

from gemini_live_client import TranscriptChunk  # noqa: E402

from orchestrator import CallOrchestrator  # noqa: E402


class FakeRoom:
    name = "ack-filler-test-room"


@pytest.fixture
def orchestrator() -> CallOrchestrator:
    orch = CallOrchestrator(room=FakeRoom(), gemini_session=MagicMock())
    source = MagicMock()
    source.capture_frame = AsyncMock()
    orch._publish_source = source
    return orch


def _caller_finished(orch: CallOrchestrator, text: str = "Do you have anything in Round Rock?") -> None:
    """The caller stops talking.

    The trigger is the local VAD's speech-offset event, not Gemini's
    `finished` transcript marker. These tests used to drive the marker,
    which is why they passed while the ack filler had in fact never
    armed on a single real call: `gemini-3.8-live` never sends it. See
    tests/test_utterance_delimiting.py.
    """
    orch._record_transcript_chunk(TranscriptChunk(speaker="caller", text=text, finished=False))
    orch._on_caller_speech_ended()


async def _drain(orch: CallOrchestrator) -> None:
    """_stop_ack_filler schedules the cancel rather than awaiting it, so
    nothing has actually been cancelled until the loop gets a turn."""
    if orch._tasks:
        await asyncio.gather(*orch._tasks, return_exceptions=True)
        orch._tasks.clear()


@pytest.mark.asyncio
async def test_unfinished_caller_chunk_does_not_arm_the_ack(orchestrator: CallOrchestrator) -> None:
    """Transcription streams incrementally. Arming mid-sentence would talk
    over a caller who is still speaking."""
    orchestrator._record_transcript_chunk(
        TranscriptChunk(speaker="caller", text="Do you have anything in ", finished=False)
    )
    assert orchestrator._ack_filler is None


@pytest.mark.asyncio
async def test_agent_transcript_does_not_arm_the_ack(orchestrator: CallOrchestrator) -> None:
    orchestrator._record_transcript_chunk(TranscriptChunk(speaker="agent", text="Hello.", finished=True))
    assert orchestrator._ack_filler is None


@pytest.mark.asyncio
async def test_finished_caller_turn_arms_the_ack(orchestrator: CallOrchestrator) -> None:
    _caller_finished(orchestrator)
    assert orchestrator._ack_filler is not None
    orchestrator._stop_ack_filler()


@pytest.mark.asyncio
async def test_second_caller_turn_replaces_rather_than_stacks(orchestrator: CallOrchestrator) -> None:
    """Two acks on one AudioSource would overlap into gibberish."""
    _caller_finished(orchestrator)
    first = orchestrator._ack_filler

    _caller_finished(orchestrator, "Actually, make that Georgetown.")
    second = orchestrator._ack_filler
    await _drain(orchestrator)

    assert second is not first
    assert first._task.cancelled() or first._task.done()
    orchestrator._stop_ack_filler()


@pytest.mark.asyncio
async def test_stop_is_idempotent(orchestrator: CallOrchestrator) -> None:
    """Several cancel paths can fire for one turn -- a caller barging in
    during a turn that also made a tool call hits three of them."""
    _caller_finished(orchestrator)
    orchestrator._stop_ack_filler()
    orchestrator._stop_ack_filler()
    assert orchestrator._ack_filler is None


@pytest.mark.asyncio
async def test_barge_in_disarms_the_ack_even_when_agent_is_silent(orchestrator: CallOrchestrator) -> None:
    """_handle_predictive_speech_start returns early unless the agent is
    speaking. A caller who keeps talking past their own `finished` marker
    hits exactly that case, and must still cancel the pending ack."""
    _caller_finished(orchestrator)
    orchestrator._agent_speaking = False

    orchestrator._handle_predictive_speech_start()

    assert orchestrator._ack_filler is None
