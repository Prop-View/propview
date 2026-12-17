"""
PROP-403/404: Tests for check_calendar_slots/book_site_visit against real
Postgres and real Redis (slot locking) -- but mocking Google Calendar and
Twilio, since no real credentials for either are available in this
environment (see calendar_client.py / sms_dispatch.py docstrings). Seeds
a tenant_settings row with real Fernet-encrypted (fake) credentials, the
same round trip ../admin-api/main.py's PUT endpoint produces.

Run: DATABASE_URL=postgresql://propview_app:devpassword@localhost:5433/propview_dev \
     ENCRYPTION_KEY=<fernet key> REDIS_URL=redis://localhost:6379 \
     python -m pytest tests/test_booking.py -v
"""

import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# append, not insert(0, ...): admin-api has its own main.py/db.py, and
# inserting its directory ahead of tool-router's own would make `from
# main import app` below resolve to the WRONG service's main.py (this
# broke every test here the first time -- root-caused via `main.TOOLS`
# raising ImportError against admin-api's main.py instead of this one's).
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

import asyncio

import asyncpg
import pytest
from crypto import encrypt
from fastapi.testclient import TestClient

from main import app

TEST_TENANT = "test-booking"
FAKE_CALENDAR_CREDS = {"refresh_token": "rt", "client_id": "cid", "client_secret": "secret"}


async def _seed() -> None:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
    await conn.execute("DELETE FROM appointments WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM usage_events WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM leads WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM contacts WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM properties WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM tenant_settings WHERE tenant_id = $1", TEST_TENANT)
    property_id = await conn.fetchval(
        """
        INSERT INTO properties (tenant_id, address, city, state, property_type, beds, baths, sqft, price)
        VALUES ($1, '123 Oak St', 'Austin', 'TX', 'house', 3, 2.0, 1800, 520000)
        RETURNING id
        """,
        TEST_TENANT,
    )
    await conn.execute(
        """
        INSERT INTO tenant_settings (tenant_id, calendar_provider, encrypted_calendar_credentials)
        VALUES ($1, 'google_calendar', $2)
        """,
        TEST_TENANT,
        encrypt(json.dumps(FAKE_CALENDAR_CREDS)),
    )
    await conn.close()
    return property_id


async def _cleanup() -> None:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
    await conn.execute("DELETE FROM appointments WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM usage_events WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM leads WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM contacts WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM properties WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM tenant_settings WHERE tenant_id = $1", TEST_TENANT)
    await conn.close()


@pytest.fixture(scope="module")
def client():
    # Seeding (incl. the tenant_settings row check_calendar_slots needs)
    # happens here, not in a separate property_id-only fixture -- a test
    # that only requests `client` still needs the tenant configured, and
    # fixtures that aren't in a test's own parameter list never run.
    seeded_property_id = asyncio.run(_seed())
    with TestClient(app) as c:
        c.headers["Authorization"] = f"Bearer {os.environ['INTERNAL_SERVICE_TOKEN']}"
        c.seeded_property_id = seeded_property_id  # stash for the property_id fixture below
        yield c
    asyncio.run(_cleanup())


@pytest.fixture(scope="module")
def property_id(client):
    return client.seeded_property_id


def call_tool(client, name, args, caller_phone_number=None, lead_id=None):
    return client.post(
        "/tools/call",
        json={"name": name, "args": args},
        headers=call_tokens.headers(TEST_TENANT, caller_phone_number, lead_id),
    )


CHICAGO = ZoneInfo("America/Chicago")


def _availability_day() -> datetime:
    """A weekday comfortably in the future, in the tenant's own zone.

    check_calendar_slots applies the configured minimum-notice floor
    (migration 019, 2h by default), so a hard-coded date empties the
    search range the moment it falls into the past. The booking tests
    below keep fixed dates on purpose: book_site_visit's re-check passes
    min_notice_minutes=0, and their continuing to pass is the evidence
    that override works.
    """
    day = datetime.now(CHICAGO).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=7)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def _naive(day: datetime, hour: int, minute: int = 0) -> str:
    """An input as a caller's words reach the tool: a wall-clock time with
    no offset, which the tool interprets in the tenant's own zone. Most
    of this module's tenant has no time_zone set and so runs in UTC --
    an offset-qualified 14:00-06:00 would land at 20:00 for it, outside
    any sane bookable window."""
    return day.replace(hour=hour, minute=minute, tzinfo=None).isoformat()


def _iso(day: datetime, hour: int, minute: int = 0) -> str:
    """The same instant as the tenant's own zone renders it -- for
    expectations, not inputs."""
    return day.replace(hour=hour, minute=minute).isoformat()


def _mock_calendar_build(busy_ranges=()):
    """Patches calendar_client.build so check_calendar_slots/book_site_visit
    exercise real slot-computation/locking/DB logic without a real Google
    account. Returns the mock service so a test can assert on calls made
    to it (e.g. events().insert())."""
    mock_service = MagicMock()
    mock_service.freebusy().query().execute.return_value = {
        "calendars": {"primary": {"busy": [{"start": s, "end": e} for s, e in busy_ranges]}}
    }
    mock_service.events().insert().execute.return_value = {"id": "evt_test_1"}
    return mock_service


def test_check_calendar_slots_returns_open_slots(client):
    mock_service = _mock_calendar_build()
    with patch("calendar_client.build", return_value=mock_service):
        day = _availability_day()
        resp = call_tool(
            client, "check_calendar_slots", {"earliest": _naive(day, 9), "search_days": 1}
        )

    assert resp.status_code == 200
    slots = resp.json()["result"]["available_slots"]
    assert len(slots) == 3
    assert all("start" in s and "end" in s for s in slots)


def test_preferred_start_that_is_free_comes_back_available(client):
    day = _availability_day()
    mock_service = _mock_calendar_build()
    with patch("calendar_client.build", return_value=mock_service):
        resp = call_tool(
            client, "check_calendar_slots", {"preferred_start": _naive(day, 14)}
        )

    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["requested"]["available"] is True
    assert result["requested"]["reason"] is None
    # Populated either way, so a caller ignoring `requested` still has
    # something to offer out loud.
    offered = datetime.fromisoformat(result["available_slots"][0]["start"])
    assert (offered.hour, offered.minute) == (14, 0)


def test_preferred_start_that_is_taken_comes_back_with_alternatives(client):
    """The shape the agent needs: a reason it can say out loud, and
    offers that are not the time it just declined."""
    day = _availability_day()
    mock_service = _mock_calendar_build(busy_ranges=[(_naive(day, 14), _naive(day, 15))])
    with patch("calendar_client.build", return_value=mock_service):
        resp = call_tool(
            client, "check_calendar_slots", {"preferred_start": _naive(day, 14)}
        )

    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["requested"]["available"] is False
    assert result["requested"]["reason"] == "already_booked"
    offered = [datetime.fromisoformat(s["start"]) for s in result["available_slots"]]
    assert offered, "a busy slot must still produce something to offer"
    assert all(o != day.replace(hour=14, tzinfo=o.tzinfo) for o in offered)


def test_preferred_start_outside_bookable_hours_is_not_reported_as_booked(client):
    """'We close at five' and 'someone has it' are different sentences."""
    day = _availability_day()
    mock_service = _mock_calendar_build()
    with patch("calendar_client.build", return_value=mock_service):
        resp = call_tool(
            client, "check_calendar_slots", {"preferred_start": _naive(day, 20)}
        )

    assert resp.status_code == 200
    assert resp.json()["result"]["requested"]["reason"] == "outside_hours"


def test_check_calendar_slots_requires_calendar_configured(client):
    # A tenant with no tenant_settings row at all.
    resp = client.post(
        "/tools/call",
        json={"name": "check_calendar_slots", "args": {}},
        headers=call_tokens.headers("tenant-with-no-calendar"),
    )
    assert resp.status_code == 422


def test_book_site_visit_creates_appointment_and_sends_sms(client, property_id):
    mock_service = _mock_calendar_build()
    slot_start = "2026-09-08T10:00:00"
    slot_end = "2026-09-08T10:30:00"

    with patch("calendar_client.build", return_value=mock_service), patch("sms_dispatch.Client") as mock_twilio_cls:
        mock_twilio_client = MagicMock()
        mock_twilio_client.messages.create.return_value = MagicMock(sid="SM_test")
        mock_twilio_cls.return_value = mock_twilio_client

        resp = call_tool(
            client,
            "book_site_visit",
            {"property_id": property_id, "slot_start": slot_start, "slot_end": slot_end, "confirmed": True},
            caller_phone_number="+15125550200",
        )

    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["calendar_event_id"] == "evt_test_1"
    assert result["confirmation_sms_sent"] is True
    mock_twilio_client.messages.create.assert_called_once()

    # events().insert() was actually called with our slot's times.
    # book_site_visit normalizes both ends through client.normalize_datetime(),
    # so Google receives the same wall-clock time with an explicit UTC offset
    # (RFC3339, which is what the API expects) rather than the bare naive
    # string that went in -- hence startswith rather than equality.
    _, kwargs = mock_service.events().insert.call_args
    assert kwargs["body"]["start"]["dateTime"].startswith(slot_start)


def _rows_for(phone: str) -> tuple[int, int]:
    """(appointments, contacts) for one caller. An unconfirmed booking must
    add neither -- not the appointment, and not the contact/lead that
    ensure_contact_and_lead would otherwise mint on the way past."""

    async def run():
        conn = await asyncpg.connect(os.environ["DATABASE_URL"])
        try:
            await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
            appointments = await conn.fetchval(
                """
                SELECT count(*) FROM appointments a
                JOIN leads l ON l.id = a.lead_id
                JOIN contacts c ON c.id = l.contact_id
                WHERE a.tenant_id = $1 AND c.phone_number = $2
                """,
                TEST_TENANT,
                phone,
            )
            contacts = await conn.fetchval(
                "SELECT count(*) FROM contacts WHERE tenant_id = $1 AND phone_number = $2",
                TEST_TENANT,
                phone,
            )
            return appointments, contacts
        finally:
            await conn.close()

    return asyncio.run(run())


def test_book_site_visit_without_confirmed_books_nothing(client, property_id):
    """PV-AI-05 two-step. Regression test for call 008d (2026-12-17): the
    model answered "is Thursday at 2 free?" and booked it in the same turn,
    with no caller input in between. The prompt had forbidden that since
    2026-12-08 and it happened anyway, so the guard is now in the tool."""
    phone = "+15555550160"
    mock_service = _mock_calendar_build()
    # _mock_calendar_build itself calls events().insert() once to wire up
    # the return value, so assert_not_called() can never hold here -- the
    # question is whether *this* call adds another one.
    inserts_before = mock_service.events().insert.call_count
    before = _rows_for(phone)

    with patch("calendar_client.build", return_value=mock_service), patch("sms_dispatch.Client") as twilio:
        resp = call_tool(
            client,
            "book_site_visit",
            {"property_id": property_id, "slot_start": "2026-09-12T10:00:00", "slot_end": "2026-09-12T10:30:00"},
            caller_phone_number=phone,
        )

    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert result["booked"] is False
    assert result["confirmation_required"] is True
    # The slot comes back for the agent to read out, normalized to the
    # tenant's zone -- so what is confirmed is what will be booked.
    assert result["slot_start"].startswith("2026-09-12T10:00:00")
    assert result["slot_end"].startswith("2026-09-12T10:30:00")

    # Nothing happened anywhere, not just in the response.
    assert mock_service.events().insert.call_count == inserts_before
    twilio.return_value.messages.create.assert_not_called()
    assert _rows_for(phone) == before


def test_book_site_visit_two_step_books_exactly_once(client, property_id):
    """The confirmed call after an unconfirmed one books, and books one --
    the first call must not leave a half-made booking for it to duplicate."""
    phone = "+15555550161"
    slot_start, slot_end = "2026-09-12T14:00:00", "2026-09-12T14:30:00"
    appointments_before, _ = _rows_for(phone)

    with patch("calendar_client.build", return_value=_mock_calendar_build()), patch("sms_dispatch.Client") as twilio:
        twilio.return_value.messages.create.return_value = MagicMock(sid="SM_two_step")
        first = call_tool(
            client,
            "book_site_visit",
            {"property_id": property_id, "slot_start": slot_start, "slot_end": slot_end},
            caller_phone_number=phone,
        )
        second = call_tool(
            client,
            "book_site_visit",
            {"property_id": property_id, "slot_start": slot_start, "slot_end": slot_end, "confirmed": True},
            caller_phone_number=phone,
        )

    assert first.json()["result"]["confirmation_required"] is True
    assert second.status_code == 200, second.text
    assert second.json()["result"]["booked"] is True
    assert second.json()["result"]["appointment_id"]

    appointments_after, _ = _rows_for(phone)
    assert appointments_after == appointments_before + 1


def test_booking_uses_tenant_calendar_and_sms_settings(client, property_id):
    async def set_tenant_settings(time_zone, start_hour, end_hour, sender):
        conn = await asyncpg.connect(os.environ["DATABASE_URL"])
        try:
            await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
            await conn.execute(
                """
                UPDATE tenant_settings
                SET time_zone = $2,
                    business_hours_start_hour = $3,
                    business_hours_end_hour = $4,
                    sms_sender_number = $5
                WHERE tenant_id = $1
                """,
                TEST_TENANT,
                time_zone,
                start_hour,
                end_hour,
                sender,
            )
        finally:
            await conn.close()

    asyncio.run(set_tenant_settings("America/Chicago", 9, 17, "+15125550999"))
    try:
        availability_service = _mock_calendar_build()
        with patch("calendar_client.build", return_value=availability_service):
            day = _availability_day()
            availability = call_tool(
                client,
                "check_calendar_slots",
                {"earliest": _naive(day, 8, 30), "search_days": 1},
            )
        assert availability.status_code == 200
        available_slot = availability.json()["result"]["available_slots"][0]["start"]
        # The naive input comes back with the tenant's own offset applied,
        # and rolled forward to the configured 9am open.
        assert available_slot == _iso(day, 9)
        _, freebusy_kwargs = availability_service.freebusy().query.call_args
        # Widened by the default 30-minute travel buffer: an event ending
        # just before 08:30 still eats into the first bookable slot.
        assert freebusy_kwargs["body"]["timeMin"] == _iso(day, 8)

        booking_service = _mock_calendar_build()
        with patch("calendar_client.build", return_value=booking_service), patch(
            "sms_dispatch.Client"
        ) as twilio_client_class:
            twilio_client = MagicMock()
            twilio_client.messages.create.return_value = MagicMock(sid="SM_tenant_settings")
            twilio_client_class.return_value = twilio_client
            booking = call_tool(
                client,
                "book_site_visit",
                {
                    "property_id": property_id,
                    "slot_start": "2026-09-09T10:00:00",
                    "slot_end": "2026-09-09T10:30:00",
                    "confirmed": True,
                },
                caller_phone_number="+15125550202",
            )

        assert booking.status_code == 200
        twilio_client.messages.create.assert_called_once()
        assert twilio_client.messages.create.call_args.kwargs["from_"] == "+15125550999"

        async def count_sms_usage():
            conn = await asyncpg.connect(os.environ["DATABASE_URL"])
            try:
                await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
                return await conn.fetchval(
                    """
                    SELECT count(*) FROM usage_events
                    WHERE tenant_id = $1 AND event_type = 'sms'
                      AND source_id = 'SM_tenant_settings'
                    """,
                    TEST_TENANT,
                )
            finally:
                await conn.close()

        assert asyncio.run(count_sms_usage()) == 1
    finally:
        asyncio.run(set_tenant_settings(None, None, None, None))


def test_book_site_visit_requires_caller_phone_number(client, property_id):
    mock_service = _mock_calendar_build()
    with patch("calendar_client.build", return_value=mock_service):
        resp = call_tool(
            client,
            "book_site_visit",
            {"property_id": property_id, "slot_start": "2026-09-09T10:00:00", "slot_end": "2026-09-09T10:30:00"},
        )
    assert resp.status_code == 422


def test_book_site_visit_rejects_already_booked_slot(client, property_id):
    """The slot is reported busy by the (mocked) freebusy check -- the
    re-check-under-lock must reject it rather than double-booking."""
    slot_start = "2026-09-10T10:00:00"
    slot_end = "2026-09-10T10:30:00"
    mock_service = _mock_calendar_build(busy_ranges=[(slot_start, slot_end)])

    with patch("calendar_client.build", return_value=mock_service):
        resp = call_tool(
            client,
            "book_site_visit",
            {"property_id": property_id, "slot_start": slot_start, "slot_end": slot_end, "confirmed": True},
            caller_phone_number="+15125550201",
        )

    assert resp.status_code == 422
    assert "no longer available" in resp.json()["detail"]


async def _record_marketing_consent(phone: str, granted: bool) -> None:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
        contact_id = await conn.fetchval(
            "INSERT INTO contacts (tenant_id, phone_number) VALUES ($1, $2) "
            "ON CONFLICT (tenant_id, phone_number) DO UPDATE SET phone_number = EXCLUDED.phone_number RETURNING id",
            TEST_TENANT,
            phone,
        )
        await conn.execute(
            "INSERT INTO consent_records (tenant_id, contact_id, purpose, granted, capture_method) "
            "VALUES ($1, $2, 'marketing', $3, 'verbal')",
            TEST_TENANT,
            contact_id,
            granted,
        )
    finally:
        await conn.close()


async def _agent_name_for(phone: str) -> str | None:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
        return await conn.fetchval(
            "SELECT a.agent_name FROM appointments a JOIN leads l ON l.id = a.lead_id "
            "JOIN contacts c ON c.id = l.contact_id WHERE c.phone_number = $1",
            phone,
        )
    finally:
        await conn.close()


def test_opted_out_contact_gets_the_booking_but_no_confirmation_sms(client, property_id):
    """PV-CONS-01: a confirmation is transactional (no consent row needed),
    but a contact whose latest marketing row is granted=false has opted out
    and gets no text. The booking itself still happens."""
    phone = "+15555550151"
    asyncio.run(_record_marketing_consent(phone, granted=False))
    with patch("calendar_client.build", return_value=_mock_calendar_build()), patch("sms_dispatch.Client") as twilio:
        resp = call_tool(
            client,
            "book_site_visit",
            {"property_id": property_id, "slot_start": "2026-09-11T11:00:00", "slot_end": "2026-09-11T11:30:00", "confirmed": True},
            caller_phone_number=phone,
        )
    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert result["appointment_id"]
    assert result["confirmation_sms_sent"] is False
    assert result["confirmation_sms_suppressed"] == "opted_out"
    twilio.return_value.messages.create.assert_not_called()


def test_agent_name_is_stored_without_non_name_pii(client, property_id):
    """PV-PRIV-02: agent_name is model-authored free text persisted to
    appointments.agent_name. The name stays; a phone/email/card does not."""
    phone = "+15555550152"
    with patch("calendar_client.build", return_value=_mock_calendar_build()), patch("sms_dispatch.Client") as twilio:
        twilio.return_value.messages.create.return_value = MagicMock(sid="SM_mask_test")
        resp = call_tool(
            client,
            "book_site_visit",
            {
                "property_id": property_id,
                "slot_start": "2026-09-11T13:00:00",
                "slot_end": "2026-09-11T13:30:00",
                "agent_name": "Pat Agent 555-555-0153 pat@example.com",
                "confirmed": True,
            },
            caller_phone_number=phone,
        )
    assert resp.status_code == 200, resp.text
    assert asyncio.run(_agent_name_for(phone)) == "Pat Agent <PHONE_NUMBER> <EMAIL_ADDRESS>"
