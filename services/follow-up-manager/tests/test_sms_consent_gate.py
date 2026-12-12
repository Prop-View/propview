"""PV-CONS-01 (sending side): consent gate and quiet hours for follow-up SMS.

Real Postgres (RLS-enforced consent_records, migration 015); Twilio mocked,
as in test_followup_manager.py. The clock for the quiet-hours check is
pinned per test; the overdue/stale thresholds still use Postgres now().

NEEDS LEGAL REVIEW: see ../../scheduling/sms_policy.py for the decisions
these tests pin down.
"""

from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.append(str(Path(__file__).resolve().parent.parent.parent / "scheduling"))

os.environ.setdefault("DATABASE_URL", "postgresql://propview_app:devpassword@localhost:5433/propview_dev")
os.environ.setdefault("TWILIO_ACCOUNT_SID", "AC_test")
os.environ.setdefault("TWILIO_AUTH_TOKEN", "token_test")
os.environ.setdefault("TWILIO_SMS_FROM_NUMBER", "+15125550000")

import asyncpg  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402

import followup_scan  # noqa: E402
from followup_scan import _scan_no_shows, _scan_nurture, close_pool  # noqa: E402
from sms_policy import within_sending_hours  # noqa: E402

TEST_TENANT = "test-sms-consent-gate"
AGENCY = "Test Agency"
CHICAGO = "America/Chicago"


async def _cleanup() -> None:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
        for table in ("follow_ups", "consent_records", "usage_events", "appointments", "interactions", "leads", "contacts"):
            await conn.execute(f"DELETE FROM {table} WHERE tenant_id = $1", TEST_TENANT)
    finally:
        await conn.close()


@pytest.fixture(autouse=True)
def cleanup_around_each_test():
    asyncio.run(_cleanup())
    yield
    asyncio.run(_cleanup())


@pytest_asyncio.fixture(autouse=True)
async def reset_pool_between_tests():
    yield
    await close_pool()


def pin_clock(monkeypatch, hour: int, minute: int = 0, zone: str = CHICAGO) -> None:
    moment = datetime.now(ZoneInfo(zone)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    monkeypatch.setattr(followup_scan, "_now", lambda: moment)


async def _contact_with_lead(suffix: str, consent: list[bool] | None = None) -> dict:
    """consent: marketing decisions in chronological order (latest last)."""
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
    contact_id = await conn.fetchval(
        "INSERT INTO contacts (tenant_id, phone_number) VALUES ($1, $2) RETURNING id",
        TEST_TENANT,
        f"+1555555{suffix}",
    )
    lead_id = await conn.fetchval(
        "INSERT INTO leads (tenant_id, contact_id) VALUES ($1, $2) RETURNING id", TEST_TENANT, contact_id
    )
    base = datetime.now(timezone.utc) - timedelta(days=30)
    for i, granted in enumerate(consent or []):
        await conn.execute(
            "INSERT INTO consent_records (tenant_id, contact_id, purpose, granted, capture_method, captured_at) "
            "VALUES ($1, $2, 'marketing', $3, 'verbal', $4)",
            TEST_TENANT,
            contact_id,
            granted,
            base + timedelta(days=i),
        )
    return {"conn": conn, "contact_id": contact_id, "lead_id": lead_id}


async def _stale_call(row: dict) -> None:
    await row["conn"].execute(
        "INSERT INTO interactions (tenant_id, contact_id, lead_id, call_id, created_at) VALUES ($1, $2, $3, $4, $5)",
        TEST_TENANT,
        row["contact_id"],
        row["lead_id"],
        f"call-{row['lead_id']}",
        datetime.now(timezone.utc) - timedelta(days=3),
    )


async def _overdue_appointment(row: dict) -> None:
    await row["conn"].execute(
        "INSERT INTO appointments (tenant_id, lead_id, scheduled_at, status) VALUES ($1, $2, $3, 'scheduled')",
        TEST_TENANT,
        row["lead_id"],
        datetime.now(timezone.utc) - timedelta(hours=2),
    )


async def _ledger(row: dict, kind: str) -> int:
    return await row["conn"].fetchval(
        "SELECT count(*) FROM follow_ups WHERE lead_id = $1 AND kind = $2", row["lead_id"], kind
    )


def _sms():
    return AsyncMock(return_value="SM_test")


# --- quiet hours (pure) -------------------------------------------------------

@pytest.mark.parametrize(
    "hour,minute,allowed",
    [(7, 59, False), (8, 0, True), (12, 0, True), (20, 59, True), (21, 0, False), (23, 30, False), (2, 0, False)],
)
def test_sending_window_is_8am_to_9pm_local(hour, minute, allowed):
    local = datetime(2026, 12, 11, hour, minute, tzinfo=ZoneInfo(CHICAGO))
    assert within_sending_hours(local, CHICAGO) is allowed
    # Same instant expressed in UTC gives the same answer: the check is in
    # the recipient's (tenant's) zone, not the server's.
    assert within_sending_hours(local.astimezone(timezone.utc), CHICAGO) is allowed


def test_naive_datetimes_are_refused():
    with pytest.raises(ValueError):
        within_sending_hours(datetime(2026, 12, 11, 12, 0), CHICAGO)


# --- nurture = marketing: needs a granted row -----------------------------------

@pytest.mark.asyncio
async def test_nurture_not_sent_without_any_consent_row(monkeypatch):
    """The behaviour change: no recorded marketing consent, no nurture text."""
    pin_clock(monkeypatch, 12)
    row = await _contact_with_lead("0160")
    await _stale_call(row)
    with patch("followup_scan.send_sms", _sms()) as send:
        sent = await _scan_nurture(TEST_TENANT, AGENCY, time_zone=CHICAGO)
    assert sent == 0
    send.assert_not_called()
    assert await _ledger(row, "nurture") == 0
    await row["conn"].close()


@pytest.mark.asyncio
async def test_nurture_sent_with_granted_consent(monkeypatch):
    pin_clock(monkeypatch, 12)
    row = await _contact_with_lead("0161", consent=[True])
    await _stale_call(row)
    with patch("followup_scan.send_sms", _sms()) as send:
        sent = await _scan_nurture(TEST_TENANT, AGENCY, time_zone=CHICAGO)
    assert sent == 1
    send.assert_called_once()
    assert await _ledger(row, "nurture") == 1
    await row["conn"].close()


@pytest.mark.asyncio
async def test_latest_marketing_row_decides(monkeypatch):
    """Granted, then withdrawn: withdrawn wins. Withdrawn, then granted
    again: granted wins."""
    pin_clock(monkeypatch, 12)
    withdrawn = await _contact_with_lead("0162", consent=[True, False])
    regranted = await _contact_with_lead("0163", consent=[False, True])
    await _stale_call(withdrawn)
    await _stale_call(regranted)
    with patch("followup_scan.send_sms", _sms()) as send:
        sent = await _scan_nurture(TEST_TENANT, AGENCY, time_zone=CHICAGO)
    assert sent == 1
    assert send.call_args.args[0] == "+15555550163"
    assert await _ledger(withdrawn, "nurture") == 0
    await withdrawn["conn"].close()
    await regranted["conn"].close()


@pytest.mark.asyncio
async def test_other_purposes_do_not_count_as_marketing_consent(monkeypatch):
    pin_clock(monkeypatch, 12)
    row = await _contact_with_lead("0164")
    await row["conn"].execute(
        "INSERT INTO consent_records (tenant_id, contact_id, purpose, granted, capture_method) "
        "VALUES ($1, $2, 'recording', true, 'verbal'), ($1, $2, 'data_processing', true, 'verbal')",
        TEST_TENANT,
        row["contact_id"],
    )
    await _stale_call(row)
    with patch("followup_scan.send_sms", _sms()) as send:
        assert await _scan_nurture(TEST_TENANT, AGENCY, time_zone=CHICAGO) == 0
    send.assert_not_called()
    await row["conn"].close()


@pytest.mark.asyncio
async def test_nurture_deferred_in_quiet_hours_then_sent(monkeypatch):
    """Deferred, not dropped: nothing is logged at 22:00, so the 09:00 run
    sends it."""
    row = await _contact_with_lead("0165", consent=[True])
    await _stale_call(row)

    pin_clock(monkeypatch, 22)
    with patch("followup_scan.send_sms", _sms()) as send:
        assert await _scan_nurture(TEST_TENANT, AGENCY, time_zone=CHICAGO) == 0
    send.assert_not_called()
    assert await _ledger(row, "nurture") == 0

    pin_clock(monkeypatch, 9)
    with patch("followup_scan.send_sms", _sms()) as send:
        assert await _scan_nurture(TEST_TENANT, AGENCY, time_zone=CHICAGO) == 1
    send.assert_called_once()
    await row["conn"].close()


@pytest.mark.asyncio
async def test_quiet_hours_use_the_tenant_zone_not_the_server_zone(monkeypatch):
    """14:00 UTC is 08:00 in Chicago (inside) but 06:00 in Los Angeles
    (outside) in winter."""
    row = await _contact_with_lead("0166", consent=[True])
    await _stale_call(row)
    moment = datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(followup_scan, "_now", lambda: moment)
    with patch("followup_scan.send_sms", _sms()) as send:
        assert await _scan_nurture(TEST_TENANT, AGENCY, time_zone="America/Los_Angeles") == 0
        assert await _scan_nurture(TEST_TENANT, AGENCY, time_zone=CHICAGO) == 1
    send.assert_called_once()
    await row["conn"].close()


# --- no-show = transactional: blocked only by an opt-out -----------------------

@pytest.mark.asyncio
async def test_no_show_sent_without_any_consent_row(monkeypatch):
    pin_clock(monkeypatch, 12)
    row = await _contact_with_lead("0170")
    await _overdue_appointment(row)
    with patch("followup_scan.send_sms", _sms()) as send:
        assert await _scan_no_shows(TEST_TENANT, AGENCY, time_zone=CHICAGO) == 1
    send.assert_called_once()
    await row["conn"].close()


@pytest.mark.asyncio
async def test_no_show_suppressed_after_opt_out(monkeypatch):
    pin_clock(monkeypatch, 12)
    row = await _contact_with_lead("0171", consent=[True, False])
    await _overdue_appointment(row)
    with patch("followup_scan.send_sms", _sms()) as send:
        assert await _scan_no_shows(TEST_TENANT, AGENCY, time_zone=CHICAGO) == 0
    send.assert_not_called()
    # The status flip is independent of whether we may text them.
    status = await row["conn"].fetchval("SELECT status FROM appointments WHERE lead_id = $1", row["lead_id"])
    assert status == "no_show"
    assert await _ledger(row, "no_show") == 0
    await row["conn"].close()


@pytest.mark.asyncio
async def test_no_show_deferred_in_quiet_hours_but_status_still_flips(monkeypatch):
    row = await _contact_with_lead("0172")
    await _overdue_appointment(row)

    pin_clock(monkeypatch, 6)
    with patch("followup_scan.send_sms", _sms()) as send:
        assert await _scan_no_shows(TEST_TENANT, AGENCY, time_zone=CHICAGO) == 0
    send.assert_not_called()
    status = await row["conn"].fetchval("SELECT status FROM appointments WHERE lead_id = $1", row["lead_id"])
    assert status == "no_show"

    pin_clock(monkeypatch, 10)
    with patch("followup_scan.send_sms", _sms()) as send:
        assert await _scan_no_shows(TEST_TENANT, AGENCY, time_zone=CHICAGO) == 1
    send.assert_called_once()
    await row["conn"].close()
