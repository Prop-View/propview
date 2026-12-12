"""PV-DISC-03: a caller asking for a person -- by voice or keypad 0 --
is transferred by the orchestrator itself, independent of the model.

Run: python -m pytest tests/test_deterministic_escalation.py -v
"""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _security_helpers import FakeRoom, drain, make_orchestrator, played_clips, with_transfer  # noqa: E402

import orchestrator as orchestrator_module  # noqa: E402
import system_clips  # noqa: E402
from gemini_live_client import ToolCallRequest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_real_sms(monkeypatch):
    monkeypatch.setattr(orchestrator_module, "send_sms", AsyncMock(return_value="SM_test"))


def _caller_says(orch, text):
    orch._transcript_buffer["caller"] = text
    orch._complete_utterance("caller")


@pytest.mark.asyncio
async def test_spoken_request_transfers_without_the_model():
    orch = with_transfer(make_orchestrator(opening_disclosure=False))
    _caller_says(orch, "Can I just talk to a real person please")
    assert orch._ai_audio_blocked is True  # the model is muted immediately
    await drain(orch)

    assert played_clips(orch) == [system_clips.TRANSFER_CONNECTING.text]
    request = orch._lk_api.sip.transfer_sip_participant.await_args.args[0]
    assert request.transfer_to == "+15555550100"
    assert request.participant_identity == "sip_+15555550123"
    assert orch._call_transferred is True


@pytest.mark.asyncio
async def test_dtmf_zero_transfers():
    room = FakeRoom()
    orch = with_transfer(make_orchestrator(room=room, opening_disclosure=False))
    orch._on_sip_dtmf(SimpleNamespace(code=0, digit="0"))
    await drain(orch)
    orch._lk_api.sip.transfer_sip_participant.assert_awaited_once()


@pytest.mark.asyncio
async def test_other_dtmf_digits_do_nothing():
    orch = with_transfer(make_orchestrator(opening_disclosure=False))
    orch._on_sip_dtmf(SimpleNamespace(code=5, digit="5"))
    await drain(orch)
    orch._lk_api.sip.transfer_sip_participant.assert_not_awaited()


@pytest.mark.asyncio
async def test_start_registers_the_dtmf_listener():
    import asyncio
    from unittest.mock import MagicMock, patch

    room = FakeRoom()
    room.local_participant = MagicMock(publish_track=AsyncMock())
    orch = make_orchestrator(room=room, opening_disclosure=False)
    orch._gemini.receive_events = lambda: _empty()
    with patch("orchestrator.rtc.AudioSource"), patch("orchestrator.rtc.LocalAudioTrack"):
        orch._telemetry = MagicMock()
        await orch.start()
    assert orch._on_sip_dtmf in room.handlers["sip_dtmf_received"]
    for task in orch._tasks:
        task.cancel()
    await asyncio.gather(*orch._tasks, return_exceptions=True)


async def _empty():
    return
    yield


@pytest.mark.asyncio
async def test_model_tool_call_during_deterministic_transfer_is_not_a_second_transfer():
    orch = with_transfer(make_orchestrator(opening_disclosure=False))
    _caller_says(orch, "transfer me to an agent")
    await orch._handle_transfer_to_human(ToolCallRequest(id="1", name="transfer_to_human_agent", args={}))
    await drain(orch)
    orch._lk_api.sip.transfer_sip_participant.assert_awaited_once()
    orch._gemini.send_tool_response.assert_awaited_once()
    assert orch._gemini.send_tool_response.await_args.kwargs["response"] == {"status": "transfer_in_progress"}


@pytest.mark.asyncio
async def test_no_broker_leaves_it_to_the_model():
    orch = make_orchestrator(opening_disclosure=False)
    _caller_says(orch, "I want to speak to a human")
    await drain(orch)
    assert played_clips(orch) == []
    assert orch._ai_audio_blocked is False


@pytest.mark.asyncio
async def test_failed_transfer_gives_the_call_back_to_the_model():
    orch = with_transfer(make_orchestrator(opening_disclosure=False))
    orch._lk_api.sip.transfer_sip_participant = AsyncMock(side_effect=RuntimeError("SIP 486"))
    _caller_says(orch, "operator")
    await drain(orch)
    assert orch._ai_audio_blocked is False and orch._terminal_action_started is False
    assert not orch.call_end_requested.is_set()


@pytest.mark.asyncio
async def test_ordinary_agent_mention_is_not_an_escalation():
    orch = with_transfer(make_orchestrator(opening_disclosure=False))
    _caller_says(orch, "I already have an agent, I'm just looking at prices")
    await drain(orch)
    orch._lk_api.sip.transfer_sip_participant.assert_not_awaited()


@pytest.mark.asyncio
async def test_can_be_disabled():
    orch = with_transfer(make_orchestrator(opening_disclosure=False, deterministic_escalation=False))
    _caller_says(orch, "agent")
    await drain(orch)
    orch._lk_api.sip.transfer_sip_participant.assert_not_awaited()
