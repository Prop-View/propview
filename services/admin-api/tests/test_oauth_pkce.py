"""PV-AUTH-05 (2026-12-11): PKCE S256 and optional browser binding for the
Google Calendar OAuth flow. Real Postgres/Redis; only Google's token
endpoint is replaced (outbound API boundary), as in test_phase3."""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import calendar_oauth  # noqa: E402
from _helpers import bearer, cleanup_tenant, signup_and_login  # noqa: E402
from db import tenant_connection  # noqa: E402
from main import app  # noqa: E402


@pytest.fixture
def owner(monkeypatch):
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "test-client")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("GOOGLE_OAUTH_REDIRECT_URI", "http://localhost:8001/auth/calendar/google/callback")
    monkeypatch.setenv("GOOGLE_OAUTH_STATE_SECRET", "a-test-only-state-signing-secret")
    tenants: list[str] = []
    exchanges: list[dict] = []

    class FakeResponse:
        status_code = 200
        is_error = False

        def json(self):
            return {"access_token": "a", "refresh_token": "r"}

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, data, headers):
            exchanges.append(data)
            return FakeResponse()

    monkeypatch.setattr(calendar_oauth.httpx, "AsyncClient", FakeClient)
    with TestClient(app) as client:
        tenant_id, session, _ = signup_and_login(client, tenants, monkeypatch)
        yield client, tenant_id, bearer(session), exchanges
        for tid in tenants:
            client.portal.call(cleanup_tenant, tid)


def test_pkce_s256_round_trip_and_single_use(owner):
    client, tenant_id, headers, exchanges = owner
    connect = client.get(f"/admin/tenants/{tenant_id}/calendar/google/connect", headers=headers)
    assert connect.status_code == 200
    params = parse_qs(urlsplit(connect.json()["authorization_url"]).query)
    assert params["code_challenge_method"] == ["S256"]
    challenge = params["code_challenge"][0]

    async def stored_verifier():
        async with tenant_connection(tenant_id) as conn:
            return await conn.fetchval(
                "SELECT google_oauth_code_verifier_encrypted FROM tenant_settings WHERE tenant_id = $1", tenant_id
            )

    assert client.portal.call(stored_verifier) is not None
    callback = client.get(
        "/auth/calendar/google/callback", params={"state": params["state"][0], "code": "c"}, follow_redirects=False
    )
    assert callback.status_code == 303, callback.text
    verifier = exchanges[-1]["code_verifier"]
    assert 43 <= len(verifier) <= 128
    assert calendar_oauth.pkce_challenge(verifier) == challenge
    assert verifier not in connect.text
    assert client.portal.call(stored_verifier) is None  # cleared on use


def test_browser_binding_rejects_state_from_another_browser(owner, monkeypatch):
    client, tenant_id, headers, _ = owner
    monkeypatch.setenv("GOOGLE_OAUTH_BROWSER_BINDING", "true")
    connect = client.get(f"/admin/tenants/{tenant_id}/calendar/google/connect", headers=headers)
    set_cookie = connect.headers["set-cookie"]
    assert "HttpOnly" in set_cookie and "Path=/auth/calendar/google/callback" in set_cookie
    assert "samesite=lax" in set_cookie.lower() and "Secure" in set_cookie
    nonce = set_cookie.split(";")[0].split("=", 1)[1]
    state = parse_qs(urlsplit(connect.json()["authorization_url"]).query)["state"][0]
    client.cookies.clear()
    stolen = client.get(
        "/auth/calendar/google/callback", params={"state": state, "code": "c"}, follow_redirects=False
    )
    assert stolen.status_code == 400
    ok = client.get(
        "/auth/calendar/google/callback",
        params={"state": state, "code": "c"},
        headers={"Cookie": f"{calendar_oauth.BINDING_COOKIE}={nonce}"},
        follow_redirects=False,
    )
    assert ok.status_code == 303, ok.text
