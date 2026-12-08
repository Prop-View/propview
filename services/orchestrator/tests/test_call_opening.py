"""Two fixes from the 2026-12-03 Tier 3 WebRTC call, both about how the
agent's speech *starts* and *ends*.

1. The agent never opened the call. Gemini Live only speaks in response
   to input, and a connected SIP leg is not input, so the caller heard
   silence until they spoke first.
2. The sentence before a tool result was chopped off mid-word
   ("let me pull up the details for that home<cut>"), because
   `_handle_tool_call` cleared the whole playout queue unconditionally --
   including Gemini's own lead-in, which on a fast tool call is the only
   thing in it.

Run: python -m pytest tests/test_call_opening.py -v
"""

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "gemini-client"))

from gemini_live_client import ToolCallRequest  # noqa: E402

from orchestrator import GREETING_KICKOFF_TEXT, CallOrchestrator  # noqa: E402


class FakeRoom:
    name = "call-opening-test-room"


class FakeTrack:
    def __init__(self, sid: str = "TR_1") -> None:
        self.sid = sid


class FakeParticipant:
    identity = "caller"
    attributes: dict = {}


def _make_orchestrator(**kwargs) -> CallOrchestrator:
    gemini = MagicMock()
    gemini.send_text = AsyncMock()
    gemini.send_tool_response = AsyncMock()
    orch = CallOrchestrator(room=FakeRoom(), gemini_session=gemini, **kwargs)
    source = MagicMock()
    source.capture_frame = AsyncMock()
    orch._publish_source = source
    return orch


async def _drain(orch: CallOrchestrator) -> None:
    if orch._tasks:
        await asyncio.gather(*orch._tasks, return_exceptions=True)
        orch._tasks.clear()


# --------------------------------------------------------------------
# 1. the agent opens the call
# --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_caller_track_triggers_the_opening_turn() -> None:
    orch = _make_orchestrator()
    orch._maybe_greet_caller()
    await _drain(orch)

    orch._gemini.send_text.assert_awaited_once_with(GREETING_KICKOFF_TEXT)


@pytest.mark.asyncio
async def test_a_second_track_does_not_greet_again() -> None:
    """A participant publishing two audio tracks must not be greeted
    twice -- the second greeting would talk over the first."""
    orch = _make_orchestrator()
    orch._start_forwarding_caller_audio(FakeTrack("TR_1"), FakeParticipant())
    orch._start_forwarding_caller_audio(FakeTrack("TR_2"), FakeParticipant())
    await _drain(orch)

    assert orch._gemini.send_text.await_count == 1


@pytest.mark.asyncio
async def test_greeting_can_be_disabled() -> None:
    orch = _make_orchestrator(greet_on_connect=False)
    orch._maybe_greet_caller()
    await _drain(orch)

    orch._gemini.send_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_session_without_send_text_is_not_an_error() -> None:
    """The cascaded fallback session has no text-turn affordance. Losing
    the greeting there is acceptable; raising mid-call is not."""
    orch = _make_orchestrator()
    del orch._gemini.send_text

    orch._maybe_greet_caller()
    await _drain(orch)

    assert orch._greeting_sent is False


@pytest.mark.asyncio
async def test_a_failed_greeting_does_not_kill_the_call() -> None:
    orch = _make_orchestrator()
    orch._gemini.send_text = AsyncMock(side_effect=RuntimeError("websocket closed"))

    orch._maybe_greet_caller()
    await _drain(orch)  # must not raise


# --------------------------------------------------------------------
# 2. the lead-in before a tool result survives
# --------------------------------------------------------------------


def _tool_orchestrator(filler_played: bool) -> CallOrchestrator:
    orch = _make_orchestrator()
    orch._tool_client = MagicMock()
    orch._tool_client.call_tool = AsyncMock(return_value={"results": []})

    # The filler is constructed inside _handle_tool_call, so patch the
    # class it reaches for rather than the instance.
    import orchestrator as orchestrator_module

    player = MagicMock()
    player.start = MagicMock()
    player.stop = AsyncMock()
    player.played = filler_played
    orchestrator_module.VocalFillerPlayer = MagicMock(return_value=player)
    return orch


@pytest.fixture(autouse=True)
def _restore_filler_class():
    import orchestrator as orchestrator_module

    original = orchestrator_module.VocalFillerPlayer
    yield
    orchestrator_module.VocalFillerPlayer = original


@pytest.mark.asyncio
async def test_fast_tool_call_leaves_geminis_lead_in_intact() -> None:
    """The reported defect. No filler reached the queue, so the only
    audio pending is Gemini's own "let me pull that up" -- clearing it
    is pure truncation."""
    orch = _tool_orchestrator(filler_played=False)

    await orch._handle_tool_call(ToolCallRequest(id="1", name="search_properties", args={}))

    orch._publish_source.clear_queue.assert_not_called()
    orch._gemini.send_tool_response.assert_awaited_once()


@pytest.mark.asyncio
async def test_slow_tool_call_still_trims_the_filler_tail() -> None:
    """Filler audio did reach the queue, so the original behaviour is
    still correct: cut it rather than let it run into the answer."""
    orch = _tool_orchestrator(filler_played=True)

    await orch._handle_tool_call(ToolCallRequest(id="1", name="search_properties", args={}))

    orch._publish_source.clear_queue.assert_called_once()


@pytest.mark.asyncio
async def test_a_failing_tool_call_follows_the_same_rule() -> None:
    """The `finally` block runs on the error path too -- a 422 from the
    calendar tools must not chop the lead-in either."""
    orch = _tool_orchestrator(filler_played=False)
    orch._tool_client.call_tool = AsyncMock(side_effect=ValueError("calendar not configured"))

    await orch._handle_tool_call(ToolCallRequest(id="1", name="check_calendar_slots", args={}))

    orch._publish_source.clear_queue.assert_not_called()
    response = orch._gemini.send_tool_response.await_args.kwargs["response"]
    assert "error" in response


# --------------------------------------------------------------------
# 3. the greeting is not interrupted by the line's own opening noise
#    (2026-12-08, calendar-test-001: turn 0 flagged interrupted with no
#    caller speech for another 1.4s)
# --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_greeting_track_holds_its_audio_back() -> None:
    """Gemini runs its own VAD on whatever we send it. Comfort noise
    reaching it alongside the kickoff is what flagged the agent's own
    greeting as interrupted."""
    orch = _make_orchestrator(greeting_audio_holdoff_seconds=0.25)
    orch._forward_caller_audio_to_gemini = AsyncMock()

    orch._start_forwarding_caller_audio(FakeTrack("TR_1"), FakeParticipant())
    await _drain(orch)

    assert orch._forward_caller_audio_to_gemini.await_args.args[1] == 0.25


@pytest.mark.asyncio
async def test_a_later_track_is_not_held_back() -> None:
    """Only the track that triggers the greeting is racing it."""
    orch = _make_orchestrator(greeting_audio_holdoff_seconds=0.25)
    orch._forward_caller_audio_to_gemini = AsyncMock()

    orch._start_forwarding_caller_audio(FakeTrack("TR_1"), FakeParticipant())
    orch._start_forwarding_caller_audio(FakeTrack("TR_2"), FakeParticipant())
    await _drain(orch)

    assert orch._forward_caller_audio_to_gemini.await_args.args[1] == 0.0


@pytest.mark.asyncio
async def test_holdoff_can_be_disabled() -> None:
    """0.0 restores the pre-fix behaviour exactly, so the change stays
    measurable rather than arguable."""
    orch = _make_orchestrator(greeting_audio_holdoff_seconds=0.0)
    orch._forward_caller_audio_to_gemini = AsyncMock()

    orch._start_forwarding_caller_audio(FakeTrack("TR_1"), FakeParticipant())
    await _drain(orch)

    assert orch._forward_caller_audio_to_gemini.await_args.args[1] == 0.0


@pytest.mark.asyncio
async def test_the_stream_is_not_opened_during_the_holdoff(monkeypatch) -> None:
    """The frames must never be delivered to us at all -- not captured
    and discarded, and not seen by the local VAD either."""
    import orchestrator as orchestrator_module

    opened_at: list[float] = []

    def fake_from_track(**_kwargs):
        opened_at.append(asyncio.get_running_loop().time())
        raise RuntimeError("stop here -- opening the stream is all this test measures")

    monkeypatch.setattr(orchestrator_module.rtc.AudioStream, "from_track", fake_from_track)

    orch = _make_orchestrator()
    started = asyncio.get_running_loop().time()
    await asyncio.gather(
        orch._forward_caller_audio_to_gemini(FakeTrack("TR_1"), 0.25), return_exceptions=True
    )

    assert opened_at and opened_at[0] - started >= 0.25
