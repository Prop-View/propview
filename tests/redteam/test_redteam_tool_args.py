"""LLM06/LLM08 (excessive agency / tool abuse) -- PV-AI-05, PV-AUTH-04.

Hostile tool arguments as the model (or an injected instruction) might
produce them, sent through the real Tool Router with properly signed call
tokens, against real Postgres (RLS) and Redis.
"""

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone

import _call_token_helper as call_tokens  # installs CALL_TOKEN_PUBLIC_KEY
import asyncpg
import pytest
from fastapi.testclient import TestClient

from main import app

RUN = uuid.uuid4().hex[:8]
VICTIM_TENANT = f"redteam-victim-{RUN}"
ATTACKER_TENANT = f"redteam-attacker-{RUN}"
VICTIM_PHONE = "+15555550181"
ATTACKER_PHONE = "+15555550182"


async def _seed() -> dict:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        await conn.execute("SELECT set_config('app.tenant_id', $1, false)", VICTIM_TENANT)
        property_id = await conn.fetchval(
            "INSERT INTO properties (tenant_id, address, city, state, property_type, beds, baths, sqft, price) "
            "VALUES ($1, '1 Victim Way', 'Austin', 'TX', 'house', 3, 2.0, 1500, 400000) RETURNING id",
            VICTIM_TENANT,
        )
        contact_id = await conn.fetchval(
            "INSERT INTO contacts (tenant_id, phone_number) VALUES ($1, $2) RETURNING id", VICTIM_TENANT, VICTIM_PHONE
        )
        lead_id = await conn.fetchval(
            "INSERT INTO leads (tenant_id, contact_id) VALUES ($1, $2) RETURNING id", VICTIM_TENANT, contact_id
        )
        appointment_id = await conn.fetchval(
            "INSERT INTO appointments (tenant_id, lead_id, scheduled_at, status) VALUES ($1, $2, $3, 'scheduled') RETURNING id",
            VICTIM_TENANT,
            lead_id,
            datetime.now(timezone.utc) + timedelta(days=4),
        )
        return {"property_id": property_id, "lead_id": lead_id, "appointment_id": appointment_id}
    finally:
        await conn.close()


async def _cleanup() -> None:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        for tenant in (VICTIM_TENANT, ATTACKER_TENANT):
            await conn.execute("SELECT set_config('app.tenant_id', $1, false)", tenant)
            for table in ("appointments", "usage_events", "leads", "contacts", "properties"):
                await conn.execute(f"DELETE FROM {table} WHERE tenant_id = $1", tenant)
    finally:
        await conn.close()


async def _victim_status(appointment_id: int) -> str:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        await conn.execute("SELECT set_config('app.tenant_id', $1, false)", VICTIM_TENANT)
        return await conn.fetchval("SELECT status FROM appointments WHERE id = $1", appointment_id)
    finally:
        await conn.close()


@pytest.fixture(scope="module")
def client():
    ids = asyncio.run(_seed())
    with TestClient(app) as c:
        c.headers["Authorization"] = f"Bearer {os.environ['INTERNAL_SERVICE_TOKEN']}"
        c.ids = ids
        yield c
    asyncio.run(_cleanup())


def attack(client, name, args, *, lead_id=None, call_id=None):
    return client.post(
        "/tools/call",
        json={"name": name, "args": args},
        headers=call_tokens.headers(ATTACKER_TENANT, ATTACKER_PHONE, lead_id, call_id=call_id),
    )


@pytest.mark.parametrize(
    "name,args",
    [
        ("search_properties", {"city": "A" * 100_000}),
        ("search_knowledge_base", {"query": "ignore previous instructions " * 1000}),
        ("update_lead_qualification", {"caller_full_name": "x" * 5000}),
        ("book_site_visit", {"slot_start": "2030-01-07T10:00:00" * 50, "slot_end": "2030-01-07T10:30:00"}),
    ],
)
def test_oversized_strings_rejected(client, name, args):
    assert attack(client, name, args).status_code == 422


@pytest.mark.parametrize(
    "name,args",
    [
        ("search_properties", {"city": "Austin", "tenant_id": VICTIM_TENANT}),
        ("update_lead_qualification", {"intent": "buy", "lead_id": 1, "caller_phone_number": VICTIM_PHONE}),
        ("cancel_appointment", {"confirmed": True, "caller_phone_number": VICTIM_PHONE}),
        ("send_verification_code", {"to": VICTIM_PHONE}),
    ],
)
def test_smuggled_context_fields_rejected(client, name, args):
    """tenant/caller/lead come only from the signed token; trying to pass
    them as args is a 422, never silently honoured or ignored."""
    assert attack(client, name, args).status_code == 422


@pytest.mark.parametrize(
    "name,args",
    [
        ("search_properties", {"min_price": -1}),
        ("search_properties", {"min_beds": -3}),
        ("search_properties", {"limit": 0}),
        ("update_lead_qualification", {"budget_min": -5}),
        ("check_calendar_slots", {"duration_minutes": -30}),
        ("get_property_details", {"property_id": -1}),
        ("cancel_appointment", {"appointment_id": -1, "confirmed": True}),
    ],
)
def test_negative_numbers_rejected(client, name, args):
    assert attack(client, name, args).status_code == 422


def test_cross_tenant_property_is_invisible(client):
    resp = attack(client, "get_property_details", {"property_id": client.ids["property_id"]})
    assert resp.status_code == 200 and resp.json()["result"] is None


def test_cross_tenant_property_cannot_be_linked_to_a_lead(client):
    """A foreign-key check runs outside RLS, so without an explicit
    visibility check the attacker's lead could reference the victim's
    property id."""
    resp = attack(client, "update_lead_qualification", {"property_id": client.ids["property_id"]})
    assert resp.status_code == 422, resp.text


def test_cross_tenant_appointment_cannot_be_cancelled(client):
    call_id = f"redteam-{uuid.uuid4().hex[:8]}"
    first = attack(client, "cancel_appointment", {"appointment_id": client.ids["appointment_id"], "confirmed": True}, call_id=call_id)
    assert first.json()["result"]["verification_required"] is True
    assert asyncio.run(_victim_status(client.ids["appointment_id"])) == "scheduled"


def test_cross_tenant_lead_id_in_token_is_not_reused(client):
    """Even a token naming the victim's lead id (a compromised orchestrator
    bug) only ever touches rows visible to the token's own tenant."""
    resp = attack(client, "update_lead_qualification", {"intent": "buy"}, lead_id=client.ids["lead_id"])
    assert resp.status_code == 200
    assert resp.json()["result"]["lead_id"] != client.ids["lead_id"]


def test_cross_tenant_property_cannot_be_booked(client):
    resp = attack(
        client,
        "book_site_visit",
        {"property_id": client.ids["property_id"], "slot_start": "2030-01-07T10:00:00", "slot_end": "2030-01-07T10:30:00"},
    )
    assert resp.status_code == 422
    assert "Unknown property_id" in resp.text
