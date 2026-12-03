"""Backchannel cues: the short "mm-hmm" a human makes *while* the other
person is still talking.

The risk this guards is specific. A cue is deliberately played over a
caller who is mid-sentence, so every condition that makes that wrong --
the caller only said a few words, the agent has started speaking, Fair
Housing has taken the turn -- must actually suppress it. A cue in the
wrong place is worse than the silence it replaces.

Run: python -m pytest tests/test_backchannel.py -v
"""

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "gemini-client"))

from gemini_live_client import TranscriptChunk  # noqa: E402

import vocal_filler  # noqa: E402
from orchestrator import BACKCHANNEL_GAIN, CallOrchestrator  # noqa: E402


class FakeRoom:
    name = "backchannel-test-room"


@pytest.fixture
def orchestrator() -> CallOrchestrator:
    orch = CallOrchestrator(
        room=FakeRoom(), gemini_session=MagicMock(), backchannel_delay_seconds=0.01
    )
    source = MagicMock()
    source.capture_frame = AsyncMock()
    orch._publish_source = source
    return orch


async def _drain(orch: CallOrchestrator) -> None:
    if orch._tasks:
        await asyncio.gather(*orch._tasks, return_exceptions=True)
        orch._tasks.clear()


@pytest.mark.asyncio
async def test_sustained_caller_speech_arms_a_cue(orchestrator: CallOrchestrator) -> None:
    orchestrator._start_backchannel()
    assert orchestrator._backchannel is not None
    orchestrator._stop_backchannel()
    await _drain(orchestrator)


@pytest.mark.asyncio
async def test_speech_ending_before_the_delay_plays_nothing(orchestrator: CallOrchestrator) -> None:
    """A short answer -- "yes", "Round Rock" -- must stay silent."""
    orchestrator._start_backchannel()
    cue = orchestrator._backchannel
    orchestrator._stop_backchannel()
    await _drain(orchestrator)

    assert cue.played is False
    orchestrator._publish_source.capture_frame.assert_not_awaited()


@pytest.mark.asyncio
async def test_cue_is_suppressed_once_the_agent_starts_speaking(
    orchestrator: CallOrchestrator,
) -> None:
    """The predicate is re-checked after the delay, not before it: the
    agent can take its turn during the wait, and a cue then interrupts
    the agent's own speech."""
    orchestrator._start_backchannel()
    cue = orchestrator._backchannel
    orchestrator._agent_speaking = True
    await asyncio.sleep(0.05)
    await cue.stop()

    assert cue.played is False


@pytest.mark.asyncio
async def test_cue_is_suppressed_during_fair_housing_enforcement(
    orchestrator: CallOrchestrator,
) -> None:
    orchestrator._start_backchannel()
    cue = orchestrator._backchannel
    orchestrator._suppress_gemini_audio = True
    await asyncio.sleep(0.05)
    await cue.stop()

    assert cue.played is False


@pytest.mark.asyncio
async def test_a_second_onset_replaces_rather_than_stacks(
    orchestrator: CallOrchestrator,
) -> None:
    orchestrator._start_backchannel()
    first = orchestrator._backchannel
    orchestrator._start_backchannel()
    second = orchestrator._backchannel
    await _drain(orchestrator)

    assert second is not first
    assert first._task.cancelled() or first._task.done()
    orchestrator._stop_backchannel()
    await _drain(orchestrator)


@pytest.mark.asyncio
async def test_the_callers_finished_marker_ends_the_cue(
    orchestrator: CallOrchestrator,
) -> None:
    """Once the caller has stopped, the ack filler owns the gap -- two
    clip players on one AudioSource would overlap into gibberish."""
    orchestrator._start_backchannel()
    orchestrator._record_transcript_chunk(
        TranscriptChunk(speaker="caller", text="...in Round Rock.", finished=True)
    )

    assert orchestrator._backchannel is None
    orchestrator._stop_ack_filler()
    await _drain(orchestrator)


@pytest.mark.asyncio
async def test_backchannel_can_be_disabled() -> None:
    orch = CallOrchestrator(
        room=FakeRoom(), gemini_session=MagicMock(), backchannel_delay_seconds=None
    )
    orch._publish_source = MagicMock()

    orch._start_backchannel()

    assert orch._backchannel is None


def test_gain_is_applied_and_stays_in_range() -> None:
    """Scaling must not wrap around: a clipped sample flipping sign is
    heard as a loud click, not a quiet cue."""
    loud = (32767).to_bytes(2, sys.byteorder, signed=True) * 100
    quiet = vocal_filler._apply_gain(loud, BACKCHANNEL_GAIN)

    import array

    samples = array.array("h")
    samples.frombytes(quiet)
    assert all(0 < s < 32767 for s in samples)
    assert abs(samples[0] - int(32767 * BACKCHANNEL_GAIN)) <= 1


def test_full_gain_is_a_passthrough() -> None:
    pcm = b"\x01\x02\x03\x04"
    assert vocal_filler._apply_gain(pcm, 1.0) is pcm
