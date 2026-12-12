"""PV-AUTH-01 (2026-12-11): TOTP MFA, common-password screening,
per-account lockout, owner-MFA policy knob, generic signup errors, and
proxy-aware client IP. Real Postgres + Redis; SMTP faked at send_email."""

from __future__ import annotations

import base64
import os
import sys
import time
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("PLATFORM_OPERATOR_TOKEN", "test-platform-token")
os.environ.setdefault("RATE_LIMIT_AUTH_REQUESTS_PER_WINDOW", "10000")
os.environ.setdefault("RATE_LIMIT_ADMIN_REQUESTS_PER_WINDOW", "10000")
os.environ.setdefault("RATE_LIMIT_DASHBOARD_REQUESTS_PER_WINDOW", "10000")

import mfa  # noqa: E402
import rate_limit  # noqa: E402
from _helpers import (  # noqa: E402
    PASSWORD,
    age_session,
    bearer,
    cleanup_tenant,
    fake_email,
    new_tenant_id,
    signup_and_login,
)
from crypto import decrypt  # noqa: E402
from db import tenant_connection  # noqa: E402
from main import _install_proxy_headers, app  # noqa: E402
from password_policy import is_common_password  # noqa: E402


@pytest.fixture
def api():
    tenants: list[str] = []
    with TestClient(app) as client:
        yield client, tenants
        for tenant_id in tenants:
            client.portal.call(cleanup_tenant, tenant_id)


def _enroll(client, tenant_id: str, session: str) -> tuple[bytes, list[str]]:
    enroll = client.post(f"/auth/{tenant_id}/mfa/enroll", headers=bearer(session))
    assert enroll.status_code == 200, enroll.text
    body = enroll.json()
    assert body["otpauth_uri"].startswith("otpauth://totp/")
    padded = body["secret"] + "=" * (-len(body["secret"]) % 8)
    secret = base64.b32decode(padded)
    # Confirm with the code for the *previous* step so the login below can
    # use the current one (an accepted step can never be reused).
    code = mfa.generate_totp(secret, time.time() - 30)
    confirm = client.post(
        f"/auth/{tenant_id}/mfa/confirm", headers=bearer(session), json={"code": code}
    )
    assert confirm.status_code == 200, confirm.text
    codes = confirm.json()["recovery_codes"]
    assert len(codes) == 10 and len(set(codes)) == 10
    return secret, codes


def _login(client, tenant_id, email, **extra):
    return client.post(
        "/auth/login",
        json={"tenant_slug": tenant_id, "email": email, "password": PASSWORD, **extra},
    )


@pytest.mark.parametrize(
    "password",
    ["password1234", "Password2026!!", "qwerty123456", "aaaaaaaaaaaa", "abcabcabcabc", "123456789012", "Welcome12345!"],
)
def test_common_passwords_are_detected(password):
    assert is_common_password(password)


def test_personal_and_strong_passwords():
    assert is_common_password("owner-name2024!", email="owner-name@example.com")
    assert not is_common_password(PASSWORD)
    assert not is_common_password("cobalt-heron-lantern-42")


def test_signup_and_reset_reject_common_passwords(api, monkeypatch):
    client, tenants = api
    sent: list = []
    fake_email(monkeypatch, sent)
    tenant_id = new_tenant_id()
    response = client.post(
        "/auth/signup",
        json={
            "tenant_slug": tenant_id,
            "tenant_name": "Test Agency",
            "owner_name": "Test Owner",
            "email": f"owner-{tenant_id}@example.com",
            "password": "Password2026!!",
        },
    )
    assert response.status_code == 422
    assert "too common" in response.json()["detail"]
    assert sent == []  # nothing was created
    # Password-reset confirm applies the same screen before touching tokens.
    reset = client.post(
        "/auth/password-reset/confirm",
        json={"tenant_slug": tenant_id, "token": "x" * 40, "password": "qwerty123456"},
    )
    assert reset.status_code == 422


def test_duplicate_signup_is_indistinguishable(api, monkeypatch):
    client, tenants = api
    sent: list = []
    tenant_id, _, _ = signup_and_login(client, tenants, monkeypatch, sent)
    again = client.post(
        "/auth/signup",
        json={
            "tenant_slug": tenant_id,
            "tenant_name": "Copycat",
            "owner_name": "Someone Else",
            "email": "someone-else@example.com",
            "password": "another-secure-password-9",
        },
    )
    assert again.status_code == 200
    assert again.json() == {"tenant_slug": tenant_id, "status": "verification_required"}
    assert sent[-1]["recipient"] == "someone-else@example.com"
    assert "not available" in sent[-1]["body"]
    assert "token=" not in sent[-1]["body"]


def test_totp_enrollment_login_replay_and_recovery_codes(api, monkeypatch):
    client, tenants = api
    tenant_id, session, email = signup_and_login(client, tenants, monkeypatch)
    secret, recovery_codes = _enroll(client, tenant_id, session)

    async def stored():
        async with tenant_connection(tenant_id) as conn:
            return await conn.fetchrow(
                "SELECT mfa_secret_encrypted, mfa_pending_secret_encrypted FROM account_users WHERE tenant_id = $1",
                tenant_id,
            )

    row = client.portal.call(stored)
    assert row["mfa_pending_secret_encrypted"] is None
    assert base64.b32encode(secret) not in bytes(row["mfa_secret_encrypted"])
    assert base64.b64decode(decrypt(bytes(row["mfa_secret_encrypted"]))) == secret

    status = client.get(f"/auth/{tenant_id}/mfa", headers=bearer(session)).json()
    assert status["enabled"] is True and status["recovery_codes_remaining"] == 10

    assert _login(client, tenant_id, email).json()["detail"] == "mfa_required"
    assert _login(client, tenant_id, email, mfa_code="000000").status_code == 401
    code = mfa.generate_totp(secret)
    ok = _login(client, tenant_id, email, mfa_code=code)
    assert ok.status_code == 200, ok.text
    assert ok.json()["user"]["mfa_enabled"] is True
    # Same code again inside its window: refused (replay protection).
    assert _login(client, tenant_id, email, mfa_code=code).status_code == 401

    recovery = _login(client, tenant_id, email, recovery_code=recovery_codes[0].upper())
    assert recovery.status_code == 200
    assert _login(client, tenant_id, email, recovery_code=recovery_codes[0]).status_code == 401
    assert client.get(f"/auth/{tenant_id}/mfa", headers=bearer(session)).json()["recovery_codes_remaining"] == 9

    # Wrong password with a right code still fails as a password failure.
    wrong = client.post(
        "/auth/login",
        json={"tenant_slug": tenant_id, "email": email, "password": "not-the-password", "mfa_code": "123456"},
    )
    assert wrong.status_code == 401 and wrong.json()["detail"] == "Invalid email or password"


def test_enrollment_needs_recent_reauth_and_disable_needs_it_too(api, monkeypatch):
    client, tenants = api
    tenant_id, session, email = signup_and_login(client, tenants, monkeypatch)
    client.portal.call(lambda: age_session(tenant_id, reauth_by=timedelta(minutes=11)))
    stale = client.post(f"/auth/{tenant_id}/mfa/enroll", headers=bearer(session))
    assert stale.status_code == 403 and stale.json()["detail"] == "reauth_required"
    bad = client.post(f"/auth/{tenant_id}/reauthenticate", headers=bearer(session), json={"password": "nope"})
    assert bad.status_code == 401
    good = client.post(f"/auth/{tenant_id}/reauthenticate", headers=bearer(session), json={"password": PASSWORD})
    assert good.status_code == 200
    secret, _ = _enroll(client, tenant_id, session)

    client.portal.call(lambda: age_session(tenant_id, reauth_by=timedelta(minutes=11)))
    assert client.post(f"/auth/{tenant_id}/mfa/disable", headers=bearer(session)).status_code == 403
    # With MFA on, the password alone no longer re-authenticates.
    assert client.post(
        f"/auth/{tenant_id}/reauthenticate", headers=bearer(session), json={"password": PASSWORD}
    ).status_code == 401
    assert client.post(
        f"/auth/{tenant_id}/reauthenticate", headers=bearer(session), json={"mfa_code": mfa.generate_totp(secret)}
    ).status_code == 200
    disabled = client.post(f"/auth/{tenant_id}/mfa/disable", headers=bearer(session))
    assert disabled.status_code == 200
    assert _login(client, tenant_id, email).status_code == 200


def test_per_account_lockout_is_independent_of_account_existence(api, monkeypatch):
    client, tenants = api
    tenant_id, _, email = signup_and_login(client, tenants, monkeypatch)
    monkeypatch.setattr(rate_limit, "LOGIN_ACCOUNT_MAX_FAILURES", 3)
    for _ in range(3):
        response = client.post(
            "/auth/login", json={"tenant_slug": tenant_id, "email": email, "password": "wrong-password-x"}
        )
        assert response.status_code == 401
    locked = _login(client, tenant_id, email)
    assert locked.status_code == 429  # even with the right password

    ghost = f"ghost-{tenant_id}@example.com"
    for _ in range(3):
        assert client.post(
            "/auth/login", json={"tenant_slug": tenant_id, "email": ghost, "password": "wrong-password-x"}
        ).status_code == 401
    ghost_locked = client.post(
        "/auth/login", json={"tenant_slug": tenant_id, "email": ghost, "password": "wrong-password-x"}
    )
    assert ghost_locked.status_code == 429
    assert ghost_locked.json() == locked.json()

    async def clear():
        await rate_limit.clear_account_failures(tenant_id, email)
        await rate_limit.clear_account_failures(tenant_id, ghost)

    client.portal.call(clear)
    assert _login(client, tenant_id, email).status_code == 200


def test_owner_mfa_policy_knob_forces_enrollment(api, monkeypatch):
    client, tenants = api
    tenant_id, _, email = signup_and_login(client, tenants, monkeypatch)
    monkeypatch.setenv("MFA_REQUIRED_FOR_OWNERS", "true")
    login = _login(client, tenant_id, email)
    assert login.status_code == 200 and login.json()["mfa_enrollment_required"] is True
    session = login.json()["access_token"]
    blocked = client.get(f"/admin/tenants/{tenant_id}/team", headers=bearer(session))
    assert blocked.status_code == 403 and blocked.json()["detail"] == "mfa_enrollment_required"
    assert client.get(f"/auth/{tenant_id}/me", headers=bearer(session)).status_code == 200
    secret, _ = _enroll(client, tenant_id, session)
    assert client.get(f"/admin/tenants/{tenant_id}/team", headers=bearer(session)).status_code == 200
    refused = client.post(f"/auth/{tenant_id}/mfa/disable", headers=bearer(session))
    assert refused.status_code == 403 and "required" in refused.json()["detail"]


def test_client_ip_ignores_forwarded_headers_unless_proxy_trusted():
    probe = FastAPI()

    @probe.get("/ip")
    async def ip(request: Request):
        return {"ip": rate_limit.client_ip(request)}

    with TestClient(probe) as client:
        assert client.get("/ip", headers={"X-Forwarded-For": "203.0.113.9"}).json()["ip"] == "testclient"

    trusted = FastAPI()
    trusted.get("/ip")(ip)
    _install_proxy_headers(trusted, "testclient")
    with TestClient(trusted) as client:
        assert client.get("/ip", headers={"X-Forwarded-For": "203.0.113.9"}).json()["ip"] == "203.0.113.9"
