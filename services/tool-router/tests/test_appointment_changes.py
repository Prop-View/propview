"""cancel_appointment / reschedule_appointment against real Postgres and
real Redis, with Google Calendar mocked.

These exist because of a specific failure, not a hypothetical one. On
the 2026-12-08 test call the agent told a caller it had "successfully
updated" their appointment (it had booked a second one) and then that it
had "cancelled the viewing" (nothing happened, and three events stayed
on the real calendar). Neither tool existed. The assertions below are
mostly about the database and the calendar *agreeing* afterwards, which
is the thing that was wrong.

Run: DATABASE_URL=postgresql://propview_app:devpassword@localhost:5433/propview_dev \
     ENCRYPTION_KEY=<fernet key> REDIS_URL=redis://localhost:6379 \
     python -m pytest tests/test_appointment_changes.py -v
"""

import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.append(str(Path(__file__).resolve().parent.parent.parent / "admin-api"))
sys.path.append(str(Path(__file__).resolve().parent.parent.parent / "scheduling"))

os.environ.setdefault("DATABASE_URL", "postgresql://propview_app:devpassword@localhost:5433/propview_dev")
os.environ.setdefault("ENCRYPTION_KEY", "FG6ZzLBZnosF1kPSMHKpkDwpdPrinkzVBQ5I9CdMHEE=")  # test-only key
os.environ.setdefault("REDIS_URL", "redis://localhost:6379")
os.environ.setdefault("TWILIO_ACCOUNT_SID", "AC_test")
os.environ.setdefault("TWILIO_AUTH_TOKEN", "token_test")
os.environ.setdefault("TWILIO_SMS_FROM_NUMBER", "+15125550000")
os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "test-internal-token")

import _call_token_helper as call_tokens  # noqa: E402  (installs CALL_TOKEN_PUBLIC_KEY)
import _verification_helper as verification  # noqa: E402

import asyncpg  # noqa: E402
import pytest  # noqa: E402
from crypto import encrypt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from main import app  # noqa: E402

TEST_TENANT = "appt-changes-test"
CALLER = "+15125550411"
CHICAGO = ZoneInfo("America/Chicago")
FAKE_CALENDAR_CREDS = {"refresh_token": "rt", "client_id": "cid", "client_secret": "secret"}


def _future_weekday(days_ahead: int = 7) -> datetime:
    """Far enough out that the 2-hour notice floor is irrelevant, and on
    a weekday because the default schedule may close the weekend."""
    day = datetime.now(CHICAGO).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=days_ahead)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def _naive(day: datetime, hour: int, minute: int = 0) -> str:
    return day.replace(hour=hour, minute=minute, tzinfo=None).isoformat()


async def _seed() -> int:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
    await conn.execute("DELETE FROM appointments WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM leads WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM contacts WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM properties WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM tenant_settings WHERE tenant_id = $1", TEST_TENANT)
    property_id = await conn.fetchval(
        """
        INSERT INTO properties (tenant_id, address, city, state, property_type, beds, baths, sqft, price)
        VALUES ($1, '9 Elm St', 'Austin', 'TX', 'house', 3, 2.0, 1700, 480000)
        RETURNING id
        """,
        TEST_TENANT,
    )
    await conn.execute(
        """
        INSERT INTO tenant_settings (tenant_id, calendar_provider, encrypted_calendar_credentials, time_zone)
        VALUES ($1, 'google_calendar', $2, 'America/Chicago')
        """,
        TEST_TENANT,
        encrypt(json.dumps(FAKE_CALENDAR_CREDS)),
    )
    await conn.close()
    return property_id


async def _cleanup() -> None:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
    for table in ("appointments", "usage_events", "leads", "contacts", "properties", "tenant_settings"):
        await conn.execute(f"DELETE FROM {table} WHERE tenant_id = $1", TEST_TENANT)
    await conn.close()


@pytest.fixture(scope="module")
def client():
    property_id = asyncio.run(_seed())
    with TestClient(app) as c:
        c.headers["Authorization"] = f"Bearer {os.environ['INTERNAL_SERVICE_TOKEN']}"
        c.seeded_property_id = property_id
        yield c
    asyncio.run(_cleanup())


@pytest.fixture
def property_id(client):
    return client.seeded_property_id


@pytest.fixture(autouse=True)
def verified_call(client):
    """PV-CALLER-01: cancel/reschedule now require a caller verified on
    *this* call. Every test gets a fresh call id and goes through the real
    send-code/confirm flow, so these tests keep exercising the appointment
    logic behind the gate, not a bypass of it."""
    client.call_id = f"appt-test-{uuid.uuid4().hex[:8]}"
    verification.verify(client, TEST_TENANT, CALLER, client.call_id)
    yield


@pytest.fixture(autouse=True)
def clear_appointments():
    """Each test starts with no bookings. Resolution is "what does this
    caller have upcoming", so a leftover row changes another test's
    answer from one appointment to needs_disambiguation."""
    yield
    conn_url = os.environ["DATABASE_URL"]

    async def _clear():
        conn = await asyncpg.connect(conn_url)
        await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
        await conn.execute("DELETE FROM appointments WHERE tenant_id = $1", TEST_TENANT)
        await conn.close()

    asyncio.run(_clear())


def _mock_calendar(busy_ranges=()):
    service = MagicMock()
    service.freebusy().query().execute.return_value = {
        "calendars": {"primary": {"busy": [{"start": s, "end": e} for s, e in busy_ranges]}}
    }
    service.events().insert().execute.return_value = {"id": "evt_original"}
    # reschedule_appointment reads the event it is about to move, so it
    # can exclude it from its own availability check. Without a real
    # dict here the mock hands back a MagicMock and the ISO parse blows
    # up somewhere far from the cause.
    service.events().get().execute.return_value = {
        "start": {"dateTime": _naive(_future_weekday(), 11)},
        "end": {"dateTime": _naive(_future_weekday(), 11, 30)},
    }
    return service


def call_tool(client, name, args):
    return client.post(
        "/tools/call",
        json={"name": name, "args": args},
        headers=call_tokens.headers(TEST_TENANT, CALLER, call_id=client.call_id),
    )


def _book(client, property_id, service, day, hour):
    # The sid must be a real string: it is written to usage_events, and a
    # bare MagicMock fails asyncpg's text codec rather than the assertion
    # you are actually making.
    twilio = MagicMock()
    twilio.messages.create.return_value = MagicMock(sid=f"SM_test_{hour}")
    with patch("calendar_client.build", return_value=service), patch(
        "sms_dispatch.Client", return_value=twilio
    ):
        resp = call_tool(
            client,
            "book_site_visit",
            {"property_id": property_id, "slot_start": _naive(day, hour), "slot_end": _naive(day, hour, 30), "confirmed": True},
        )
    assert resp.status_code == 200, resp.text
    return resp.json()["result"]


async def _appointments():
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
    rows = await conn.fetch(
        "SELECT id, scheduled_at, status, calendar_event_id FROM appointments WHERE tenant_id=$1 ORDER BY id",
        TEST_TENANT,
    )
    await conn.close()
    return [dict(r) for r in rows]


def test_booking_now_records_the_calendar_event_id(client, property_id):
    """Without this nothing can find the event later, which is why
    cancelling and moving were impossible before migration 020."""
    day = _future_weekday()
    result = _book(client, property_id, _mock_calendar(), day, 11)

    rows = asyncio.run(_appointments())
    assert rows[0]["calendar_event_id"] == result["calendar_event_id"] == "evt_original"


def test_cancel_marks_the_row_and_deletes_the_event(client, property_id):
    day = _future_weekday()
    service = _mock_calendar()
    _book(client, property_id, service, day, 11)

    with patch("calendar_client.build", return_value=service):
        resp = call_tool(client, "cancel_appointment", {"confirmed": True})

    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert result["cancelled"] is True
    assert result["calendar_entry_cleared"] is True
    service.events().delete.assert_called_with(calendarId="primary", eventId="evt_original")

    rows = asyncio.run(_appointments())
    assert [r["status"] for r in rows] == ["cancelled"]


def test_cancelling_with_nothing_booked_is_an_error_not_a_lie(client):
    """The agent must not be able to report a cancellation that had
    nothing to cancel -- that is exactly the call-1 failure."""
    with patch("calendar_client.build", return_value=_mock_calendar()):
        resp = call_tool(client, "cancel_appointment", {})

    assert resp.status_code == 422
    assert "no upcoming appointment" in resp.text.lower()


def test_reschedule_moves_the_booking_rather_than_adding_one(client, property_id):
    """The defect this tool exists for: asked to move a visit, the agent
    booked a second and called it an update."""
    day = _future_weekday()
    service = _mock_calendar()
    booked = _book(client, property_id, service, day, 11)

    with patch("calendar_client.build", return_value=service):
        resp = call_tool(
            client,
            "reschedule_appointment",
            {"slot_start": _naive(day, 15), "slot_end": _naive(day, 15, 30), "confirmed": True},
        )

    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert result["rescheduled"] is True
    assert result["appointment_id"] == booked["appointment_id"]

    rows = asyncio.run(_appointments())
    assert len(rows) == 1, "a reschedule must never leave two appointments"
    assert rows[0]["scheduled_at"].astimezone(CHICAGO).hour == 15
    assert rows[0]["calendar_event_id"] == "evt_original", "the event id must survive a move"


def test_reschedule_patches_the_existing_event(client, property_id):
    """Patch, not delete-and-recreate: the id is what the row holds."""
    day = _future_weekday()
    service = _mock_calendar()
    _book(client, property_id, service, day, 11)
    service.events().insert.reset_mock()

    with patch("calendar_client.build", return_value=service):
        call_tool(
            client,
            "reschedule_appointment",
            {"slot_start": _naive(day, 15), "slot_end": _naive(day, 15, 30), "confirmed": True},
        )

    service.events().patch.assert_called_once()
    assert service.events().insert.call_count == 0
    assert service.events().delete.call_count == 0


def test_two_bookings_force_a_question_instead_of_a_guess(client, property_id):
    """Cancelling the wrong viewing is only discovered by turning up to
    it, so the tool refuses to choose."""
    day = _future_weekday()
    service = _mock_calendar()
    first = _book(client, property_id, service, day, 11)
    _book(client, property_id, service, day, 15)

    with patch("calendar_client.build", return_value=service):
        resp = call_tool(client, "cancel_appointment", {})

    result = resp.json()["result"]
    assert result["cancelled"] is False
    assert result["needs_disambiguation"] is True
    assert {a["appointment_id"] for a in result["appointments"]} >= {first["appointment_id"]}
    assert all(r["status"] == "scheduled" for r in asyncio.run(_appointments()))


def test_naming_the_appointment_resolves_the_ambiguity(client, property_id):
    day = _future_weekday()
    service = _mock_calendar()
    first = _book(client, property_id, service, day, 11)
    second = _book(client, property_id, service, day, 15)

    with patch("calendar_client.build", return_value=service):
        resp = call_tool(
            client, "cancel_appointment", {"appointment_id": second["appointment_id"], "confirmed": True}
        )

    assert resp.json()["result"]["cancelled"] is True
    rows = {r["id"]: r["status"] for r in asyncio.run(_appointments())}
    assert rows[second["appointment_id"]] == "cancelled"
    assert rows[first["appointment_id"]] == "scheduled", "cancelled the wrong one"


def test_a_caller_cannot_touch_another_leads_appointment(client, property_id):
    """Resolution is lead-scoped. An appointment id from Gemini is not
    an authorisation to change that row."""
    day = _future_weekday()
    service = _mock_calendar()
    mine = _book(client, property_id, service, day, 11)

    # The other caller genuinely owns their own number and verifies it --
    # verification proves who they are, not that the appointment is theirs.
    other_call = f"appt-other-{uuid.uuid4().hex[:8]}"
    verification.verify(client, TEST_TENANT, "+15125550999", other_call)
    with patch("calendar_client.build", return_value=service):
        resp = client.post(
            "/tools/call",
            json={"name": "cancel_appointment", "args": {"appointment_id": mine["appointment_id"], "confirmed": True}},
            headers=call_tokens.headers(TEST_TENANT, "+15125550999", call_id=other_call),  # a different caller
        )

    assert resp.status_code == 422
    assert [r["status"] for r in asyncio.run(_appointments())] == ["scheduled"]


def test_times_come_back_in_the_tenants_own_clock(client, property_id):
    """Postgres returns UTC. An agent that tells someone who booked 11:00
    that it has moved their 17:00 is describing an appointment they do
    not recognise."""
    day = _future_weekday()
    service = _mock_calendar()
    _book(client, property_id, service, day, 11)

    with patch("calendar_client.build", return_value=service):
        resp = call_tool(
            client,
            "reschedule_appointment",
            {"slot_start": _naive(day, 15), "slot_end": _naive(day, 15, 30), "confirmed": True},
        )

    result = resp.json()["result"]
    previous = datetime.fromisoformat(result["previous_scheduled_at"])
    assert (previous.hour, previous.minute) == (11, 0), result["previous_scheduled_at"]


def test_disambiguation_lists_times_in_the_tenants_own_clock(client, property_id):
    day = _future_weekday()
    service = _mock_calendar()
    _book(client, property_id, service, day, 11)
    _book(client, property_id, service, day, 15)

    with patch("calendar_client.build", return_value=service):
        resp = call_tool(client, "cancel_appointment", {})

    hours = sorted(
        datetime.fromisoformat(a["scheduled_at"]).hour
        for a in resp.json()["result"]["appointments"]
    )
    assert hours == [11, 15]


def test_a_failed_reschedule_leaves_the_original_booking_alone(client, property_id):
    """A caller who believes they have moved, and has not, is worse off
    than one told the move failed."""
    day = _future_weekday()
    service = _mock_calendar()
    booked = _book(client, property_id, service, day, 11)

    taken = _mock_calendar(busy_ranges=[(_naive(day, 15), _naive(day, 15, 30))])
    taken.events().insert().execute.return_value = {"id": "evt_original"}
    with patch("calendar_client.build", return_value=taken):
        resp = call_tool(
            client,
            "reschedule_appointment",
            {"slot_start": _naive(day, 15), "slot_end": _naive(day, 15, 30), "confirmed": True},
        )

    assert resp.status_code == 422
    rows = asyncio.run(_appointments())
    assert len(rows) == 1
    assert rows[0]["id"] == booked["appointment_id"]
    assert rows[0]["scheduled_at"].astimezone(CHICAGO).hour == 11, "the original moved anyway"
    assert rows[0]["status"] == "scheduled"
