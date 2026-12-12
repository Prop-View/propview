"""PV-DISC-04: runtime kill switch, orchestrator side.

Real Redis for the flag contract (presence = disabled, JSON value,
global + per-tenant keys), plus the env-var override and the fail-open
path on an unreachable Redis. Then the two places it is enforced: at
dispatch (call_session, before any Gemini session exists) and mid-call
(the orchestrator's poll).

Run: python -m pytest tests/test_kill_switch.py -v
"""

import json
import logging
import uuid
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import redis.asyncio as redis_asyncio

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _security_helpers import drain, make_orchestrator, played_clips, with_transfer  # noqa: E402

import system_clips  # noqa: E402
from kill_switch import GLOBAL_KEY, is_ai_disabled, tenant_key  # noqa: E402

REDIS_URL = "redis://localhost:6379"


@pytest_asyncio.fixture
async def redis_client():
    client = redis_asyncio.from_url(REDIS_URL)
    yield client
    await client.aclose()


def _tenant() -> str:
    return f"ks-tenant-{uuid.uuid4().hex[:8]}"


def _value(reason: str) -> str:
    return json.dumps({"reason": reason, "set_by": "ops@example.test", "set_at": "2026-12-11T00:00:00Z"})


@pytest.mark.asyncio
async def test_no_keys_means_enabled(redis_client, monkeypatch):
    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    assert await is_ai_disabled(redis_client, _tenant()) == (False, "")


@pytest.mark.asyncio
async def test_tenant_key_disables_only_that_tenant(redis_client, monkeypatch):
    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    tenant, other = _tenant(), _tenant()
    await redis_client.set(tenant_key(tenant), _value("bad prompt release"))
    try:
        assert await is_ai_disabled(redis_client, tenant) == (True, "tenant:bad prompt release")
        assert await is_ai_disabled(redis_client, other) == (False, "")
    finally:
        await redis_client.delete(tenant_key(tenant))


@pytest.mark.asyncio
async def test_global_key_disables_everyone_and_wins(redis_client, monkeypatch):
    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    tenant = _tenant()
    # The global key is shared state: make sure a crashed run cannot leave it set.
    await redis_client.set(GLOBAL_KEY, _value("provider incident"), ex=30)
    await redis_client.set(tenant_key(tenant), _value("tenant reason"), ex=30)
    try:
        assert await is_ai_disabled(redis_client, tenant) == (True, "global:provider incident")
        assert (await is_ai_disabled(redis_client, _tenant()))[0] is True
    finally:
        await redis_client.delete(GLOBAL_KEY, tenant_key(tenant))


@pytest.mark.asyncio
async def test_presence_alone_disables_even_with_garbage_value(redis_client, monkeypatch):
    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    tenant = _tenant()
    await redis_client.set(tenant_key(tenant), "not json")
    try:
        assert await is_ai_disabled(redis_client, tenant) == (True, "tenant:unspecified")
    finally:
        await redis_client.delete(tenant_key(tenant))


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["1", "true", "YES"])
async def test_env_var_disables_without_redis(monkeypatch, value):
    monkeypatch.setenv("AI_KILL_SWITCH", value)
    assert await is_ai_disabled(None, _tenant()) == (True, "env:AI_KILL_SWITCH")


@pytest.mark.asyncio
async def test_unreachable_redis_fails_open_loudly(monkeypatch, caplog):
    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    dead = redis_asyncio.from_url("redis://127.0.0.1:1", socket_connect_timeout=0.5)
    try:
        with caplog.at_level(logging.ERROR, logger="kill_switch"):
            assert await is_ai_disabled(dead, _tenant()) == (False, "redis_unavailable")
    finally:
        await dead.aclose()
    assert "KILL SWITCH CHECK FAILED" in caplog.text


@pytest.mark.asyncio
async def test_env_var_still_works_when_redis_is_down(monkeypatch):
    monkeypatch.setenv("AI_KILL_SWITCH", "1")
    dead = redis_asyncio.from_url("redis://127.0.0.1:1", socket_connect_timeout=0.5)
    try:
        assert (await is_ai_disabled(dead, _tenant()))[0] is True
    finally:
        await dead.aclose()


# ---- enforcement at dispatch ----


@pytest.mark.asyncio
async def test_dispatch_check_runs_before_any_gemini_session(redis_client, monkeypatch):
    import call_session

    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    tenant = _tenant()
    await redis_client.set(tenant_key(tenant), _value("maintenance"))
    handled = AsyncMock()
    enabled_path = AsyncMock()
    monkeypatch.setattr(call_session, "handle_disabled_call", handled)
    monkeypatch.setattr(call_session, "_run_enabled_call", enabled_path)
    monkeypatch.setattr(call_session, "REDIS_URL", REDIS_URL)
    monkeypatch.setattr(call_session, "DATABASE_URL", None)
    from _security_helpers import FakeRoom

    try:
        await call_session._run_orchestrator_on_room(FakeRoom(), tenant)
    finally:
        await redis_client.delete(tenant_key(tenant))
    handled.assert_awaited_once()
    assert handled.await_args.args[3] == "tenant:maintenance"
    enabled_path.assert_not_awaited()


@pytest.mark.asyncio
async def test_dispatch_proceeds_when_enabled(monkeypatch):
    import call_session
    from _security_helpers import FakeRoom

    monkeypatch.delenv("AI_KILL_SWITCH", raising=False)
    handled, enabled_path = AsyncMock(), AsyncMock()
    monkeypatch.setattr(call_session, "handle_disabled_call", handled)
    monkeypatch.setattr(call_session, "_run_enabled_call", enabled_path)
    monkeypatch.setattr(call_session, "REDIS_URL", REDIS_URL)
    await call_session._run_orchestrator_on_room(FakeRoom(), _tenant())
    handled.assert_not_awaited()
    enabled_path.assert_awaited_once()


# ---- enforcement mid-call ----


@pytest.mark.asyncio
async def test_mid_call_switch_transfers_when_broker_configured(monkeypatch):
    import orchestrator as orchestrator_module

    monkeypatch.setattr(orchestrator_module, "send_sms", AsyncMock(return_value="SM_test"))
    checks = iter([(False, ""), (True, "tenant:incident")])
    orch = with_transfer(
        make_orchestrator(
            opening_disclosure=False,
            kill_switch_check=AsyncMock(side_effect=lambda: next(checks)),
            kill_switch_poll_seconds=0.01,
        )
    )
    await orch._watch_kill_switch()
    await drain(orch)

    assert played_clips(orch) == [system_clips.KILL_SWITCH_TRANSFER.text]
    orch._lk_api.sip.transfer_sip_participant.assert_awaited_once()
    assert orch._ai_audio_blocked is True
    assert not orch.call_end_requested.is_set()


@pytest.mark.asyncio
async def test_mid_call_switch_ends_politely_without_broker():
    orch = make_orchestrator(
        opening_disclosure=False,
        kill_switch_check=AsyncMock(return_value=(True, "global:incident")),
        kill_switch_poll_seconds=0.01,
    )
    await orch._watch_kill_switch()
    await drain(orch)

    assert played_clips(orch) == [system_clips.KILL_SWITCH_GOODBYE.text]
    assert orch.call_end_requested.is_set()
    assert orch.call_end_reason == "kill_switch"


@pytest.mark.asyncio
async def test_model_audio_is_dropped_once_switch_fires():
    from gemini_live_client import AudioChunk

    async def events():
        yield AudioChunk(data=b"\x00\x00" * 480)

    orch = make_orchestrator(opening_disclosure=False)
    orch._gemini.receive_events = events
    orch._ai_audio_blocked = True
    await orch._run_forward_gemini_audio_to_room()
    orch._publish_source.capture_frame.assert_not_awaited()


@pytest.mark.asyncio
async def test_checker_exception_fails_open():
    orch = make_orchestrator(
        opening_disclosure=False,
        kill_switch_check=AsyncMock(side_effect=[RuntimeError("boom"), (True, "x")]),
        kill_switch_poll_seconds=0.01,
    )
    await orch._watch_kill_switch()
    await drain(orch)
    assert orch.call_end_requested.is_set()  # survived the first error, acted on the second
