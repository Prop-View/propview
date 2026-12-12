"""reschedule_appointment -- move a booked site visit to a new time.

Exists for the same reason as cancel_appointment: the agent was already
claiming to do it. Asked on the 2026-12-08 test call to "make it Friday
at 2 instead", it booked a *second* visit, left the first standing, and
told the caller "I've successfully updated your appointment."

Moving is not booking-again. It has to hold the same slot lock a fresh
booking does, re-check the new time is genuinely free, patch the
existing calendar event rather than making another, and leave exactly
one appointment row behind.
"""

from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from redis_client import get_redis_client
from tools._appointment_context import resolve_appointment
from tools._caller_verification import is_caller_verified, verification_required
from tools._calendar_context import get_calendar_client
from tools._lead_context import ensure_contact_and_lead

sys.path.append(str(Path(__file__).resolve().parent.parent.parent / "scheduling"))  # append, not insert(0) -- see _calendar_context.py
from calendar_client import TimeSlot, parse_iso_datetime  # noqa: E402
from redis_lock import SlotLock, slot_lock_key  # noqa: E402


class RescheduleAppointmentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")  # PV-AI-05

    slot_start: str = Field(
        ...,
        min_length=10,
        max_length=40,
        description="ISO 8601 start of the NEW time -- must be one check_calendar_slots returned as available.",
    )
    slot_end: str = Field(..., min_length=10, max_length=40, description="ISO 8601 end of the new time.")
    appointment_id: int | None = Field(
        None,
        ge=1,
        le=2**63 - 1,
        description=(
            "Which appointment to move. Omit it when the caller has only one booked. "
            "Supply it only after the tool returned needs_disambiguation and the caller "
            "said which visit they mean."
        ),
    )
    # PV-AI-05: a spoken yes is required before anything changes. The
    # first call (confirmed omitted/false) returns confirmation_required
    # with what would change, for the agent to read back.
    confirmed: bool = Field(
        False,
        description=(
            "Set true ONLY after you have read the exact change back to the caller and they "
            "clearly said yes. Omit it (or false) on the first call: the tool then returns "
            "confirmation_required with the details to read back, and changes nothing."
        ),
    )


async def _slot_open(client, slot: TimeSlot, duration_minutes: int, resolved) -> bool:
    still_open = await client.find_open_slots(
        slot.start,
        slot.end + timedelta(seconds=1),
        duration_minutes=duration_minutes,
        max_results=50,
        min_notice_minutes=0,
        ignore_busy_within=(
            await client.event_window(resolved.calendar_event_id)
            if resolved.calendar_event_id else None
        ),
    )
    return any(s.start == slot.start for s in still_open)


async def reschedule_appointment(
    connection: asyncpg.Connection,
    args: RescheduleAppointmentArgs,
    *,
    tenant_id: str,
    call_id: str | None = None,
    caller_phone_number: str | None = None,
    lead_id: int | None = None,
) -> dict:
    if not caller_phone_number:
        raise ValueError("caller_phone_number is required to reschedule an appointment")

    # PV-CALLER-01: caller ID is spoofable, so it never authorises this on
    # its own. Checked before the appointment lookup, so an unverified
    # caller can't even learn whether this number has a booking.
    if not await is_caller_verified(get_redis_client(), tenant_id, call_id, caller_phone_number):
        return verification_required("rescheduled")

    contact_id, _ = await ensure_contact_and_lead(connection, tenant_id, caller_phone_number, lead_id)
    resolved = await resolve_appointment(connection, tenant_id, contact_id, args.appointment_id)

    client = await get_calendar_client(connection, tenant_id)

    if isinstance(resolved, list):
        return {
            "rescheduled": False,
            "needs_disambiguation": True,
            "appointments": [a.to_dict(client.time_zone) for a in resolved],
        }

    slot = TimeSlot(
        client.normalize_datetime(parse_iso_datetime(args.slot_start)),
        client.normalize_datetime(parse_iso_datetime(args.slot_end)),
    )
    duration_minutes = int((slot.end - slot.start).total_seconds() // 60)

    if not args.confirmed:
        # Checked first so the agent never asks "move it to 3?" about a
        # time that is not actually free. Re-checked under the lock below
        # on the confirmed call, because it can be taken in between.
        if not await _slot_open(client, slot, duration_minutes, resolved):
            raise ValueError("That slot is no longer available -- please choose a different time")
        return {
            "rescheduled": False,
            "confirmation_required": True,
            "appointment_id": resolved.id,
            "current_scheduled_at": resolved.scheduled_at.astimezone(client.time_zone).isoformat(),
            "requested_scheduled_at": slot.start.isoformat(),
            "message": (
                "Nothing has been moved. Read the change (current time -> new time) back to the "
                "caller; only if they clearly say yes, call reschedule_appointment again with the "
                "same slot, this appointment_id and confirmed=true."
            ),
        }

    lock_key = slot_lock_key(tenant_id, "primary", slot.start.isoformat())
    async with SlotLock(get_redis_client(), lock_key):
        # Same re-check book_site_visit does, and for the same reason:
        # the new time was offered moments ago and somebody else may
        # have taken it since. min_notice_minutes=0 because this is a
        # slot the caller was already offered, not a new offer.
        #
        # Excluding this appointment's own event matters more than it
        # looks. It is still in the diary, and the travel buffer extends
        # either side of it, so "can we push my 11:30 back to 12?" would
        # be refused on the grounds that 11:30 is busy -- which it is,
        # with the very visit being moved.
        if not await _slot_open(client, slot, duration_minutes, resolved):
            raise ValueError("That slot is no longer available -- please choose a different time")

        if resolved.calendar_event_id:
            # Patch, never delete-and-recreate: the id is what the
            # appointments row holds, so a failed recreate would orphan
            # the booking (see calendar_client.move_event).
            await client.move_event(resolved.calendar_event_id, slot)

        await connection.execute(
            "UPDATE appointments SET scheduled_at = $1 WHERE id = $2 AND tenant_id = $3",
            slot.start,
            resolved.id,
            tenant_id,
        )

    return {
        "rescheduled": True,
        "appointment_id": resolved.id,
        # In the tenant's own clock, like every other time here:
        # Postgres returns UTC, and an agent that says "I've moved
        # your 17:00" to someone who booked 11:00 is telling them
        # about an appointment they do not recognise.
        "previous_scheduled_at": resolved.scheduled_at.astimezone(client.time_zone).isoformat(),
        "scheduled_at": slot.start.isoformat(),
        "calendar_entry_moved": resolved.calendar_event_id is not None,
    }
