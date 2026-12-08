"""The 2026-12-05 call: the agent spoke the same sentence twice.

The `tool_invocations` table named the cause -- `search_properties` ran
twice with byte-identical arguments, and `check_calendar_slots` twice
after it. Gemini batches parallel function calls into one `toolCall`
message carrying a list, and the Live API expects every response for
that message to come back together. Replying one at a time lets the
model treat the first response as satisfying the tool phase and start
generating, then generate again when the next arrives.

Also covers the transcript defect found in the same call's data: the
whole conversation stored as exactly two rows, because the
end-of-utterance marker was never delivered.

Run: python -m pytest tests/test_tool_call_batching.py -v
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "gemini-client"))

from gemini_live_client import ToolCallRequest, TranscriptChunk  # noqa: E402

from orchestrator import CallOrchestrator  # noqa: E402


class FakeRoom:
    name = "batching-test-room"


class RecordingSession:
    """Records how responses were handed back: one at a time, or batched."""

    def __init__(self) -> None:
        self.single_sends: list[dict] = []
        self.batched_sends: list[list] = []

    async def send_tool_response(self, call_id: str, name: str, response: dict) -> None:
        self.single_sends.append({"call_id": call_id, "name": name, "response": response})

    async def send_tool_responses(self, responses) -> None:
        self.batched_sends.append(list(responses))


class _NoBatchSession:
    """The cascaded fallback shape: no batched affordance at all, so
    _reply_to_tool_call's getattr() probe finds nothing."""

    def __init__(self) -> None:
        self.single_sends: list[dict] = []

    async def send_tool_response(self, call_id: str, name: str, response: dict) -> None:
        self.single_sends.append({"call_id": call_id, "name": name, "response": response})


def _make_orchestrator(session) -> CallOrchestrator:
    orch = CallOrchestrator(room=FakeRoom(), gemini_session=session, filler_delay_seconds=60.0)
    source = MagicMock()
    source.capture_frame = AsyncMock()
    source.clear_queue = MagicMock()
    orch._publish_source = source
    client = MagicMock()
    client.call_tool = AsyncMock(return_value={"results": []})
    orch._tool_client = client
    return orch


def _batch(*names: str) -> list[ToolCallRequest]:
    return [
        ToolCallRequest(id=f"c{i}", name=n, args={"n": i}, batch_size=len(names), batch_index=i)
        for i, n in enumerate(names)
    ]


@pytest.mark.asyncio
async def test_a_batch_gets_exactly_one_reply():
    """The defect itself: two calls in one message must not produce two
    replies, because each reply makes the model generate a turn."""
    session = RecordingSession()
    orch = _make_orchestrator(session)

    for call in _batch("search_properties", "search_properties"):
        await orch._handle_tool_call_event(call)

    assert session.single_sends == [], "replied per call -- the model will generate twice"
    assert len(session.batched_sends) == 1
    assert [r.call_id for r in session.batched_sends[0]] == ["c0", "c1"]


@pytest.mark.asyncio
async def test_nothing_is_sent_until_the_whole_batch_has_run():
    """A partial reply is the bug in slow motion -- the model would start
    generating while the second tool is still executing."""
    session = RecordingSession()
    orch = _make_orchestrator(session)
    calls = _batch("search_properties", "get_property_details", "check_calendar_slots")

    await orch._handle_tool_call_event(calls[0])
    await orch._handle_tool_call_event(calls[1])
    assert session.batched_sends == [] and session.single_sends == []

    await orch._handle_tool_call_event(calls[2])
    assert len(session.batched_sends) == 1
    assert len(session.batched_sends[0]) == 3


@pytest.mark.asyncio
async def test_a_single_call_still_replies_immediately():
    """batch_size == 1 is the overwhelmingly common case and must keep
    its original, un-buffered path."""
    session = RecordingSession()
    orch = _make_orchestrator(session)

    await orch._handle_tool_call_event(ToolCallRequest(id="solo", name="search_properties", args={}))

    assert session.batched_sends == []
    assert len(session.single_sends) == 1
    assert session.single_sends[0]["call_id"] == "solo"


@pytest.mark.asyncio
async def test_a_session_that_cannot_batch_still_gets_every_reply():
    """Degrading to one-at-a-time is worse, but losing a reply would
    hang the model's turn outright."""
    session = _NoBatchSession()
    orch = _make_orchestrator(session)

    for call in _batch("search_properties", "get_property_details"):
        await orch._handle_tool_call_event(call)

    assert [s["call_id"] for s in session.single_sends] == ["c0", "c1"]


@pytest.mark.asyncio
async def test_a_stranded_batch_does_not_leak_into_the_next_one():
    """An interruption can abandon a batch mid-flight. Those responses
    carry the old turn's call ids and must never ride along with a new
    batch's reply."""
    session = RecordingSession()
    orch = _make_orchestrator(session)

    abandoned = _batch("search_properties", "get_property_details")
    await orch._handle_tool_call_event(abandoned[0])  # second never arrives
    assert orch._pending_tool_responses

    for call in _batch("search_knowledge_base", "update_lead_qualification"):
        await orch._handle_tool_call_event(call)

    assert len(session.batched_sends) == 1
    assert [r.call_id for r in session.batched_sends[0]] == ["c0", "c1"]
    assert len(session.batched_sends[0]) == 2, "the stranded response rode along"


# --- the transcript marker, same call's data ---


def _transcript_orchestrator() -> CallOrchestrator:
    orch = CallOrchestrator(room=FakeRoom(), gemini_session=RecordingSession())
    source = MagicMock()
    source.capture_frame = AsyncMock()
    orch._publish_source = source
    return orch


@pytest.mark.asyncio
async def test_an_end_marker_without_text_still_closes_the_utterance():
    """The marker arrives as its own message with `finished` set and no
    text. Gating on text swallowed it, so every utterance ran together
    into one unbroken turn per speaker."""
    orch = _transcript_orchestrator()
    orch._backchannel_delay_seconds = None

    orch._record_transcript_chunk(TranscriptChunk(speaker="caller", text="I want a condo", finished=False))
    assert orch._transcript_lines == []

    orch._record_transcript_chunk(TranscriptChunk(speaker="caller", text="", finished=True))
    assert orch._transcript_lines == ["Caller: I want a condo"]
    assert orch._transcript_buffer["caller"] == ""


@pytest.mark.asyncio
async def test_two_utterances_become_two_turns_not_one():
    """The exact shape seen in the database: without the marker both
    utterances concatenated into a single row, with no separator."""
    orch = _transcript_orchestrator()
    orch._backchannel_delay_seconds = None

    for text, finished in [("Hello there", False), ("", True), ("Show me Round Rock", False), ("", True)]:
        orch._record_transcript_chunk(TranscriptChunk(speaker="caller", text=text, finished=finished))

    assert orch._transcript_lines == ["Caller: Hello there", "Caller: Show me Round Rock"]


@pytest.mark.asyncio
async def test_an_empty_marker_on_an_empty_buffer_does_nothing():
    """A barge-in flushes early, so a later marker finds nothing. It must
    not arm an acknowledgement over whatever the agent says next."""
    orch = _transcript_orchestrator()
    orch._start_ack_filler = MagicMock()

    orch._record_transcript_chunk(TranscriptChunk(speaker="caller", text="", finished=True))

    assert orch._transcript_lines == []
    orch._start_ack_filler.assert_not_called()
