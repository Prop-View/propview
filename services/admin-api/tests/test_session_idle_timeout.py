"""PV-AUTH-02 (2026-12-11): idle timeout, recent re-auth for sensitive
actions, and account-link tokens kept out of query strings. Real Postgres +
Redis; time is simulated by moving session timestamps back in the DB."""

from __future__ import annotations

import os
import sys
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("PLATFORM_OPERATOR_TOKEN", "test-platform-token")
os.environ.setdefault("RATE_LIMIT_AUTH_REQUESTS_PER_WINDOW", "10000")
os.environ.setdefault("RATE_LIMIT_ADMIN_REQUESTS_PER_WINDOW", "10000")
os.environ.setdefault("RATE_LIMIT_DASHBOARD_REQUESTS_PER_WINDOW", "10000")
os.environ.setdefault("RATE_LIMIT_PROVISION_REQUESTS_PER_WINDOW", "10000")

import re  # noqa: E402

from _helpers import (  # noqa: E402
    PASSWORD,
    age_session,
    bearer,
    cleanup_tenant,
    signup_and_login,
)
from auth import SESSION_IDLE_MINUTES  # noqa: E402
from db import tenant_connection  # noqa: E402
from main import app  # noqa: E402


@pytest.fixture
def api():
    tenants: list[str] = []
    with TestClient(app) as client:
        yield client, tenants
        for tenant_id in tenants:
            client.portal.call(cleanup_tenant, tenant_id)


def test_idle_session_is_rejected(api, monkeypatch):
    client, tenants = api
    tenant_id, session, _ = signup_and_login(client, tenants, monkeypatch)
    assert SESSION_IDLE_MINUTES == 30
    assert client.get(f"/auth/{tenant_id}/me", headers=bearer(session)).status_code == 200
    client.portal.call(lambda: age_session(tenant_id, idle_by=timedelta(minutes=31)))
    assert client.get(f"/auth/{tenant_id}/me", headers=bearer(session)).status_code == 401


def test_activity_refreshes_idle_clock_but_not_absolute_ttl(api, monkeypatch):
    client, tenants = api
    tenant_id, session, _ = signup_and_login(client, tenants, monkeypatch)
    client.portal.call(lambda: age_session(tenant_id, idle_by=timedelta(minutes=25)))
    assert client.get(f"/auth/{tenant_id}/me", headers=bearer(session)).status_code == 200
    # Another 25 minutes: still alive, because the previous request reset it.
    client.portal.call(lambda: age_session(tenant_id, idle_by=timedelta(minutes=25)))
    assert client.get(f"/auth/{tenant_id}/me", headers=bearer(session)).status_code == 200

    async def expire_absolute():
        async with tenant_connection(tenant_id) as conn:
            await conn.execute(
                "UPDATE account_sessions SET expires_at = now() - interval '1 second' WHERE tenant_id = $1",
                tenant_id,
            )

    client.portal.call(expire_absolute)
    assert client.get(f"/auth/{tenant_id}/me", headers=bearer(session)).status_code == 401


def test_sensitive_actions_need_recent_reauth(api, monkeypatch):
    client, tenants = api
    tenant_id, session, _ = signup_and_login(client, tenants, monkeypatch)
    headers = bearer(session)
    # Fresh login counts as re-authentication.
    assert client.get(f"/admin/tenants/{tenant_id}/privacy/export", headers=headers).status_code == 200
    assert client.post(f"/admin/tenants/{tenant_id}/webhooks/999999/rotate-secret", headers=headers).status_code == 404

    client.portal.call(lambda: age_session(tenant_id, reauth_by=timedelta(minutes=11)))
    for method, path, body in (
        ("get", f"/admin/tenants/{tenant_id}/privacy/export", None),
        ("delete", f"/admin/tenants/{tenant_id}/privacy/data", {"confirm_tenant_id": tenant_id}),
        ("post", f"/admin/tenants/{tenant_id}/webhooks/999999/rotate-secret", None),
        ("post", f"/admin/tenants/{tenant_id}/webhooks", {"target_url": "https://example.com/hook", "events": ["lead.created"]}),
        ("post", f"/auth/{tenant_id}/mfa/enroll", None),
    ):
        response = client.request(method.upper(), path, headers=headers, json=body)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["detail"] == "reauth_required"

    # Ordinary reads are unaffected.
    assert client.get(f"/admin/tenants/{tenant_id}/team", headers=headers).status_code == 200

    reauth = client.post(f"/auth/{tenant_id}/reauthenticate", headers=headers, json={"password": PASSWORD})
    assert reauth.status_code == 200
    assert client.get(f"/admin/tenants/{tenant_id}/privacy/export", headers=headers).status_code == 200

    async def audit_actions():
        async with tenant_connection(tenant_id) as conn:
            rows = await conn.fetch("SELECT action FROM audit_log WHERE tenant_id = $1", tenant_id)
        return {row["action"] for row in rows}

    actions = client.portal.call(audit_actions)
    assert {"account.reauthenticated", "tenant.data_exported"} <= actions


def test_machine_api_key_is_not_subject_to_reauth(api):
    client, tenants = api
    from _helpers import new_tenant_id

    tenant_id = new_tenant_id()
    tenants.append(tenant_id)
    provision = client.post(
        f"/admin/tenants/{tenant_id}/provision",
        headers=bearer(os.environ["PLATFORM_OPERATOR_TOKEN"]),
    )
    assert provision.status_code == 200, provision.text
    key = provision.json()["admin_api_key"]
    assert client.get(f"/admin/tenants/{tenant_id}/privacy/export", headers=bearer(key)).status_code == 200


def test_account_link_token_can_move_to_url_fragment(api, monkeypatch):
    client, tenants = api
    sent: list = []
    tenant_id, _, email = signup_and_login(client, tenants, monkeypatch, sent)
    monkeypatch.setenv("ACCOUNT_LINK_TOKEN_IN_FRAGMENT", "true")
    assert client.post(
        "/auth/password-reset/request", json={"tenant_slug": tenant_id, "email": email}
    ).status_code == 200
    link = re.search(r"https?://\S+", sent[-1]["body"]).group(0)
    parts = urlsplit(link)
    assert "token" not in parts.query and parts.query == f"tenant={tenant_id}"
    token = parts.fragment.removeprefix("token=")
    assert len(token) >= 20
    # The token is only ever accepted in the POST body.
    reset = client.post(
        "/auth/password-reset/confirm",
        json={"tenant_slug": tenant_id, "token": token, "password": "a-fresh-secure-password-7"},
    )
    assert reset.status_code == 200, reset.text
