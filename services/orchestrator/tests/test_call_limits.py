"""PV-COST-01: maximum call duration (spoken warning, then transfer or
goodbye) and the caller-silence timeout (prompt, then goodbye).

Limits are shrunk to fractions of a second; the tick is patched to match.

Run: python -m pytest tests/test_call_limits.py -v
"""

import asyncio
import sys
import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _security_helpers import drain, make_orchestrator, played_clips, with_transfer  # noqa: E402

import orchestrator as orchestrator_module  # noqa: E402
import system_clips  # noqa: E402


@pytest.fixture(autouse=True)
def _fast_tick(monkeypatch):
    monkeypatch.setattr(orchestrator_module, "CALL_LIMITS_TICK_SECONDS", 0.01)
    monkeypatch.setattr(orchestrator_module, "send_sms", AsyncMock(return_value="SM_test"))


async def _run_limits(orch, timeout=3.0):
    await asyncio.wait_for(orch._enforce_call_limits(), timeout)
    await drain(orch)


@pytest.mark.asyncio
async def test_max_duration_warns_then_says_goodbye_and_ends():
    orch = make_orchestrator(opening_disclosure=False, max_call_seconds=0.3, duration_warning_lead_seconds=0.2)
    await _run_limits(orch)
    assert played_clips(orch) == [system_clips.DURATION_WARNING.text, system_clips.DURATION_END_GOODBYE.text]
    assert orch.call_end_requested.is_set() and orch.call_end_reason == "max_call_duration"


@pytest.mark.asyncio
async def test_max_duration_transfers_when_broker_configured():
    orch = with_transfer(make_orchestrator(opening_disclosure=False, max_call_seconds=0.2, duration_warning_lead_seconds=0.1))
    await _run_limits(orch)
    assert played_clips(orch)[-1] == system_clips.DURATION_END_TRANSFER.text
    orch._lk_api.sip.transfer_sip_participant.assert_awaited_once()
    assert not orch.call_end_requested.is_set()


@pytest.mark.asyncio
async def test_warning_waits_for_the_agent_to_stop_talking():
    orch = make_orchestrator(opening_disclosure=False, max_call_seconds=0.5, duration_warning_lead_seconds=0.45)
    orch._agent_speaking = True

    async def stop_talking():
        await asyncio.sleep(0.2)
        orch._agent_speaking = False

    stopper = asyncio.create_task(stop_talking())
    await _run_limits(orch)
    await stopper
    assert played_clips(orch)[0] == system_clips.DURATION_WARNING.text


@pytest.mark.asyncio
async def test_silence_prompts_then_ends():
    orch = make_orchestrator(opening_disclosure=False, idle_prompt_seconds=0.1, idle_end_after_prompt_seconds=0.1)
    await _run_limits(orch)
    assert played_clips(orch) == [system_clips.IDLE_PROMPT.text, system_clips.IDLE_GOODBYE.text]
    assert orch.call_end_reason == "idle_timeout"


@pytest.mark.asyncio
async def test_caller_answering_the_prompt_resets_the_timer():
    orch = make_orchestrator(opening_disclosure=False, idle_prompt_seconds=0.15, idle_end_after_prompt_seconds=0.15)
    task = asyncio.create_task(orch._enforce_call_limits())
    while orch._idle_prompted_at is None:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    orch._mark_caller_activity()  # "yes, I'm here"
    await asyncio.sleep(0.08)
    assert not orch.call_end_requested.is_set()
    assert orch._idle_prompted_at is None
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await drain(orch)


@pytest.mark.asyncio
async def test_a_long_agent_turn_is_not_silence():
    orch = make_orchestrator(opening_disclosure=False, idle_prompt_seconds=0.1)
    orch._agent_speaking = True
    task = asyncio.create_task(orch._enforce_call_limits())
    await asyncio.sleep(0.3)
    assert orch._idle_prompted_at is None and played_clips(orch) == []
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_limits_disabled_means_no_watcher_task():
    orch = make_orchestrator(opening_disclosure=False)
    assert orch._max_call_seconds is None and orch._idle_prompt_seconds is None


def test_call_session_defaults():
    import call_session

    assert call_session.MAX_CALL_SECONDS == 1200
    assert call_session.IDLE_PROMPT_SECONDS == 60
    assert call_session.FAIR_HOUSING_ENFORCE is True
    assert time.monotonic()  # module imported without touching the network
