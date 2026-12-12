"""PV-PRIV-07 (2026-12-11): per-data-subject export and erasure against
real Postgres + Redis. Synthetic numbers only."""

from __future__ import annotations

import os
import sys
from datetime import timedelta
from pathlib import Path

import pytest
import redis.asyncio as redis
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _helpers import age_session, bearer, cleanup_tenant, signup_and_login  # noqa: E402
from db import tenant_connection  # noqa: E402
from main import app  # noqa: E402

SUBJECT = "+15555550181"
BYSTANDER = "+15555550182"


async def _seed(tenant_id: str, phone: str, call_id: str, opted_out: bool = False) -> dict:
    async with tenant_connection(tenant_id) as conn:
        contact = await conn.fetchval(
            "INSERT INTO contacts (tenant_id, full_name, phone_number, email) VALUES ($1, 'Pat Example', $2, $3) RETURNING id",
            tenant_id, phone, f"pat-{call_id}@example.com",
        )
        lead = await conn.fetchval(
            "INSERT INTO leads (tenant_id, contact_id) VALUES ($1, $2) RETURNING id", tenant_id, contact
        )
        await conn.execute(
            "INSERT INTO appointments (tenant_id, lead_id, scheduled_at, agent_name) VALUES ($1, $2, now() + interval '2 days', 'Agent')",
            tenant_id, lead,
        )
        await conn.execute(
            "INSERT INTO interactions (tenant_id, contact_id, lead_id, call_id, transcript) VALUES ($1, $2, $3, $4, 'hello')",
            tenant_id, contact, lead, call_id,
        )
        await conn.execute(
            "INSERT INTO conversation_turns (tenant_id, call_id, turn_index, speaker, text, timestamp_ms) VALUES ($1, $2, 0, 'caller', 'hi there', 0)",
            tenant_id, call_id,
        )
        await conn.execute(
            "INSERT INTO tool_invocations (tenant_id, call_id, tool_name, input_params) VALUES ($1, $2, 'search_properties', '{}')",
            tenant_id, call_id,
        )
        await conn.execute(
            "INSERT INTO call_analytics (tenant_id, call_id, lead_id) VALUES ($1, $2, $3)", tenant_id, call_id, lead
        )
        await conn.execute(
            "INSERT INTO consent_records (tenant_id, contact_id, call_id, purpose, granted, capture_method) VALUES ($1, $2, $3, 'recording', true, 'verbal')",
            tenant_id, contact, call_id,
        )
        if opted_out:
            await conn.execute(
                "INSERT INTO consent_records (tenant_id, contact_id, purpose, granted, capture_method, evidence) VALUES ($1, $2, 'marketing', false, 'other', '{\"channel\":\"sms\",\"keyword\":\"STOP\"}')",
                tenant_id, contact,
            )
    client = redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379"))
    try:
        await client.set(f"caller_verify:number:{tenant_id}:{phone}", 1, ex=60)
        await client.rpush(f"call_context:{call_id}", "line")
        await client.expire(f"call_context:{call_id}", 60)
    finally:
        await client.aclose()
    return {"contact": contact, "lead": lead}


async def _counts(tenant_id: str, phone: str, call_id: str) -> dict:
    async with tenant_connection(tenant_id) as conn:
        out = {
            "contacts": await conn.fetchval("SELECT count(*) FROM contacts WHERE tenant_id = $1 AND phone_number = $2", tenant_id, phone),
            "interactions": await conn.fetchval("SELECT count(*) FROM interactions WHERE tenant_id = $1 AND call_id = $2", tenant_id, call_id),
            "turns": await conn.fetchval("SELECT count(*) FROM conversation_turns WHERE tenant_id = $1 AND call_id = $2", tenant_id, call_id),
            "tools": await conn.fetchval("SELECT count(*) FROM tool_invocations WHERE tenant_id = $1 AND call_id = $2", tenant_id, call_id),
            "analytics": await conn.fetchval("SELECT count(*) FROM call_analytics WHERE tenant_id = $1 AND call_id = $2", tenant_id, call_id),
        }
    client = redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379"))
    try:
        out["redis"] = await client.exists(f"caller_verify:number:{tenant_id}:{phone}", f"call_context:{call_id}")
    finally:
        await client.aclose()
    return out


@pytest.fixture
def owner(monkeypatch):
    tenants: list[str] = []
    with TestClient(app) as client:
        tenant_id, session, _ = signup_and_login(client, tenants, monkeypatch)
        yield client, tenant_id, bearer(session)
        for tid in tenants:
            client.portal.call(cleanup_tenant, tid)


def test_export_one_subject_only(owner):
    client, tenant_id, headers = owner
    client.portal.call(_seed, tenant_id, SUBJECT, "dsar-call-a")
    client.portal.call(_seed, tenant_id, BYSTANDER, "dsar-call-b")
    response = client.post(f"/admin/tenants/{tenant_id}/privacy/subjects/export", headers=headers, json={"phone_number": SUBJECT})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert [c["phone_number"] for c in data["contacts"]] == [SUBJECT]
    assert {i["call_id"] for i in data["interactions"]} == {"dsar-call-a"}
    assert len(data["conversation_turns"]) == 1 and "embedding" not in data["conversation_turns"][0]
    assert BYSTANDER not in response.text and "dsar-call-b" not in response.text
    by_email = client.post(
        f"/admin/tenants/{tenant_id}/privacy/subjects/export", headers=headers, json={"email": "PAT-dsar-call-a@example.com"}
    )
    assert by_email.status_code == 200 and by_email.json()["data"]["contacts"][0]["phone_number"] == SUBJECT
    assert client.post(
        f"/admin/tenants/{tenant_id}/privacy/subjects/export", headers=headers, json={"phone_number": "+15555550189"}
    ).status_code == 404


def test_erase_subject_everywhere_but_not_bystander(owner):
    client, tenant_id, headers = owner
    client.portal.call(_seed, tenant_id, SUBJECT, "dsar-call-c")
    client.portal.call(_seed, tenant_id, BYSTANDER, "dsar-call-d")
    assert client.post(
        f"/admin/tenants/{tenant_id}/privacy/subjects/delete", headers=headers, json={"phone_number": SUBJECT}
    ).status_code == 400  # confirm required
    response = client.post(
        f"/admin/tenants/{tenant_id}/privacy/subjects/delete", headers=headers,
        json={"phone_number": SUBJECT, "confirm": True},
    )
    assert response.status_code == 200, response.text
    counts = response.json()["deleted_counts"]
    assert counts["contacts"] == 1 and counts["leads"] == 1 and counts["redis_keys"] == 2
    assert client.portal.call(_counts, tenant_id, SUBJECT, "dsar-call-c") == {
        "contacts": 0, "interactions": 0, "turns": 0, "tools": 0, "analytics": 0, "redis": 0,
    }
    assert client.portal.call(_counts, tenant_id, BYSTANDER, "dsar-call-d") == {
        "contacts": 1, "interactions": 1, "turns": 1, "tools": 1, "analytics": 1, "redis": 2,
    }

    async def audit():
        async with tenant_connection(tenant_id) as conn:
            return await conn.fetchrow(
                "SELECT metadata::text AS m FROM audit_log WHERE tenant_id = $1 AND action = 'privacy.subject_erased'",
                tenant_id,
            )

    row = client.portal.call(audit)
    assert row is not None and SUBJECT not in row["m"] and "Pat" not in row["m"]


def test_opted_out_subject_kept_as_suppression_stub(owner):
    client, tenant_id, headers = owner
    client.portal.call(_seed, tenant_id, SUBJECT, "dsar-call-e", True)
    response = client.post(
        f"/admin/tenants/{tenant_id}/privacy/subjects/delete", headers=headers,
        json={"phone_number": SUBJECT, "confirm": True},
    )
    assert response.json()["deleted_counts"]["contacts_kept_as_sms_suppression"] == 1

    async def stub():
        async with tenant_connection(tenant_id) as conn:
            contact = await conn.fetchrow("SELECT id, full_name, email FROM contacts WHERE tenant_id = $1 AND phone_number = $2", tenant_id, SUBJECT)
            consents = await conn.fetch("SELECT purpose, granted FROM consent_records WHERE tenant_id = $1 AND contact_id = $2", tenant_id, contact["id"])
        return contact, [(c["purpose"], c["granted"]) for c in consents]

    contact, consents = client.portal.call(stub)
    assert contact["full_name"] is None and contact["email"] is None
    assert consents == [("marketing", False)]


def test_requires_owner_session_with_recent_reauth(owner):
    client, tenant_id, headers = owner
    client.portal.call(lambda: age_session(tenant_id, reauth_by=timedelta(minutes=11)))
    stale = client.post(
        f"/admin/tenants/{tenant_id}/privacy/subjects/delete", headers=headers,
        json={"phone_number": SUBJECT, "confirm": True},
    )
    assert stale.status_code == 403 and stale.json()["detail"] == "reauth_required"
    assert client.post(
        f"/admin/tenants/{tenant_id}/privacy/subjects/export", headers=headers, json={"phone_number": "5551234"}
    ).status_code in (403, 422)
