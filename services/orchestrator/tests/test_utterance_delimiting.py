"""The 2026-12-05 Tier 4 call: a whole conversation still persisted as
two rows, one per speaker, every utterance concatenated.

The delimiter was Gemini's `finished` transcript marker. An earlier fix
made the client deliver that marker correctly if it were ever sent --
and the call proved it is never sent on gemini-3.8-live. Three features
keyed off it and had therefore never run: per-turn transcripts, the ack
filler, and the Fair Housing check.

Utterances are now closed by signals we actually receive: the local
VAD's speech offset for the caller, and TurnComplete for the agent.

Run: python -m pytest tests/test_utterance_delimiting.py -v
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
    name = "utterance-test-room"


def _make(**kwargs) -> CallOrchestrator:
    session = MagicMock()
    session.send_tool_response = AsyncMock()
    orch = CallOrchestrator(room=FakeRoom(), gemini_session=session, **kwargs)
    source = MagicMock()
    source.capture_frame = AsyncMock()
    source.clear_queue = MagicMock()
    orch._publish_source = source
    orch._start_ack_filler = MagicMock()
    return orch


def _say(orch, speaker, text):
    orch._record_transcript_chunk(TranscriptChunk(speaker=speaker, text=text, finished=False))


@pytest.mark.asyncio
async def test_vad_offset_closes_the_caller_utterance():
    """The signal that replaces the one Gemini never sends."""
    orch = _make(utterance_settle_seconds=0.01)
    _say(orch, "caller", "I want a house in Dallas")

    orch._on_caller_speech_ended()
    assert orch._transcript_lines == [], "closed before the transcript could catch up"

    await asyncio.sleep(0.05)
    assert orch._transcript_lines == ["Caller: I want a house in Dallas"]


@pytest.mark.asyncio
async def test_two_utterances_become_two_turns():
    """The exact defect seen in the database, from the other direction."""
    orch = _make(utterance_settle_seconds=0.01)

    _say(orch, "caller", "Hello there")
    orch._on_caller_speech_ended()
    await asyncio.sleep(0.05)

    _say(orch, "caller", "Show me Round Rock")
    orch._on_caller_speech_ended()
    await asyncio.sleep(0.05)

    assert orch._transcript_lines == ["Caller: Hello there", "Caller: Show me Round Rock"]


@pytest.mark.asyncio
async def test_a_breath_mid_sentence_is_not_a_turn_boundary():
    """Speech resuming inside the settle window cancels the close, so a
    pause for breath does not split one sentence into two turns."""
    orch = _make(utterance_settle_seconds=0.05)

    _say(orch, "caller", "I want a house")
    orch._on_caller_speech_ended()
    await asyncio.sleep(0.01)

    orch._cancel_utterance_settle()  # what speech_started does
    _say(orch, "caller", " in Dallas under 500k")
    orch._on_caller_speech_ended()
    await asyncio.sleep(0.1)

    assert orch._transcript_lines == ["Caller: I want a house in Dallas under 500k"]


@pytest.mark.asyncio
async def test_the_agent_turn_is_closed_by_turn_complete():
    orch = _make(utterance_settle_seconds=0.01)
    _say(orch, "agent", "I found ten homes in Dallas")

    orch._complete_utterance("agent")

    assert orch._transcript_lines == ["Agent: I found ten homes in Dallas"]


@pytest.mark.asyncio
async def test_closing_an_empty_utterance_does_nothing():
    """Several delimiters can fire for the same utterance -- a barge-in
    flush, then the VAD offset. The second must be a no-op."""
    orch = _make(utterance_settle_seconds=0.01)

    orch._complete_utterance("caller")
    orch._complete_utterance("caller")

    assert orch._transcript_lines == []


# --- Fair Housing, newly reachable and deliberately not enforcing ---


@pytest.mark.asyncio
async def test_fair_housing_shadow_mode_logs_but_does_not_suppress():
    """Default. The filter has never run against real caller audio, so a
    false positive must not cut the agent off mid-sentence."""
    orch = _make(utterance_settle_seconds=0.01)
    orch._start_fair_housing_response = MagicMock()

    _say(orch, "caller", "Is this a good neighborhood for Hispanic families?")
    orch._complete_utterance("caller")

    orch._start_fair_housing_response.assert_not_called()
    assert orch._suppress_gemini_audio is False


@pytest.mark.asyncio
async def test_fair_housing_enforces_when_switched_on():
    orch = _make(utterance_settle_seconds=0.01, fair_housing_enforce=True)
    orch._start_fair_housing_response = MagicMock()

    _say(orch, "caller", "Is this a good neighborhood for Hispanic families?")
    orch._complete_utterance("caller")

    orch._start_fair_housing_response.assert_called_once()


@pytest.mark.asyncio
async def test_an_ordinary_question_never_triggers_the_filter():
    orch = _make(utterance_settle_seconds=0.01, fair_housing_enforce=True)
    orch._start_fair_housing_response = MagicMock()

    _say(orch, "caller", "What are the closing costs on that house?")
    orch._complete_utterance("caller")

    orch._start_fair_housing_response.assert_not_called()
