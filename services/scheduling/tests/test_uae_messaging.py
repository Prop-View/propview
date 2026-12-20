"""UAE follow-ups (migration 025): channel choice, wording that works on
one-way UAE SMS, the ORN on every message, and the 09:00-18:00 marketing
window. Twilio is replaced at the send functions; no account is needed.

Run: python -m pytest tests/test_uae_messaging.py -v
"""

import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from twilio.base.exceptions import TwilioRestException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sms_dispatch  # noqa: E402
from followup_channel import (  # noqa: E402
    MessagingConfig,
    send_follow_up,
    sender_label,
    template_variables,
)
from sms_dispatch import (  # noqa: E402
    build_no_show_followup,
    build_nurture_followup,
    build_visit_confirmation,
)
from sms_policy import within_marketing_hours  # noqa: E402

SID = "HX" + "0123456789abcdef" * 2
DUBAI = ZoneInfo("Asia/Dubai")
VISIT = datetime(2026, 12, 22, 16, 30, tzinfo=DUBAI)


def _send(**kwargs):
    sms = AsyncMock(return_value="SM1")
    whatsapp = AsyncMock(return_value="MM1")
    defaults = dict(
        language="en", sms_body="body", agency_name="Gulf Homes", visit_time=VISIT,
        sms_fn=sms, whatsapp_fn=whatsapp,
    )
    defaults.update(kwargs)
    kind = defaults.pop("kind", "visit_confirmation")
    result = asyncio.run(send_follow_up(kind, "+971501234567", **defaults))
    return result, sms, whatsapp


def test_whatsapp_template_used_when_configured():
    config = MessagingConfig(
        whatsapp_sender_number="+97145550000", follow_up_channel="whatsapp",
        whatsapp_templates={"visit_confirmation": {"en": SID}},
    )
    result, sms, whatsapp = _send(config=config)
    assert (result.channel, result.sid) == ("whatsapp", "MM1")
    sms.assert_not_called()
    to, sid, variables = whatsapp.call_args.args
    assert (to, sid) == ("+971501234567", SID)
    assert variables == {"1": "Gulf Homes", "2": "Tuesday, December 22 at 4:30 PM"}
    assert whatsapp.call_args.kwargs == {"from_number": "+97145550000"}


@pytest.mark.parametrize("config, language", [
    (MessagingConfig(follow_up_channel="sms", whatsapp_sender_number="+9714", whatsapp_templates={"visit_confirmation": {"en": SID}}), "en"),
    (MessagingConfig(follow_up_channel="whatsapp", whatsapp_templates={"visit_confirmation": {"en": SID}}), "en"),  # no sender
    (MessagingConfig(follow_up_channel="whatsapp", whatsapp_sender_number="+9714", whatsapp_templates={"visit_confirmation": {"en": SID}}), "ar"),  # no Arabic template
    (MessagingConfig(follow_up_channel="whatsapp", whatsapp_sender_number="+9714", whatsapp_templates={"visit_confirmation": {"en": "HXnope"}}), "en"),
])
def test_anything_missing_falls_back_to_sms(config, language):
    result, sms, whatsapp = _send(config=config, language=language)
    assert result.channel == "sms"
    whatsapp.assert_not_called()
    sms.assert_called_once()


def test_a_rejected_template_falls_back_to_sms():
    config = MessagingConfig(
        whatsapp_sender_number="+97145550000", follow_up_channel="whatsapp",
        whatsapp_templates={"no_show": {"en": SID}},
    )
    failing = AsyncMock(side_effect=TwilioRestException(400, "uri", "template paused"))
    sms = AsyncMock(return_value="SM1")
    result = asyncio.run(send_follow_up(
        "no_show", "+971501234567", config=config, language="en", sms_body="b",
        agency_name="Gulf Homes", sms_fn=sms, whatsapp_fn=failing,
    ))
    assert result.channel == "sms"


def test_arabic_template_gets_arabic_time():
    assert template_variables("visit_confirmation", "Gulf Homes", VISIT, "ar")["2"].startswith("الثلاثاء")


def test_template_is_sent_with_content_variables(monkeypatch):
    created = {}

    class Messages:
        def create(self, **kwargs):
            created.update(kwargs)
            return type("M", (), {"sid": "MM9"})()

    monkeypatch.setattr(sms_dispatch, "_get_client", lambda: type("C", (), {"messages": Messages()})())
    sid = asyncio.run(sms_dispatch.send_whatsapp_template("+971501234567", SID, {"1": "جلف"}, from_number="+9714555"))
    assert sid == "MM9"
    assert created["to"] == "whatsapp:+971501234567"
    assert created["from_"] == "whatsapp:+9714555"
    assert created["content_sid"] == SID
    assert json.loads(created["content_variables"]) == {"1": "جلف"}
    assert "body" not in created


@pytest.mark.parametrize("text", [
    build_visit_confirmation(VISIT, 7, "Gulf Homes", "en", "AE"),
    build_visit_confirmation(VISIT, 7, "Gulf Homes", "ar", "AE"),
    build_no_show_followup("Gulf Homes", "en", "AE"),
    build_no_show_followup("Gulf Homes", "ar", "AE"),
    build_nurture_followup("Gulf Homes", "en", "AE"),
    build_nurture_followup("Gulf Homes", "ar", "AE"),
])
def test_uae_texts_never_ask_for_a_reply(text):
    """UAE SMS is one-way and may not carry a URL or phone number."""
    lowered = text.lower()
    assert "reply" not in lowered and "stop" not in lowered
    assert "أرسلوا" not in text and "ردوا" not in text
    assert "http" not in lowered and "+971" not in text


def test_us_texts_are_unchanged():
    assert build_nurture_followup("Acme", "en") == build_nurture_followup("Acme", "en", "US")
    assert "Reply STOP" in build_nurture_followup("Acme", "en", "US")


@pytest.mark.parametrize("market, licence, expected", [
    ("AE", "12345", "Gulf Homes (ORN 12345)"),
    ("AE", None, "Gulf Homes"),
    ("US", "12345", "Gulf Homes"),
])
def test_orn_goes_next_to_the_name_in_the_uae(market, licence, expected):
    assert sender_label("Gulf Homes", market, licence) == expected


@pytest.mark.parametrize("hour, market, allowed", [
    (8, "AE", False), (9, "AE", True), (17, "AE", True), (18, "AE", False), (20, "AE", False),
    (8, "US", True), (20, "US", True), (21, "US", False),
])
def test_marketing_window(hour, market, allowed):
    now = datetime(2026, 12, 22, hour, 30, tzinfo=DUBAI)
    assert within_marketing_hours(now, "Asia/Dubai", market) is allowed
