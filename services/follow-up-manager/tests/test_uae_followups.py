"""UAE agencies (market AE, migrations 023-025) through the follow-up scan:
nurture only 09:00-18:00 Dubai time, WhatsApp templates when configured,
usage recorded under the channel actually used.

Real Postgres; Twilio replaced at followup_scan's send functions.

Run: python -m pytest tests/test_uae_followups.py -v
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from followup_channel import MessagingConfig
from test_sms_consent_gate import (  # noqa: F401 -- fixtures are autouse
    TEST_TENANT,
    _contact_with_lead,
    _overdue_appointment,
    _stale_call,
    cleanup_around_each_test,
    pin_clock,
    reset_pool_between_tests,
)
from followup_scan import _scan_no_shows, _scan_nurture

DUBAI = "Asia/Dubai"
SID = "HX" + "0123456789abcdef" * 2
WHATSAPP = MessagingConfig(
    whatsapp_sender_number="+97145550000",
    follow_up_channel="whatsapp",
    whatsapp_templates={"nurture": {"ar": SID}, "no_show": {"ar": SID}},
)


@pytest.mark.asyncio
@pytest.mark.parametrize("hour, sent", [(8, 0), (10, 1), (18, 0), (20, 0)])
async def test_uae_nurture_only_between_9_and_6(monkeypatch, hour, sent):
    pin_clock(monkeypatch, hour, zone=DUBAI)
    row = await _contact_with_lead(f"07{hour:02d}", consent=[True])
    await _stale_call(row)
    with patch("followup_scan.send_sms", AsyncMock(return_value="SM1")):
        count = await _scan_nurture(TEST_TENANT, "Gulf Homes", time_zone=DUBAI, market="AE")
    assert count == sent
    await row["conn"].close()


@pytest.mark.asyncio
async def test_us_nurture_window_is_unchanged(monkeypatch):
    pin_clock(monkeypatch, 20, zone=DUBAI)
    row = await _contact_with_lead("0799", consent=[True])
    await _stale_call(row)
    with patch("followup_scan.send_sms", AsyncMock(return_value="SM1")):
        assert await _scan_nurture(TEST_TENANT, "Acme", time_zone=DUBAI, market="US") == 1
    await row["conn"].close()


@pytest.mark.asyncio
async def test_whatsapp_template_and_usage_channel(monkeypatch):
    pin_clock(monkeypatch, 11, zone=DUBAI)
    row = await _contact_with_lead("0780", consent=[True])
    await _stale_call(row)
    sms = AsyncMock(return_value="SM1")
    whatsapp = AsyncMock(return_value="MM1")
    with patch("followup_scan.send_sms", sms), patch("followup_scan.send_whatsapp_template", whatsapp):
        assert await _scan_nurture(
            TEST_TENANT, "Gulf Homes (ORN 12345)", time_zone=DUBAI, language="ar", market="AE", messaging=WHATSAPP
        ) == 1
    sms.assert_not_called()
    assert whatsapp.call_args.args[1] == SID
    assert whatsapp.call_args.args[2] == {"1": "Gulf Homes (ORN 12345)"}
    usage = await row["conn"].fetchval(
        "SELECT event_type FROM usage_events WHERE tenant_id = $1 AND source_id = $2",
        TEST_TENANT, f"follow-up:nurture:{row['lead_id']}",
    )
    assert usage == "whatsapp"
    await row["conn"].close()


@pytest.mark.asyncio
async def test_uae_no_show_sms_needs_no_reply(monkeypatch):
    pin_clock(monkeypatch, 11, zone=DUBAI)
    row = await _contact_with_lead("0781")
    await _overdue_appointment(row)
    sms = AsyncMock(return_value="SM1")
    with patch("followup_scan.send_sms", sms):
        assert await _scan_no_shows(TEST_TENANT, "Gulf Homes", time_zone=DUBAI, market="AE") == 1
    body = sms.call_args.args[1]
    assert "reply" not in body.lower() and "STOP" not in body
    await row["conn"].close()
