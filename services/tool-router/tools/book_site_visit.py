"""
PROP-403/404: book_site_visit -- books a calendar slot and dispatches an
SMS confirmation, guarded by a Redis lock on the exact slot
(../../scheduling/redis_lock.py) so two concurrent calls can't both book
the same time (Sprint 4's risk register: "Property Double Booking...
Redis distributed locking on calendar slot keys during booking execution").
"""

from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from redis_client import get_redis_client
from tools._calendar_context import get_calendar_client
from tools._lead_context import ensure_contact_and_lead, require_visible_property
from tools._pii_masking import mask_non_name_pii
from tools._tenant_settings import get_tenant_operational_settings

sys.path.append(str(Path(__file__).resolve().parent.parent.parent / "scheduling"))  # append, not insert(0) -- see _calendar_context.py
from calendar_client import TimeSlot, parse_iso_datetime  # noqa: E402
from redis_lock import SlotLock, slot_lock_key  # noqa: E402
from sms_dispatch import SmsDispatchError, build_appointment_confirmation, send_sms  # noqa: E402
from sms_policy import transactional_sms_allowed  # noqa: E402
from usage_metering import record_usage_event  # noqa: E402


class BookSiteVisitArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")  # PV-AI-05

    property_id: int | None = Field(None, ge=1, le=2**63 - 1)
    # ISO 8601 -- must match a start returned by check_calendar_slots
    slot_start: str = Field(..., min_length=10, max_length=40)
    slot_end: str = Field(..., min_length=10, max_length=40)
    agent_name: str | None = Field(None, max_length=100)


async def book_site_visit(
    connection: asyncpg.Connection,
    args: BookSiteVisitArgs,
    *,
    tenant_id: str,
    caller_phone_number: str | None = None,
    lead_id: int | None = None,
) -> dict:
    """`caller_phone_number`/`lead_id` are call-scoped context, same
    treatment as update_lead_qualification.py -- if the caller books a
    visit without any prior BANT capture in this call, a bare contact+lead
    is created here rather than failing (see ensure_contact_and_lead)."""
    if not caller_phone_number:
        raise ValueError("caller_phone_number is required to book a site visit")

    await require_visible_property(connection, tenant_id, args.property_id)
    contact_id, lead_id = await ensure_contact_and_lead(connection, tenant_id, caller_phone_number, lead_id)

    client = await get_calendar_client(connection, tenant_id)
    settings = await get_tenant_operational_settings(connection, tenant_id)
    slot = TimeSlot(
        client.normalize_datetime(parse_iso_datetime(args.slot_start)),
        client.normalize_datetime(parse_iso_datetime(args.slot_end)),
    )
    duration_minutes = int((slot.end - slot.start).total_seconds() // 60)

    lock_key = slot_lock_key(tenant_id, "primary", slot.start.isoformat())
    async with SlotLock(get_redis_client(), lock_key):
        # Re-check the slot is still actually open now that we hold the
        # lock: a concurrent booking that started (and already released
        # its own lock) just before this one acquired it could have taken
        # it in between check_calendar_slots and this call.
        # min_notice_minutes=0 deliberately. This is verifying one specific
        # slot the caller was already offered, not offering new ones -- and
        # a slot offered at the edge of the notice window drifts inside it
        # while the caller is still talking. Re-applying the floor here
        # would reject a legitimately-offered slot at the moment of
        # confirmation, which reads as a system fault to the caller. The
        # travel buffer still applies, because that is a fact about whether
        # the agent can physically be there, not a policy about offering.
        still_open = await client.find_open_slots(
            slot.start,
            slot.end + timedelta(seconds=1),
            duration_minutes=duration_minutes,
            max_results=50,
            min_notice_minutes=0,
        )
        if not any(s.start == slot.start for s in still_open):
            raise ValueError("That slot is no longer available -- please choose a different time")

        event_id = await client.book_event(
            slot, summary="Property site visit", description=f"property_id={args.property_id}"
        )

        appointment_id = await connection.fetchval(
            """
            INSERT INTO appointments (
                tenant_id, lead_id, property_id, scheduled_at, status, agent_name, calendar_event_id
            )
            VALUES ($1, $2, $3, $4, 'scheduled', $5, $6)
            RETURNING id
            """,
            tenant_id,
            lead_id,
            args.property_id,
            slot.start,
            mask_non_name_pii(args.agent_name),  # PV-PRIV-02
            # Stored, not just returned (migration 020): without it there
            # is no way back from this row to the agent's diary, so
            # cancelling or moving the visit can only ever be half done.
            event_id,
        )

    # SMS confirmation is best-effort and happens after the lock is
    # released -- a slow/failed SMS provider should never hold the slot
    # lock open and block other bookings.
    confirmation_sent = False
    # PV-CONS-01: a confirmation is transactional and is sent without a
    # consent row, but never to a contact who has opted out (latest
    # marketing consent row granted=false). See ../../scheduling/sms_policy.py.
    opted_out = not await transactional_sms_allowed(connection, tenant_id, contact_id)
    try:
        if opted_out:
            raise SmsDispatchError("contact has opted out of SMS")
        address = f"property #{args.property_id}" if args.property_id else "the property"
        # No-leading-zero day/hour (%-d/%-I) are a glibc strftime extension --
        # they raise ValueError("Invalid format string") on Windows, which
        # main.py's broad `except ValueError` then reports as a misleading
        # 422 on every booking. Built manually instead so this works
        # identically on every platform. Found by actually running the
        # booking test suite on Windows, not assumed.
        hour_12 = slot.start.strftime("%I:%M %p").lstrip("0")
        formatted_time = f"{slot.start.strftime('%A, %B')} {slot.start.day} at {hour_12}"
        body = build_appointment_confirmation(address, formatted_time, agency_name=settings.agency_name)
        message_sid = await send_sms(
            caller_phone_number,
            body,
            from_number=settings.sms_sender_number,
        )
        await record_usage_event(
            connection,
            tenant_id,
            "sms",
            message_sid,
            metadata={"purpose": "appointment_confirmation", "appointment_id": appointment_id},
        )
        confirmation_sent = True
        await connection.execute("UPDATE appointments SET confirmation_sms_sent_at = now() WHERE id = $1", appointment_id)
    except SmsDispatchError:
        pass

    return {
        "appointment_id": appointment_id,
        "calendar_event_id": event_id,
        "scheduled_at": slot.start.isoformat(),
        "confirmation_sms_sent": confirmation_sent,
        **({"confirmation_sms_suppressed": "opted_out"} if opted_out else {}),
    }
