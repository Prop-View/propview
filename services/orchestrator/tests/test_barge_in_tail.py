"""The 2026-12-06 call: interrupting the agent did not stop it immediately
-- it kept talking for "a few more words".

The log named the mechanism. `_handle_predictive_speech_start` cleared the
playout queue, but `clear_queue()` only discards frames already handed to
LiveKit. Gemini kept streaming the same turn until its own server-side VAD
noticed, measured at 1450ms and 2200ms behind our local VAD, and every one
of those frames went straight back into the queue we had just emptied.

Suppression now holds until the prediction is settled. The asymmetry that
makes this safe: a genuine barge-in means the caller keeps talking, so
suppression lasts; a cough releases it the moment the caller stops.

Run: python -m pytest tests/test_barge_in_tail.py -v
"""

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "gemini-client"))

from gemini_live_client import AudioChunk, Interrupted, TurnComplete  # noqa: E402

from orchestrator import CallOrchestrator  # noqa: E402


class FakeRoom:
    name = "barge-in-test-room"


class ScriptedSession:
    """Replays a fixed event sequence, so a test can interleave a barge-in
    with the audio frames still arriving for the turn being cut off."""

    def __init__(self, events):
        self._events = events

    async def send_tool_response(self, call_id, name, response):  # pragma: no cover
        pass

    async def receive_events(self):
        for event in self._events:
            if callable(event):
                event()
                continue
            yield event
            await asyncio.sleep(0)


def _make(events, **kwargs) -> CallOrchestrator:
    orch = CallOrchestrator(room=FakeRoom(), gemini_session=ScriptedSession(events), **kwargs)
    source = MagicMock()
    source.capture_frame = AsyncMock()
    source.clear_queue = MagicMock()
    orch._publish_source = source
    return orch


def _frame() -> AudioChunk:
    return AudioChunk(data=b"\x00\x01" * 480)


@pytest.mark.asyncio
async def test_audio_after_a_predictive_barge_in_is_dropped_not_queued():
    """The defect itself: those frames used to refill the queue that the
    barge-in had just cleared."""
    orch = None

    def barge_in():
        orch._agent_speaking = True
        orch._handle_predictive_speech_start()

    orch = _make([_frame(), barge_in, _frame(), _frame()])
    await orch._run_forward_gemini_audio_to_room()

    assert orch._publish_source.capture_frame.await_count == 1, "kept playing past the interruption"
    orch._publish_source.clear_queue.assert_called_once()


@pytest.mark.asyncio
async def test_gemini_confirming_releases_suppression():
    """Once Gemini agrees it has stopped generating the old turn, the next
    turn's audio must play normally."""
    orch = None

    def barge_in():
        orch._agent_speaking = True
        orch._handle_predictive_speech_start()

    orch = _make([barge_in, _frame(), Interrupted(), _frame(), _frame()])
    await orch._run_forward_gemini_audio_to_room()

    assert orch._barge_in_pending is False
    assert orch._publish_source.capture_frame.await_count == 2


@pytest.mark.asyncio
async def test_turn_complete_releases_suppression():
    orch = None

    def barge_in():
        orch._agent_speaking = True
        orch._handle_predictive_speech_start()

    orch = _make([barge_in, _frame(), TurnComplete(), _frame()])
    await orch._run_forward_gemini_audio_to_room()

    assert orch._barge_in_pending is False
    assert orch._publish_source.capture_frame.await_count == 1


@pytest.mark.asyncio
async def test_a_caller_who_stops_without_confirmation_releases_it_immediately():
    """The false-positive path. A cough must not mute the rest of a turn
    the caller never actually interrupted."""
    orch = _make([])
    orch._agent_speaking = True
    orch._handle_predictive_speech_start()
    assert orch._barge_in_pending is True

    orch._on_caller_speech_ended()

    assert orch._barge_in_pending is False


@pytest.mark.asyncio
async def test_suppression_expires_rather_than_muting_the_whole_turn():
    """Backstop: Gemini never agrees and the caller never stops. Resuming
    mid-sentence is the old behaviour, and beats silence."""
    orch = _make([], barge_in_suppress_timeout_seconds=0.02)
    orch._agent_speaking = True
    orch._handle_predictive_speech_start()
    assert orch._barge_in_pending is True

    await asyncio.sleep(0.08)

    assert orch._barge_in_pending is False


@pytest.mark.asyncio
async def test_fair_housing_suppression_is_independent():
    """Two different suppressions share one AudioSource. Releasing the
    barge-in one must not let Fair Housing audio through."""
    orch = _make([])
    orch._suppress_gemini_audio = True
    orch._agent_speaking = True
    orch._handle_predictive_speech_start()

    orch._end_barge_in_suppression("confirmed_by_gemini")

    assert orch._suppress_gemini_audio is True
