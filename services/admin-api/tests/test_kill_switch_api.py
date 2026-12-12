"""PV-DISC-04 (2026-12-11): kill-switch operator/owner API against real
Redis + Postgres. Verifies the exact Redis contract the orchestrator reads."""

from __future__ import annotations

import json
import os
import sys
from datetime import timedelta
from pathlib import Path

import pytest
import redis.asyncio as redis
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _helpers import PASSWORD, age_session, bearer, cleanup_tenant, signup_and_login  # noqa: E402
from conftest import purge_test_audit_rows  # noqa: E402
from db import tenant_connection  # noqa: E402
from main import app  # noqa: E402

GLOBAL_KEY = "propview:killswitch:global"
PLATFORM = {"Authorization": f"Bearer {os.environ['PLATFORM_OPERATOR_TOKEN']}"}


async def _redis_get(key):
    client = redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379"), decode_responses=True)
    try:
        return await client.get(key)
    finally:
        await client.aclose()


async def _redis_set(key, value):
    client = redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379"), decode_responses=True)
    try:
        if value is None:
            await client.delete(key)
        else:
            await client.set(key, value)
    finally:
        await client.aclose()


async def _audit_actions(tenant_id):
    async with tenant_connection(tenant_id) as conn:
        rows = await conn.fetch("SELECT action, metadata::text AS m FROM audit_log WHERE tenant_id = $1 ORDER BY id", tenant_id)
    return [(r["action"], json.loads(r["m"])) for r in rows]


@pytest.fixture
def api():
    tenants: list[str] = []
    with TestClient(app) as client:
        yield client, tenants
        for tenant_id in tenants:
            client.portal.call(_redis_set, f"propview:killswitch:tenant:{tenant_id}", None)
            client.portal.call(cleanup_tenant, tenant_id)


def test_global_switch_operator_only_and_contract(api):
    client, _ = api
    previous = client.portal.call(_redis_get, GLOBAL_KEY)
    try:
        assert client.put("/admin/platform/kill-switch", json={"reason": "x"}).status_code == 401
        set_resp = client.put("/admin/platform/kill-switch", json={"reason": "Gemini incident"}, headers=PLATFORM)
        assert set_resp.status_code == 200, set_resp.text
        stored = json.loads(client.portal.call(_redis_get, GLOBAL_KEY))
        assert set(stored) == {"reason", "set_by", "set_at"}
        assert stored["reason"] == "Gemini incident" and stored["set_by"] == "platform_operator"
        assert client.get("/admin/platform/kill-switch", headers=PLATFORM).json()["global"]["active"] is True
        assert client.delete("/admin/platform/kill-switch", headers=PLATFORM).json()["cleared"] is True
        assert client.portal.call(_redis_get, GLOBAL_KEY) is None
        actions = [a for a, _ in client.portal.call(_audit_actions, "_platform")]
        assert actions[-2:] == ["kill_switch.global_enabled", "kill_switch.global_cleared"]
    finally:
        client.portal.call(_redis_set, GLOBAL_KEY, previous)
        client.portal.call(purge_test_audit_rows, "_platform")


def test_owner_sets_and_clears_own_tenant_with_recent_reauth(api, monkeypatch):
    client, tenants = api
    tenant_id, session, _ = signup_and_login(client, tenants, monkeypatch)
    headers = bearer(session)
    key = f"propview:killswitch:tenant:{tenant_id}"
    assert client.get(f"/admin/tenants/{tenant_id}/kill-switch", headers=headers).json()["tenant"] == {"active": False}

    on = client.put(f"/admin/tenants/{tenant_id}/kill-switch", headers=headers, json={"reason": "Pausing AI for training"})
    assert on.status_code == 200, on.text
    stored = json.loads(client.portal.call(_redis_get, key))
    assert stored["set_by"].startswith("user:") and "@" not in stored["set_by"]

    client.portal.call(lambda: age_session(tenant_id, reauth_by=timedelta(minutes=11)))
    stale = client.delete(f"/admin/tenants/{tenant_id}/kill-switch", headers=headers)
    assert stale.status_code == 403 and stale.json()["detail"] == "reauth_required"
    assert client.post(f"/auth/{tenant_id}/reauthenticate", headers=headers, json={"password": PASSWORD}).status_code == 200
    off = client.delete(f"/admin/tenants/{tenant_id}/kill-switch", headers=headers)
    assert off.status_code == 200 and off.json()["cleared"] is True
    assert client.portal.call(_redis_get, key) is None
    actions = [a for a, _ in client.portal.call(_audit_actions, tenant_id)]
    assert "kill_switch.tenant_enabled" in actions and "kill_switch.tenant_cleared" in actions


def test_owner_cannot_clear_platform_switch_or_touch_other_tenants(api, monkeypatch):
    client, tenants = api
    tenant_id, session, _ = signup_and_login(client, tenants, monkeypatch)
    other_id, _, _ = signup_and_login(client, tenants, monkeypatch)
    headers = bearer(session)
    assert client.put(
        f"/admin/platform/tenants/{tenant_id}/kill-switch", headers=PLATFORM, json={"reason": "Abuse review"}
    ).status_code == 200
    assert client.delete(f"/admin/tenants/{tenant_id}/kill-switch", headers=headers).status_code == 409
    assert client.put(f"/admin/tenants/{tenant_id}/kill-switch", headers=headers, json={"reason": "x"}).status_code == 409
    # A session for one tenant never authenticates against another tenant.
    assert client.put(f"/admin/tenants/{other_id}/kill-switch", headers=headers, json={"reason": "x"}).status_code == 401
    status = client.get(f"/admin/tenants/{tenant_id}/kill-switch", headers=headers).json()
    assert status["tenant"]["active"] is True and status["tenant"]["set_by"] == "platform_operator"
    assert client.delete(f"/admin/platform/tenants/{tenant_id}/kill-switch", headers=PLATFORM).json()["cleared"] is True


def test_reason_is_validated(api):
    client, _ = api
    assert client.put(
        "/admin/platform/tenants/test-x/kill-switch", headers=PLATFORM, json={"reason": "line1\nline2"}
    ).status_code == 422
    assert client.put(
        "/admin/platform/tenants/Not_A_Slug/kill-switch", headers=PLATFORM, json={"reason": "ok"}
    ).status_code == 422
