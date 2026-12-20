"""Tenant-owned booking and messaging configuration with local-dev fallbacks."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

import asyncpg


@dataclass(frozen=True)
class TenantOperationalSettings:
    agency_name: str
    sms_sender_number: str | None
    whatsapp_sender_number: str | None
    time_zone: str
    business_hours: tuple[int, int]
    # Per-weekday bookable windows (018). None means this tenant has not
    # configured one, and booking falls back to `business_hours` applied
    # to every day -- including Sunday, which is why configuring this is
    # worth doing for any real agent.
    booking_hours: dict | None
    # Minutes. None means "use the client default" rather than zero --
    # 0 is a real, distinct choice (back-to-back showings allowed,
    # same-minute booking allowed) and must not be confused with unset.
    booking_buffer_minutes: int | None
    booking_min_notice_minutes: int | None
    # Migration 023. "ar" = Arabic and English texts.
    call_language: str = "en"
    # Migrations 023-025: UAE wording, the ORN on texts, WhatsApp templates.
    market: str = "US"
    brokerage_licence_number: str | None = None
    follow_up_channel: str = "sms"
    whatsapp_templates: dict | None = None


async def get_tenant_operational_settings(
    connection: asyncpg.Connection, tenant_id: str
) -> TenantOperationalSettings:
    row = await connection.fetchrow(
        """
        SELECT agency_name, sms_sender_number, whatsapp_sender_number, time_zone,
               business_hours_start_hour, business_hours_end_hour, booking_hours,
               booking_buffer_minutes, booking_min_notice_minutes, call_language,
               market, brokerage_licence_number, follow_up_channel, whatsapp_templates
        FROM tenant_settings
        WHERE tenant_id = $1
        """,
        tenant_id,
    )

    start_hour = int(os.environ.get("BUSINESS_HOURS_START_HOUR", "9"))
    end_hour = int(os.environ.get("BUSINESS_HOURS_END_HOUR", "17"))
    if not 0 <= start_hour < end_hour <= 24:
        raise ValueError("BUSINESS_HOURS_START_HOUR and BUSINESS_HOURS_END_HOUR must define a valid range")

    return TenantOperationalSettings(
        agency_name=row["agency_name"] if row and row["agency_name"] else os.environ.get("AGENCY_NAME", "our brokerage"),
        sms_sender_number=(
            row["sms_sender_number"] if row and row["sms_sender_number"] else os.environ.get("TWILIO_SMS_FROM_NUMBER")
        ),
        whatsapp_sender_number=(
            row["whatsapp_sender_number"]
            if row and row["whatsapp_sender_number"]
            else os.environ.get("TWILIO_WHATSAPP_FROM_NUMBER")
        ),
        time_zone=(
            row["time_zone"] if row and row["time_zone"] else os.environ.get("BUSINESS_TIME_ZONE", "UTC")
        ),
        business_hours=(
            (
                row["business_hours_start_hour"],
                row["business_hours_end_hour"],
            )
            if row
            and row["business_hours_start_hour"] is not None
            and row["business_hours_end_hour"] is not None
            else (start_hour, end_hour)
        ),
        # asyncpg hands JSONB back as a str unless a codec is registered,
        # so parse rather than assuming a dict. There is no env-var
        # fallback by design: a per-weekday schedule is per-agent and
        # process-wide config could not express it meaningfully.
        booking_hours=_parse_booking_hours(row["booking_hours"] if row else None),
        booking_buffer_minutes=row["booking_buffer_minutes"] if row else None,
        booking_min_notice_minutes=row["booking_min_notice_minutes"] if row else None,
        call_language=row["call_language"] if row else "en",
        market=row["market"] if row else "US",
        brokerage_licence_number=row["brokerage_licence_number"] if row else None,
        follow_up_channel=row["follow_up_channel"] if row else "sms",
        whatsapp_templates=_parse_booking_hours(row["whatsapp_templates"] if row else None) or {},
    )


def _parse_booking_hours(raw) -> dict | None:
    if not raw:
        return None
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None
