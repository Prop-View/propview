"""PV-TEL-03 / PV-CONS-01 (2026-12-11): signed Twilio inbound-SMS webhook.

Requests are signed exactly as Twilio signs them, with twilio's own
RequestValidator.compute_signature, against a real local Postgres/Redis.
Synthetic numbers only (+155555501xx)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import asyncpg
import pytest
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _helpers import cleanup_tenant, new_tenant_id  # noqa: E402
from db import tenant_connection  # noqa: E402
from main import app  # noqa: E402

AUTH_TOKEN = "test-twilio-auth-token-0000000000"
PUBLIC_BASE = "https://api.example.com"
URL = PUBLIC_BASE + "/webhooks/twilio/sms"
TENANT_NUMBER = "+15555550161"
CALLER = "+15555550162"


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", AUTH_TOKEN)
    monkeypatch.setenv("PUBLIC_BASE_URL", PUBLIC_BASE + "/")
    tenant_id = new_tenant_id("test-twilio")

    async def register():
        conn = await asyncpg.connect(os.environ["PLATFORM_DATABASE_URL"])
        try:
            await conn.execute(
                "SELECT public.platform_upsert_tenant($1, 'Twilio Test', 'active', 'starter')", tenant_id
            )
            await conn.execute("SELECT public.platform_set_tenant_phone_number($1, $2)", TENANT_NUMBER, tenant_id)
        finally:
            await conn.close()
        async with tenant_connection(tenant_id) as tconn:
            await tconn.execute(
                "INSERT INTO tenant_settings (tenant_id, agency_name) VALUES ($1, 'Acme & Sons Realty')",
                tenant_id,
            )

    with TestClient(app) as client:
        client.portal.call(register)
        yield client, tenant_id
        client.portal.call(cleanup_tenant, tenant_id)


def _post(client, params: dict, *, signature: str | None = "auto", url: str = URL):
    headers = {}
    if signature == "auto":
        headers["X-Twilio-Signature"] = RequestValidator(AUTH_TOKEN).compute_signature(url, params)
    elif signature is not None:
        headers["X-Twilio-Signature"] = signature
    return client.post("/webhooks/twilio/sms", data=params, headers=headers)


def _params(body: str, from_number: str = CALLER) -> dict:
    return {
        "MessageSid": "SM" + "0" * 32,
        "AccountSid": "AC" + "0" * 32,
        "From": from_number,
        "To": TENANT_NUMBER,
        "Body": body,
    }


async def _consents(tenant_id: str):
    async with tenant_connection(tenant_id) as conn:
        return await conn.fetch(
            """
            SELECT c.phone_number, r.purpose, r.granted, r.capture_method, r.evidence::text AS evidence
            FROM consent_records r JOIN contacts c ON c.id = r.contact_id AND c.tenant_id = r.tenant_id
            WHERE r.tenant_id = $1 ORDER BY r.id
            """,
            tenant_id,
        )


def test_unsigned_and_badly_signed_requests_are_rejected(api):
    client, tenant_id = api
    assert _post(client, _params("STOP"), signature=None).status_code == 403
    assert _post(client, _params("STOP"), signature="bm90LWEtc2lnbmF0dXJl").status_code == 403
    # Signed for a different URL (what you get if the public URL is rebuilt wrong).
    assert _post(client, _params("STOP"), url="http://testserver/webhooks/twilio/sms").status_code == 403
    # Signed, then a parameter tampered with.
    params = _params("START")
    signature = RequestValidator(AUTH_TOKEN).compute_signature(URL, params)
    assert _post(client, {**params, "Body": "STOP"}, signature=signature).status_code == 403
    assert client.portal.call(_consents, tenant_id) == []


def test_fails_closed_without_auth_token_or_public_url(api, monkeypatch):
    client, _ = api
    monkeypatch.delenv("TWILIO_AUTH_TOKEN")
    assert _post(client, _params("STOP")).status_code == 500
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", AUTH_TOKEN)
    monkeypatch.delenv("PUBLIC_BASE_URL")
    assert _post(client, _params("STOP")).status_code == 500


@pytest.mark.parametrize("keyword", ["STOP", "stopall", " Unsubscribe ", "CANCEL", "END", "QUIT"])
def test_opt_out_keywords_record_marketing_revocation(api, keyword):
    client, tenant_id = api
    response = _post(client, _params(keyword))
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    assert response.text.endswith("<Response/>")
    rows = client.portal.call(_consents, tenant_id)
    assert len(rows) == 1
    row = rows[0]
    assert (row["phone_number"], row["purpose"], row["granted"], row["capture_method"]) == (
        CALLER, "marketing", False, "other",
    )
    assert '"channel": "sms"' in row["evidence"] and keyword.strip().upper() in row["evidence"]


def test_start_after_stop_and_latest_row_decides(api):
    client, tenant_id = api
    assert _post(client, _params("STOP")).status_code == 200
    assert _post(client, _params("UNSTOP")).status_code == 200
    rows = client.portal.call(_consents, tenant_id)
    assert [row["granted"] for row in rows] == [False, True]

    async def audit():
        async with tenant_connection(tenant_id) as conn:
            return [r["action"] for r in await conn.fetch(
                "SELECT action FROM audit_log WHERE tenant_id = $1 ORDER BY id", tenant_id
            )]

    assert client.portal.call(audit) == ["consent.sms_opt_out", "consent.sms_opt_in"]


def test_help_returns_escaped_help_text_and_records_nothing(api):
    client, tenant_id = api
    response = _post(client, _params("help"))
    assert response.status_code == 200
    assert "<Message>Acme &amp; Sons Realty:" in response.text
    assert "Reply STOP" in response.text
    assert client.portal.call(_consents, tenant_id) == []


def test_other_messages_and_unknown_numbers_are_ignored(api):
    client, tenant_id = api
    assert _post(client, _params("stop texting me about the condo")).text.endswith("<Response/>")
    unknown = {**_params("STOP"), "To": "+15555550199"}
    assert _post(client, unknown).status_code == 200
    assert client.portal.call(_consents, tenant_id) == []
