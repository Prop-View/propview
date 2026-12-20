"""Which channel a follow-up goes out on, and sending it (migration 025).

An agency on `follow_up_channel = 'whatsapp'` gets a WhatsApp template
when it has configured both its WhatsApp sender and an approved template
for that message in the call's language. Anything missing falls back to
SMS rather than sending nothing: a booking confirmation that arrives by
SMS beats one that never arrives.

Template variables are fixed here, because the agency writes the template
text in Meta's tool and we only fill the numbered slots. A template that
uses a slot not listed here fails at Twilio, not silently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from twilio.base.exceptions import TwilioRestException

from sms_dispatch import SmsDispatchError, format_visit_time, send_sms, send_whatsapp_template

FollowUpKind = Literal["visit_confirmation", "no_show", "nurture"]
FOLLOW_UP_KINDS: tuple[str, ...] = ("visit_confirmation", "no_show", "nurture")
TEMPLATE_LANGUAGES: tuple[str, ...] = ("en", "ar")
CONTENT_SID_RE = re.compile(r"^HX[0-9a-f]{32}$")

# {{1}}, {{2}}... in the approved template. Documented for agencies in
# docs/uae/UAE_LAUNCH.md.
TEMPLATE_VARIABLES = {
    "visit_confirmation": ("agency_name", "visit_time"),
    "no_show": ("agency_name",),
    "nurture": ("agency_name",),
}
# Meta's categories, which decide price and whether marketing caps apply.
# A no-show message is utility only while it stays neutral.
TEMPLATE_CATEGORY = {"visit_confirmation": "utility", "no_show": "utility", "nurture": "marketing"}


@dataclass(frozen=True)
class MessagingConfig:
    sms_sender_number: str | None = None
    whatsapp_sender_number: str | None = None
    follow_up_channel: str = "sms"
    whatsapp_templates: dict = field(default_factory=dict)


@dataclass(frozen=True)
class SentMessage:
    channel: Literal["sms", "whatsapp"]
    sid: str


def template_sid(config: MessagingConfig, kind: str, language: str) -> str | None:
    sid = (config.whatsapp_templates.get(kind) or {}).get(language)
    return sid if isinstance(sid, str) and CONTENT_SID_RE.match(sid) else None


def template_variables(kind: str, agency_name: str, visit_time: datetime | None = None, language: str = "en") -> dict:
    values = {"agency_name": agency_name}
    if visit_time is not None:
        values["visit_time"] = format_visit_time(visit_time, language)
    return {str(index): values[name] for index, name in enumerate(TEMPLATE_VARIABLES[kind], start=1)}


async def send_follow_up(
    kind: FollowUpKind,
    to_number: str,
    *,
    config: MessagingConfig,
    language: str,
    sms_body: str,
    agency_name: str,
    visit_time: datetime | None = None,
    sms_fn=None,
    whatsapp_fn=None,
) -> SentMessage:
    """Raises SmsDispatchError when nothing could be sent.

    `sms_fn`/`whatsapp_fn` default to the real Twilio senders; callers pass
    their own module's names so tests that patch those keep working."""
    sms_fn = sms_fn or send_sms
    whatsapp_fn = whatsapp_fn or send_whatsapp_template
    sid = template_sid(config, kind, language) if config.follow_up_channel == "whatsapp" else None
    if sid and config.whatsapp_sender_number:
        try:
            message_sid = await whatsapp_fn(
                to_number,
                sid,
                template_variables(kind, agency_name, visit_time, language),
                from_number=config.whatsapp_sender_number,
            )
            return SentMessage("whatsapp", message_sid)
        except (SmsDispatchError, TwilioRestException):
            # A template Meta paused or rejected, or a sender whose display
            # name is not approved yet. Fall through to SMS.
            pass
    kwargs = {"from_number": config.sms_sender_number} if config.sms_sender_number else {}
    return SentMessage("sms", await sms_fn(to_number, sms_body, **kwargs))


def sender_label(agency_name: str, market: str, licence_number: str | None) -> str:
    """How a follow-up names its sender. In the UAE, Bylaw 85/2006 Art. 12
    puts the broker's registration number "in all correspondence", so the
    agency's ORN goes next to its name when the agency has entered one."""
    if market == "AE" and licence_number:
        return f"{agency_name} (ORN {licence_number})"
    return agency_name


def parse_templates(raw) -> dict:
    """asyncpg returns JSONB as text; anything unusable means "none"."""
    import json

    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}
