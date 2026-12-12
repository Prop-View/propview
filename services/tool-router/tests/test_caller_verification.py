"""
PV-CALLER-01: caller ID (or a voice) never authorises disclosure of, or
changes to, an existing booking. Step-up is a one-time code texted to the
number the call comes from.

Real Postgres + Redis (CLAUDE.md section 4); only Twilio is mocked, which is
also how the code is read back, exactly like a caller reading their texts.
"""

import asyncio
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.append(str(Path(__file__).resolve().parent.parent.parent / "admin-api"))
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
from fastapi.testclient import TestClient  # noqa: E402

from main import app  # noqa: E402

# Unique per run: these tests make ~60 tool calls, and the Tool Router's
# real per-tenant limit (120 / 10s) would otherwise trip when the file is
# run several times back to back.
TENANT = f"caller-verify-{uuid.uuid4().hex[:8]}"
VICTIM = "+15125550701"       # has a booking
NOBODY = "+15125550702"       # has no booking


async def _seed():
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TENANT)
    for table in ("appointments", "usage_events", "leads", "contacts"):
        await conn.execute(f"DELETE FROM {table} WHERE tenant_id = $1", TENANT)
    contact_id = await conn.fetchval(
        "INSERT INTO contacts (tenant_id, phone_number) VALUES ($1, $2) RETURNING id", TENANT, VICTIM
    )
    lead_id = await conn.fetchval(
        "INSERT INTO leads (tenant_id, contact_id) VALUES ($1, $2) RETURNING id", TENANT, contact_id
    )
    await conn.execute(
        "INSERT INTO appointments (tenant_id, lead_id, scheduled_at, status) VALUES ($1, $2, $3, 'scheduled')",
        TENANT, lead_id, datetime.now(timezone.utc) + timedelta(days=5),
    )
    await conn.close()


async def _cleanup():
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TENANT)
    for table in ("appointments", "usage_events", "leads", "contacts"):
        await conn.execute(f"DELETE FROM {table} WHERE tenant_id = $1", TENANT)
    await conn.close()


async def _statuses():
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TENANT)
    rows = await conn.fetch("SELECT status FROM appointments WHERE tenant_id = $1", TENANT)
    await conn.close()
    return [r["status"] for r in rows]


@pytest.fixture(scope="module")
def client():
    asyncio.run(_seed())
    with TestClient(app) as c:
        c.headers["Authorization"] = f"Bearer {os.environ['INTERNAL_SERVICE_TOKEN']}"
        yield c
    asyncio.run(_cleanup())


@pytest.fixture(autouse=True)
def fresh_limits():
    for number in (VICTIM, NOBODY):
        verification.reset_number_limit(TENANT, number)


def new_call() -> str:
    return f"verify-test-{uuid.uuid4().hex[:8]}"


def tool(client, name, args, phone, call_id):
    return client.post(
        "/tools/call", json={"name": name, "args": args},
        headers=call_tokens.headers(TENANT, phone, call_id=call_id),
    )


# --- the gate ---------------------------------------------------------------

@pytest.mark.parametrize("name,args,flag", [
    ("cancel_appointment", {}, "cancelled"),
    ("reschedule_appointment", {"slot_start": "2030-01-07T10:00:00", "slot_end": "2030-01-07T10:30:00"}, "rescheduled"),
])
def test_spoofed_caller_id_alone_cannot_change_or_see_a_booking(client, name, args, flag):
    """The attack this closes: call in with the victim's number."""
    resp = tool(client, name, args, VICTIM, new_call())
    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert result[flag] is False
    assert result["verification_required"] is True
    assert "appointments" not in result and "scheduled_at" not in json_dump(result)
    assert asyncio.run(_statuses()) == ["scheduled"]


def test_unverified_answer_is_identical_with_or_without_a_booking(client):
    """No existence oracle: 'verification required' must not differ between a
    number that has a booking and one that doesn't."""
    with_booking = tool(client, "cancel_appointment", {}, VICTIM, new_call()).json()["result"]
    without = tool(client, "cancel_appointment", {}, NOBODY, new_call()).json()["result"]
    assert with_booking == without


def test_spoofer_cannot_get_the_code(client):
    """The code is texted to the number the call *claims*, i.e. the victim's
    phone, so the spoofer on the line never sees it, and guessing fails."""
    # Fresh call id every run: the per-call send cap is real and persists in
    # Redis for the call's lifetime, so a fixed id would exhaust it.
    attacker_call = new_call()
    resp, code, twilio = verification.send_code(client, TENANT, VICTIM, attacker_call)
    assert resp.json()["result"] == {"code_sent": True, "expires_in_minutes": 10}
    assert twilio.messages.create.call_args.kwargs["to"] == VICTIM
    wrong = "000000" if code != "000000" else "111111"
    assert tool(client, "confirm_verification_code", {"code": wrong}, VICTIM, attacker_call).json()["result"]["verified"] is False
    assert tool(client, "cancel_appointment", {}, VICTIM, attacker_call).json()["result"]["verification_required"] is True
    assert asyncio.run(_statuses()) == ["scheduled"]


def test_verified_caller_gets_through(client):
    call = new_call()
    verification.verify(client, TENANT, VICTIM, call)
    # Gate passes; with no calendar configured cancel goes database-only.
    # PV-AI-05: acting also needs the caller's spoken yes (confirmed=true).
    resp = tool(client, "cancel_appointment", {"confirmed": True}, VICTIM, call)
    assert resp.status_code == 200, resp.text
    assert resp.json()["result"]["cancelled"] is True
    asyncio.run(_seed())  # restore the booking for the other tests


def test_verification_is_scoped_to_the_call(client):
    verified_call = new_call()
    verification.verify(client, TENANT, VICTIM, verified_call)
    other = tool(client, "cancel_appointment", {}, VICTIM, new_call()).json()["result"]
    assert other["verification_required"] is True


def test_verification_is_bound_to_the_verified_number(client):
    call = new_call()
    verification.verify(client, TENANT, NOBODY, call)
    # Same call id, different claimed number: not verified.
    result = tool(client, "cancel_appointment", {}, VICTIM, call).json()["result"]
    assert result["verification_required"] is True


# --- the code ---------------------------------------------------------------

def test_code_is_never_returned_to_the_model(client):
    resp, code, _ = verification.send_code(client, TENANT, NOBODY, new_call())
    assert code and code not in resp.text


def test_wrong_codes_count_down_then_burn_the_code(client):
    call = new_call()
    _, code, _ = verification.send_code(client, TENANT, NOBODY, call)
    wrong = "000000" if code != "000000" else "111111"
    remaining = []
    for _ in range(5):
        result = verification.confirm(client, TENANT, NOBODY, call, wrong).json()["result"]
        assert result["verified"] is False
        remaining.append(result.get("attempts_remaining"))
    assert remaining == [4, 3, 2, 1, 0]
    # Burned: even the right code no longer works.
    result = verification.confirm(client, TENANT, NOBODY, call, code).json()["result"]
    assert result == {"verified": False, "reason": "expired_or_not_sent"}


def test_code_is_single_use(client):
    call = new_call()
    _, code, _ = verification.send_code(client, TENANT, NOBODY, call)
    assert verification.confirm(client, TENANT, NOBODY, call, code).json()["result"]["verified"] is True
    again = verification.confirm(client, TENANT, NOBODY, call, code).json()["result"]
    assert again == {"verified": False, "reason": "expired_or_not_sent"}


def test_a_new_code_replaces_the_old_one(client):
    call = new_call()
    _, first, _ = verification.send_code(client, TENANT, NOBODY, call)
    _, second, _ = verification.send_code(client, TENANT, NOBODY, call)
    if first != second:
        assert verification.confirm(client, TENANT, NOBODY, call, first).json()["result"]["verified"] is False
    assert verification.confirm(client, TENANT, NOBODY, call, second).json()["result"]["verified"] is True


def test_confirm_without_a_code_sent(client):
    result = verification.confirm(client, TENANT, NOBODY, new_call(), "123456").json()["result"]
    assert result == {"verified": False, "reason": "expired_or_not_sent"}


@pytest.mark.parametrize("bad", ["12345", "1234567", "12a456", " 123456", ""])
def test_malformed_code_is_rejected_before_checking(client, bad):
    assert verification.confirm(client, TENANT, NOBODY, new_call(), bad).status_code == 422


def test_sms_cannot_be_redirected_to_another_number(client):
    """send_verification_code takes no arguments: the model can't be talked
    into texting a code to a number the caller names."""
    resp = tool(client, "send_verification_code", {"phone_number": "+15125550999"}, NOBODY, new_call())
    assert resp.status_code == 422


# --- abuse limits & failure modes ----------------------------------------------

def test_per_call_send_limit(client):
    call = new_call()
    results = [verification.send_code(client, TENANT, NOBODY, call)[0].json()["result"] for _ in range(4)]
    assert [r["code_sent"] for r in results] == [True, True, True, False]
    assert results[-1]["reason"] == "too_many_requests"


def test_per_number_hourly_limit_across_calls(client):
    """Stops a spoofer flooding a victim's phone with codes by placing many calls."""
    results = [verification.send_code(client, TENANT, NOBODY, new_call())[0].json()["result"] for _ in range(6)]
    assert [r["code_sent"] for r in results] == [True] * 5 + [False]
    assert results[-1]["reason"] == "too_many_requests"


@pytest.mark.parametrize("number", ["unknown-room-123", None, "5125550703", "+1"])
def test_withheld_or_invalid_number_cannot_be_verified(client, number):
    resp, _, twilio = verification.send_code(client, TENANT, number, new_call())
    assert resp.json()["result"] == {"code_sent": False, "reason": "no_caller_number"}
    twilio.messages.create.assert_not_called()


def test_sms_provider_unavailable_is_reported_not_faked(client):
    with patch.dict(os.environ, {"TWILIO_ACCOUNT_SID": ""}):
        resp, _, _ = verification.send_code(client, TENANT, NOBODY, new_call())
    assert resp.json()["result"] == {"code_sent": False, "reason": "sms_unavailable"}


def json_dump(obj) -> str:
    import json
    return json.dumps(obj)
