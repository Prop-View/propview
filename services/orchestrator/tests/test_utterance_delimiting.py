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
    """Opt-in since PV-AI-07 (2026-12-11; was the default). Shadow mode
    stays available via FAIR_HOUSING_ENFORCE=false for measuring the
    filter against real caller audio."""
    orch = _make(utterance_settle_seconds=0.01, fair_housing_enforce=False)
    orch._start_fair_housing_response = MagicMock()

    _say(orch, "caller", "Is this a good neighborhood for Hispanic families?")
    orch._complete_utterance("caller")

    orch._start_fair_housing_response.assert_not_called()
    assert orch._suppress_gemini_audio is False


@pytest.mark.asyncio
async def test_fair_housing_enforces_by_default():
    """PV-AI-07: a CallOrchestrator built without the flag enforces."""
    orch = _make(utterance_settle_seconds=0.01)
    orch._start_fair_housing_response = MagicMock()

    _say(orch, "caller", "Is this a good neighborhood for Hispanic families?")
    orch._complete_utterance("caller")

    orch._start_fair_housing_response.assert_called_once()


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


# --- transcription lag: the 2026-12-06 ordering defect ---


def _speech_cycle(orch, text: str) -> None:
    """One caller utterance, with the transcript arriving only *after*
    the VAD has already called the speech offset -- which is what Gemini
    actually does."""
    orch._on_caller_speech_started()
    orch._on_caller_speech_ended()
    _say(orch, "caller", text)


@pytest.mark.asyncio
async def test_text_arriving_after_the_offset_still_closes_its_own_utterance():
    """Gemini's input transcription runs behind its audio. A fixed settle
    window flushed an empty buffer, so the text landed a turn late and the
    stored transcript read as though the agent answered before it was
    asked."""
    orch = _make(utterance_settle_seconds=0.05)

    _speech_cycle(orch, "I want a house in Dallas")
    await asyncio.sleep(0.15)

    assert orch._transcript_lines == ["Caller: I want a house in Dallas"]


@pytest.mark.asyncio
async def test_the_settle_window_restarts_while_text_is_still_streaming():
    """Chunks keep arriving after the offset; the close waits for them
    rather than cutting the utterance in half."""
    orch = _make(utterance_settle_seconds=0.08)

    orch._on_caller_speech_started()
    orch._on_caller_speech_ended()
    for part in ("I want ", "a house ", "in Dallas"):
        _say(orch, "caller", part)
        await asyncio.sleep(0.04)  # each shorter than the window
    assert orch._transcript_lines == [], "closed before the text finished arriving"

    await asyncio.sleep(0.15)
    assert orch._transcript_lines == ["Caller: I want a house in Dallas"]


@pytest.mark.asyncio
async def test_a_new_utterance_does_not_absorb_the_previous_one():
    """If the caller speaks again before the lagging text has been
    flushed, the two must not merge into one row."""
    orch = _make(utterance_settle_seconds=5.0)  # long enough that only onset flushes

    _speech_cycle(orch, "Tell me about the first one")
    orch._on_caller_speech_started()  # next utterance begins
    _say(orch, "caller", "Is it near a school?")
    orch._on_caller_speech_ended()
    await asyncio.sleep(0.05)

    assert orch._transcript_lines[0] == "Caller: Tell me about the first one"


@pytest.mark.asyncio
async def test_the_compliance_check_runs_on_the_text_that_arrived_late():
    """The whole point: the Fair Housing screen reads the utterance once
    it is genuinely complete, not an empty buffer."""
    orch = _make(utterance_settle_seconds=0.05, fair_housing_enforce=True)
    orch._start_fair_housing_response = MagicMock()

    _speech_cycle(orch, "Is this a good neighborhood for Hispanic families?")
    await asyncio.sleep(0.15)

    orch._start_fair_housing_response.assert_called_once()
