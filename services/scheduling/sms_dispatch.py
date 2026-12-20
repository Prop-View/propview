"""
PROP-404: SMS/WhatsApp confirmation dispatch via Twilio's messaging API.

Twilio's Python SDK is synchronous (uses `requests` under the hood) --
every call here runs it in a thread via `asyncio.to_thread`, same
async-first treatment `calendar_client.py` gives the (also synchronous)
Google API client.

**Not live-verified**: no real Twilio Account SID/Auth Token available in
this environment -- same gap PROP-101's own docs already flag ("Twilio
Account SID/Auth Token... waiting on real account credentials"). Unit
tests (tests/test_sms_dispatch.py) mock the Twilio client to verify the
message body/routing logic without needing a real account.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime

from twilio.rest import Client


class SmsDispatchError(RuntimeError):
    pass


def _get_client() -> Client:
    account_sid = os.environ.get("TWILIO_ACCOUNT_SID")
    auth_token = os.environ.get("TWILIO_AUTH_TOKEN")
    if not account_sid or not auth_token:
        raise SmsDispatchError("TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN not set")
    return Client(account_sid, auth_token)


def _send_sync(to_number: str, from_number: str, body: str) -> str:
    message = _get_client().messages.create(to=to_number, from_=from_number, body=body)
    return message.sid


async def send_sms(to_number: str, body: str, from_number: str | None = None) -> str:
    sender = from_number or os.environ.get("TWILIO_SMS_FROM_NUMBER")
    if not sender:
        raise SmsDispatchError("TWILIO_SMS_FROM_NUMBER not set")
    return await asyncio.to_thread(_send_sync, to_number, sender, body)


def _send_template_sync(to_number: str, from_number: str, content_sid: str, variables: dict[str, str]) -> str:
    message = _get_client().messages.create(
        to=to_number,
        from_=from_number,
        content_sid=content_sid,
        content_variables=json.dumps(variables, ensure_ascii=False),
    )
    return message.sid


async def send_whatsapp_template(
    to_number: str, content_sid: str, variables: dict[str, str], from_number: str | None = None
) -> str:
    """A Meta-approved template, by its Twilio Content SID. The only kind of
    WhatsApp message we may start: a phone call does not open the 24-hour
    window in which free text is allowed (migration 025)."""
    sender = from_number or os.environ.get("TWILIO_WHATSAPP_FROM_NUMBER")
    if not sender:
        raise SmsDispatchError("TWILIO_WHATSAPP_FROM_NUMBER not set")
    return await asyncio.to_thread(
        _send_template_sync, f"whatsapp:{to_number}", f"whatsapp:{sender}", content_sid, variables
    )


async def send_whatsapp(to_number: str, body: str, from_number: str | None = None) -> str:
    sender = from_number or os.environ.get("TWILIO_WHATSAPP_FROM_NUMBER")
    if not sender:
        raise SmsDispatchError("TWILIO_WHATSAPP_FROM_NUMBER not set")
    return await asyncio.to_thread(_send_sync, f"whatsapp:{to_number}", f"whatsapp:{sender}", body)


# Texts for an Arabic-language agency carry both languages, Arabic first:
# the agency's callers use either, and a confirmation or security code the
# recipient cannot read is worse than a longer message. Arabic text costs
# more segments (70 characters each rather than 160).
# DRAFT Arabic wording -- not yet checked by a native speaker.
_AR_DAYS = ("الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد")
_AR_MONTHS = (
    "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
    "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
)


def _bilingual(arabic: str, english: str) -> str:
    return f"{arabic}\n\n{english}"


def format_visit_time(when: datetime, language: str = "en") -> str:
    """`when` must already be in the agency's time zone. Built by hand:
    %-d/%-I are glibc-only and raise on Windows, and strftime's Arabic
    names would depend on the server's installed locales."""
    if language == "ar":
        hour = f"{when.hour % 12 or 12}:{when.minute:02d} {'صباحاً' if when.hour < 12 else 'مساءً'}"
        return f"{_AR_DAYS[when.weekday()]} {when.day} {_AR_MONTHS[when.month - 1]} الساعة {hour}"
    return f"{when.strftime('%A, %B')} {when.day} at {when.strftime('%I:%M %p').lstrip('0')}"


def build_verification_sms(agency_name: str, code: str, language: str = "en") -> str:
    english = (
        f"{agency_name}: your verification code is {code}. It expires in 10 minutes. "
        "If you didn't just call us, ignore this message."
    )
    if language != "ar":
        return english
    return _bilingual(
        f"{agency_name}: رمز التحقق هو {code}. صالح لمدة 10 دقائق. إذا لم تتصلوا بنا الآن، يرجى تجاهل هذه الرسالة.",
        english,
    )


# UAE texts (market AE). Twilio's UAE guidelines: SMS there goes out from a
# pre-registered alphanumeric sender ID and recipients cannot reply, and a
# body may not carry a URL or phone number. So these never say "reply" --
# not to rebook, not STOP -- and say "viewing", the word used there.
# DRAFT Arabic wording -- not yet checked by a native speaker.
def _ae_confirmation(when: datetime, property_id: int | None, agency_name: str, language: str) -> str:
    place = f"property #{property_id}" if property_id else "the property"
    english = f"{agency_name}: your viewing of {place} is confirmed for {format_visit_time(when)}."
    if language != "ar":
        return english
    place_ar = f"العقار رقم {property_id}" if property_id else "العقار"
    return _bilingual(f"{agency_name}: تم تأكيد موعد معاينة {place_ar} يوم {format_visit_time(when, 'ar')}.", english)


def _ae_no_show(agency_name: str, language: str) -> str:
    english = f"{agency_name}: we missed you at your viewing. Call us whenever you would like to rebook."
    if language != "ar":
        return english
    return _bilingual(f"{agency_name}: افتقدناكم في موعد المعاينة. اتصلوا بنا متى رغبتم في تحديد موعد جديد.", english)


def _ae_nurture(agency_name: str, language: str) -> str:
    english = f"{agency_name}: still looking for a property? Call us whenever you would like to arrange a viewing."
    if language != "ar":
        return english
    return _bilingual(f"{agency_name}: هل ما زلتم تبحثون عن عقار؟ اتصلوا بنا متى رغبتم في ترتيب موعد معاينة.", english)


def build_visit_confirmation(
    when: datetime, property_id: int | None, agency_name: str, language: str = "en", market: str = "US"
) -> str:
    if market == "AE":
        return _ae_confirmation(when, property_id, agency_name, language)
    english = build_appointment_confirmation(
        f"property #{property_id}" if property_id else "the property", format_visit_time(when), agency_name=agency_name
    )
    if language != "ar":
        return english
    place = f"العقار رقم {property_id}" if property_id else "العقار"
    return _bilingual(
        f"{agency_name}: تم تأكيد موعد معاينة {place} يوم {format_visit_time(when, 'ar')}. لإيقاف الرسائل أرسلوا STOP.",
        english,
    )


def build_appointment_confirmation(address: str, scheduled_at_local: str, agency_name: str = "Your agent") -> str:
    """The plan's demo scenario: a confirmation text within 10s of booking.
    Kept short and unambiguous -- this is a transactional SMS, not a
    marketing one.

    `agency_name` defaults to a generic phrase: tenant branding isn't
    threaded through to the booking path yet (tenant_settings has no
    agency-display-name column -- only calendar credentials). Callers with
    a real agency name available should pass it explicitly."""
    return f"{agency_name}: your site visit at {address} is confirmed for {scheduled_at_local}. Reply STOP to opt out."


def build_no_show_followup(agency_name: str = "Your agent", language: str = "en", market: str = "US") -> str:
    """Sent once per missed appointment (../follow-up-manager/followup_scan.py).
    Deliberately doesn't repeat the missed time/address the way
    build_appointment_confirmation does -- that slot is no longer
    actionable by the time this fires; the goal is just to re-open the
    conversation, not remind the caller what they missed."""
    if market == "AE":
        return _ae_no_show(agency_name, language)
    english = (
        f"{agency_name}: we missed you at your scheduled site visit. "
        f"Still interested? Call us back or reply to this message to rebook. "
        f"Reply STOP to opt out."
    )
    if language != "ar":
        return english
    return _bilingual(
        f"{agency_name}: افتقدناكم في موعد المعاينة. إذا كنتم ما زلتم مهتمين، اتصلوا بنا أو ردوا على هذه الرسالة "
        "لتحديد موعد جديد. لإيقاف الرسائل أرسلوا STOP.",
        english,
    )


def build_nurture_followup(agency_name: str = "Your agent", language: str = "en", market: str = "US") -> str:
    """Sent once per lead who called in but never booked a site visit
    (../follow-up-manager/followup_scan.py)."""
    if market == "AE":
        return _ae_nurture(agency_name, language)
    english = (
        f"{agency_name}: still looking for your next property? "
        f"We're here whenever you're ready to schedule a visit. "
        f"Reply STOP to opt out."
    )
    if language != "ar":
        return english
    return _bilingual(
        f"{agency_name}: هل ما زلتم تبحثون عن عقار؟ يسعدنا ترتيب موعد معاينة في الوقت المناسب لكم. "
        "لإيقاف الرسائل أرسلوا STOP.",
        english,
    )
