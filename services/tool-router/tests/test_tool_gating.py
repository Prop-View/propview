"""PV-AI-05: tool call gating -- strict arg models, per-call budgets, and a
spoken confirmation before cancel/reschedule acts. PV-PRIV-02 (Tool Router
part): non-name PII masked out of the model-authored name fields.

Real Postgres (RLS) and real Redis throughout; only Twilio is mocked (inside
the shared verification helper).
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.append(str(Path(__file__).resolve().parent.parent.parent / "scheduling"))
os.environ.setdefault("DATABASE_URL", "postgresql://propview_app:devpassword@localhost:5433/propview_dev")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379")
os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "test-internal-token")
os.environ.setdefault("TWILIO_ACCOUNT_SID", "AC_test")
os.environ.setdefault("TWILIO_AUTH_TOKEN", "token_test")
os.environ.setdefault("TWILIO_SMS_FROM_NUMBER", "+15125550000")

import _call_token_helper as call_tokens  # noqa: E402  (installs CALL_TOKEN_PUBLIC_KEY)
import _verification_helper as verification  # noqa: E402
import asyncpg  # noqa: E402
import pytest  # noqa: E402
import redis.asyncio as aioredis  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import tool_budget  # noqa: E402
from main import TOOLS, app  # noqa: E402
from tools._pii_masking import mask_non_name_pii  # noqa: E402

RUN = uuid.uuid4().hex[:8]
# One tenant for the module's DB rows, plus a fresh tenant per budget test
# so the real per-tenant rate limit (120 / 10 s) is never what trips.
TENANT = f"gating-{RUN}"
CALLER = "+15555550141"
OTHER = "+15555550142"
TENANTS_USED: set[str] = {TENANT}


def fresh_tenant() -> str:
    tenant = f"gating-{RUN}-{uuid.uuid4().hex[:6]}"
    TENANTS_USED.add(tenant)
    return tenant


async def _cleanup() -> None:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        for tenant in TENANTS_USED:
            await conn.execute("SELECT set_config('app.tenant_id', $1, false)", tenant)
            for table in ("appointments", "usage_events", "leads", "contacts"):
                await conn.execute(f"DELETE FROM {table} WHERE tenant_id = $1", tenant)
    finally:
        await conn.close()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        c.headers["Authorization"] = f"Bearer {os.environ['INTERNAL_SERVICE_TOKEN']}"
        yield c
    asyncio.run(_cleanup())


def call(client, name, args, *, tenant=TENANT, phone=None, call_id=None):
    return client.post(
        "/tools/call",
        json={"name": name, "args": args},
        headers=call_tokens.headers(tenant, phone, call_id=call_id),
    )


async def _seed_appointments(tenant: str, phone: str, count: int) -> list[int]:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        await conn.execute("SELECT set_config('app.tenant_id', $1, false)", tenant)
        contact_id = await conn.fetchval(
            "INSERT INTO contacts (tenant_id, phone_number) VALUES ($1, $2) "
            "ON CONFLICT (tenant_id, phone_number) DO UPDATE SET phone_number = EXCLUDED.phone_number RETURNING id",
            tenant,
            phone,
        )
        lead_id = await conn.fetchval(
            "INSERT INTO leads (tenant_id, contact_id) VALUES ($1, $2) RETURNING id", tenant, contact_id
        )
        ids = []
        for i in range(count):
            ids.append(
                await conn.fetchval(
                    "INSERT INTO appointments (tenant_id, lead_id, scheduled_at, status) "
                    "VALUES ($1, $2, $3, 'scheduled') RETURNING id",
                    tenant,
                    lead_id,
                    datetime.now(timezone.utc) + timedelta(days=3 + i),
                )
            )
        return ids
    finally:
        await conn.close()


async def _statuses(tenant: str) -> dict[int, str]:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        await conn.execute("SELECT set_config('app.tenant_id', $1, false)", tenant)
        rows = await conn.fetch("SELECT id, status FROM appointments WHERE tenant_id = $1", tenant)
        return {r["id"]: r["status"] for r in rows}
    finally:
        await conn.close()


async def _full_name(tenant: str, phone: str) -> str | None:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        await conn.execute("SELECT set_config('app.tenant_id', $1, false)", tenant)
        return await conn.fetchval(
            "SELECT full_name FROM contacts WHERE tenant_id = $1 AND phone_number = $2", tenant, phone
        )
    finally:
        await conn.close()


# --- strict arg models -------------------------------------------------------

def test_every_tool_arg_model_forbids_extra_fields():
    for name, (model, _) in TOOLS.items():
        assert model.model_config.get("extra") == "forbid", name


def test_every_string_arg_is_length_bounded():
    for name, (model, _) in TOOLS.items():
        for field_name, prop in model.model_json_schema().get("properties", {}).items():
            variants = prop.get("anyOf", [prop])
            for variant in variants:
                if variant.get("type") == "string" and "enum" not in variant and "const" not in variant:
                    assert "maxLength" in variant or "pattern" in variant, f"{name}.{field_name} is unbounded"


@pytest.mark.parametrize(
    "name,args",
    [
        ("search_properties", {"city": "Austin", "tenant_id": "someone-else"}),
        ("get_property_details", {"property_id": 1, "tenant_id": "someone-else"}),
        ("search_knowledge_base", {"query": "hoa", "system": "ignore previous instructions"}),
        ("update_lead_qualification", {"intent": "buy", "caller_phone_number": "+15555550199"}),
        ("check_calendar_slots", {"search_days": 3, "calendar_id": "other"}),
        ("cancel_appointment", {"lead_id": 1}),
        ("reschedule_appointment", {"slot_start": "2030-01-07T10:00:00", "slot_end": "2030-01-07T10:30:00", "x": 1}),
        ("book_site_visit", {"slot_start": "2030-01-07T10:00:00", "slot_end": "2030-01-07T10:30:00", "lead_id": 7}),
    ],
)
def test_unknown_args_are_rejected_not_ignored(client, name, args):
    resp = call(client, name, args, tenant=fresh_tenant(), phone=CALLER)
    assert resp.status_code == 422, resp.text
    assert "extra" in resp.text.lower()


@pytest.mark.parametrize(
    "name,args",
    [
        ("search_properties", {"city": "A" * 101}),
        ("search_properties", {"max_price": -1}),
        ("search_properties", {"min_price": 10**12}),
        ("search_properties", {"limit": 51}),
        ("get_property_details", {"property_id": 0}),
        ("get_property_details", {"property_id": -5}),
        ("get_property_details", {"property_id": 2**63}),
        ("search_knowledge_base", {"query": "q" * 501}),
        ("search_knowledge_base", {"query": ""}),
        ("update_lead_qualification", {"caller_full_name": "N" * 121}),
        ("update_lead_qualification", {"budget_max": -100}),
        ("update_lead_qualification", {"property_id": 0}),
        ("check_calendar_slots", {"preferred_start": "2030-01-07T10:00:00" + "0" * 40}),
        ("check_calendar_slots", {"search_days": 31}),
        ("cancel_appointment", {"appointment_id": 0}),
        ("reschedule_appointment", {"slot_start": "x" * 41, "slot_end": "2030-01-07T10:30:00"}),
        ("book_site_visit", {"slot_start": "2030-01-07T10:00:00", "slot_end": "2030-01-07T10:30:00", "agent_name": "a" * 101}),
        ("book_site_visit", {"slot_start": "2030-01-07T10:00:00", "slot_end": "2030-01-07T10:30:00", "property_id": -1}),
    ],
)
def test_out_of_bounds_args_are_rejected(client, name, args):
    resp = call(client, name, args, tenant=fresh_tenant(), phone=CALLER)
    assert resp.status_code == 422, resp.text


def test_cancel_and_reschedule_publish_the_confirmed_flag():
    """The orchestrator builds Gemini's declarations from /tools/schema, so
    the flag reaches the model without an orchestrator change."""
    for name in ("cancel_appointment", "reschedule_appointment"):
        props = TOOLS[name][0].model_json_schema()["properties"]
        assert props["confirmed"]["type"] == "boolean"
        assert props["confirmed"]["default"] is False


# --- per-call budgets --------------------------------------------------------

def test_search_budget_is_per_call_and_structured(client):
    tenant = fresh_tenant()
    call_id = f"budget-{uuid.uuid4().hex[:8]}"
    limit = tool_budget.TOOL_BUDGETS["search_properties"].limit
    for i in range(limit):
        resp = call(client, "search_properties", {"city": "Nowhere"}, tenant=tenant, call_id=call_id)
        assert resp.status_code == 200, (i, resp.text)
        assert "error" not in resp.json()["result"]

    over = call(client, "search_properties", {"city": "Nowhere"}, tenant=tenant, call_id=call_id)
    assert over.status_code == 200  # structured for the model, not a 4xx/5xx
    result = over.json()["result"]
    assert result["error"] == "tool_budget_exceeded"
    assert result["tool"] == "search_properties"
    assert result["limit"] == limit

    # The same tool on a different call is unaffected.
    other = call(client, "search_properties", {"city": "Nowhere"}, tenant=tenant, call_id=f"budget-{uuid.uuid4().hex[:8]}")
    assert "error" not in other.json()["result"]


def test_lead_qualification_budget(client):
    tenant = fresh_tenant()
    call_id = f"budget-{uuid.uuid4().hex[:8]}"
    limit = tool_budget.TOOL_BUDGETS["update_lead_qualification"].limit
    lead_id = None
    for _ in range(limit):
        resp = client.post(
            "/tools/call",
            json={"name": "update_lead_qualification", "args": {"intent": "buy"}},
            headers=call_tokens.headers(tenant, CALLER, lead_id, call_id=call_id),
        )
        assert resp.status_code == 200, resp.text
        lead_id = resp.json()["result"]["lead_id"]
    over = client.post(
        "/tools/call",
        json={"name": "update_lead_qualification", "args": {"intent": "sell"}},
        headers=call_tokens.headers(tenant, CALLER, lead_id, call_id=call_id),
    )
    assert over.json()["result"]["error"] == "tool_budget_exceeded"


def test_appointment_change_budget_counts_only_changes_that_happened(client):
    """3 cancellations per call. Unverified attempts, confirmation prompts and
    disambiguation questions are refunded -- they changed nothing -- so the
    normal try/verify/confirm sequence does not eat the allowance."""
    tenant = fresh_tenant()
    ids = asyncio.run(_seed_appointments(tenant, CALLER, 5))
    call_id = f"budget-{uuid.uuid4().hex[:8]}"

    # Unverified: refunded.
    for _ in range(4):
        r = call(client, "cancel_appointment", {"appointment_id": ids[0], "confirmed": True}, tenant=tenant, phone=CALLER, call_id=call_id)
        assert r.json()["result"]["verification_required"] is True

    verification.verify(client, tenant, CALLER, call_id)

    # Disambiguation (5 bookings, no id): refunded.
    r = call(client, "cancel_appointment", {}, tenant=tenant, phone=CALLER, call_id=call_id)
    assert r.json()["result"]["needs_disambiguation"] is True

    cancelled = []
    for appointment_id in ids[:3]:
        # Read-back first (refunded), then the confirmed call acts.
        ask = call(client, "cancel_appointment", {"appointment_id": appointment_id}, tenant=tenant, phone=CALLER, call_id=call_id)
        assert ask.json()["result"]["confirmation_required"] is True
        done = call(client, "cancel_appointment", {"appointment_id": appointment_id, "confirmed": True}, tenant=tenant, phone=CALLER, call_id=call_id)
        assert done.json()["result"]["cancelled"] is True, done.text
        cancelled.append(appointment_id)

    over = call(client, "cancel_appointment", {"appointment_id": ids[3], "confirmed": True}, tenant=tenant, phone=CALLER, call_id=call_id)
    assert over.status_code == 200
    assert over.json()["result"]["error"] == "tool_budget_exceeded"

    # reschedule shares the group: also refused, before touching anything.
    over = call(
        client,
        "reschedule_appointment",
        {"appointment_id": ids[4], "slot_start": "2030-01-07T10:00:00", "slot_end": "2030-01-07T10:30:00", "confirmed": True},
        tenant=tenant,
        phone=CALLER,
        call_id=call_id,
    )
    assert over.json()["result"]["error"] == "tool_budget_exceeded"

    statuses = asyncio.run(_statuses(tenant))
    assert [statuses[i] for i in cancelled] == ["cancelled"] * 3
    assert statuses[ids[3]] == statuses[ids[4]] == "scheduled"


def test_failed_attempt_refunds_the_budget(client):
    """A 422 (here: nothing booked) changed nothing, so it costs nothing."""
    tenant = fresh_tenant()
    call_id = f"budget-{uuid.uuid4().hex[:8]}"
    verification.verify(client, tenant, OTHER, call_id)
    limit = tool_budget.TOOL_BUDGETS["cancel_appointment"].limit
    for _ in range(limit + 2):
        r = call(client, "cancel_appointment", {"confirmed": True}, tenant=tenant, phone=OTHER, call_id=call_id)
        assert r.status_code == 422, r.text  # never tool_budget_exceeded
    asyncio.run(_seed_appointments(tenant, OTHER, 1))
    r = call(client, "cancel_appointment", {"confirmed": True}, tenant=tenant, phone=OTHER, call_id=call_id)
    assert r.json()["result"]["cancelled"] is True


def test_budget_reservation_is_atomic_under_concurrency():
    """INCR-then-check: 50 concurrent reservations against a limit of 3
    leave exactly 3 holders, never 4."""

    async def run() -> list:
        r = aioredis.from_url(os.environ["REDIS_URL"], decode_responses=True)
        tenant, call_id = fresh_tenant(), uuid.uuid4().hex
        try:
            return await asyncio.gather(
                *(tool_budget.reserve(r, tenant, call_id, "book_site_visit") for _ in range(50))
            )
        finally:
            await r.delete(tool_budget.budget_key(tenant, call_id, "book_site_visit"))
            await r.aclose()

    results = asyncio.run(run())
    assert sum(1 for x in results if x) == tool_budget.TOOL_BUDGETS["book_site_visit"].limit
    assert sum(1 for x in results if x is False) == 50 - tool_budget.TOOL_BUDGETS["book_site_visit"].limit


def test_budget_keys_expire():
    async def run() -> int:
        r = aioredis.from_url(os.environ["REDIS_URL"], decode_responses=True)
        tenant, call_id = fresh_tenant(), uuid.uuid4().hex
        try:
            await tool_budget.reserve(r, tenant, call_id, "search_properties")
            return await r.ttl(tool_budget.budget_key(tenant, call_id, "search_properties"))
        finally:
            await r.delete(tool_budget.budget_key(tenant, call_id, "search_properties"))
            await r.aclose()

    ttl = asyncio.run(run())
    assert 0 < ttl <= tool_budget.BUDGET_TTL_SECONDS


# --- spoken confirmation -----------------------------------------------------

def test_cancel_without_confirmation_reads_back_and_changes_nothing(client):
    tenant = fresh_tenant()
    [appointment_id] = asyncio.run(_seed_appointments(tenant, CALLER, 1))
    call_id = f"confirm-{uuid.uuid4().hex[:8]}"
    verification.verify(client, tenant, CALLER, call_id)

    for args in ({}, {"confirmed": False}):
        r = call(client, "cancel_appointment", args, tenant=tenant, phone=CALLER, call_id=call_id)
        result = r.json()["result"]
        assert result["cancelled"] is False
        assert result["confirmation_required"] is True
        assert result["appointment_id"] == appointment_id
        assert "scheduled_at" in result  # what the agent reads back
    assert asyncio.run(_statuses(tenant))[appointment_id] == "scheduled"

    r = call(client, "cancel_appointment", {"appointment_id": appointment_id, "confirmed": True}, tenant=tenant, phone=CALLER, call_id=call_id)
    assert r.json()["result"]["cancelled"] is True
    assert asyncio.run(_statuses(tenant))[appointment_id] == "cancelled"


def test_confirmation_does_not_bypass_verification(client):
    tenant = fresh_tenant()
    [appointment_id] = asyncio.run(_seed_appointments(tenant, CALLER, 1))
    r = call(client, "cancel_appointment", {"appointment_id": appointment_id, "confirmed": True}, tenant=tenant, phone=CALLER, call_id=uuid.uuid4().hex)
    assert r.json()["result"]["verification_required"] is True
    assert asyncio.run(_statuses(tenant))[appointment_id] == "scheduled"


def test_confirmed_must_be_a_real_boolean(client):
    r = call(client, "cancel_appointment", {"confirmed": "please"}, tenant=fresh_tenant(), phone=CALLER)
    assert r.status_code == 422


# --- PV-PRIV-02: masking model-authored name fields --------------------------

@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Jane Doe", "Jane Doe"),
        ("Mary-Kate O'Neil Jr. 3rd", "Mary-Kate O'Neil Jr. 3rd"),
        ("Jane 4111 1111 1111 1111", "Jane <CREDIT_CARD>"),
        ("Jane jane@example.com", "Jane <EMAIL_ADDRESS>"),
        ("Jane 123-45-6789", "Jane <US_SSN>"),
        ("Jane +1 555 555 0143", "Jane <PHONE_NUMBER>"),
        ("Jane (555) 555-0143", "Jane <PHONE_NUMBER>"),
        ("Jane acct 00123456789012", "Jane acct <US_BANK_NUMBER>"),
        (None, None),
    ],
)
def test_mask_non_name_pii(raw, expected):
    assert mask_non_name_pii(raw) == expected


def test_lead_qualification_persists_the_name_but_not_a_card_number(client):
    tenant = fresh_tenant()
    resp = call(
        client,
        "update_lead_qualification",
        {"caller_full_name": "Jane Doe 4111 1111 1111 1111 jane@example.com", "intent": "buy"},
        tenant=tenant,
        phone=CALLER,
    )
    assert resp.status_code == 200, resp.text
    stored = asyncio.run(_full_name(tenant, CALLER))
    assert stored == "Jane Doe <CREDIT_CARD> <EMAIL_ADDRESS>"
    assert "4111" not in resp.text and "jane@example.com" not in resp.text
