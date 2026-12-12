"""cancel_appointment -- call off a booked site visit, for real.

Exists because the agent was already claiming to do this. On the
2026-12-08 test call a caller said "none of those work, can we drop all
this", and the agent replied "Of course, I've cancelled the viewing for
the condo in Round Rock." Nothing was cancelled -- there was no tool --
and three appointments stayed live on the agent's calendar. A caller who
believes they have cancelled and an agent who believes they have a
viewing is the worst possible end state, because neither finds out until
somebody is standing outside a house.
"""

from __future__ import annotations

import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from redis_client import get_redis_client
from tools._appointment_context import resolve_appointment
from tools._caller_verification import is_caller_verified, verification_required
from tools._calendar_context import CalendarNotConfiguredError, get_calendar_client
from tools._lead_context import ensure_contact_and_lead
from tools._tenant_settings import get_tenant_operational_settings

sys.path.append(str(Path(__file__).resolve().parent.parent.parent / "scheduling"))  # append, not insert(0) -- see _calendar_context.py


class CancelAppointmentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")  # PV-AI-05

    appointment_id: int | None = Field(
        None,
        ge=1,
        le=2**63 - 1,
        description=(
            "Which appointment to cancel. Omit it when the caller has only one booked -- "
            "the tool finds it. Supply it only after the tool has come back with "
            "needs_disambiguation and the caller has told you which of the listed visits "
            "they mean."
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


async def cancel_appointment(
    connection: asyncpg.Connection,
    args: CancelAppointmentArgs,
    *,
    tenant_id: str,
    call_id: str | None = None,
    caller_phone_number: str | None = None,
    lead_id: int | None = None,
) -> dict:
    if not caller_phone_number:
        raise ValueError("caller_phone_number is required to cancel an appointment")

    # PV-CALLER-01: caller ID is spoofable, so it never authorises this on
    # its own. Checked before the appointment lookup, so an unverified
    # caller can't even learn whether this number has a booking.
    if not await is_caller_verified(get_redis_client(), tenant_id, call_id, caller_phone_number):
        return verification_required("cancelled")

    contact_id, _ = await ensure_contact_and_lead(connection, tenant_id, caller_phone_number, lead_id)
    resolved = await resolve_appointment(connection, tenant_id, contact_id, args.appointment_id)
    tz = ZoneInfo((await get_tenant_operational_settings(connection, tenant_id)).time_zone)

    if isinstance(resolved, list):
        return {
            "cancelled": False,
            "needs_disambiguation": True,
            "appointments": [a.to_dict(tz) for a in resolved],
        }

    if not args.confirmed:
        return {
            "cancelled": False,
            "confirmation_required": True,
            "appointment_id": resolved.id,
            "scheduled_at": resolved.scheduled_at.astimezone(tz).isoformat(),
            "message": (
                "Nothing has been cancelled. Read this visit back to the caller and ask them to "
                "confirm; only if they clearly say yes, call cancel_appointment again with "
                "confirmed=true and this appointment_id."
            ),
        }

    # Calendar first, database second. The other order can leave a row
    # marked cancelled while the event is still in the diary, and the
    # agent drives out to a viewing the system believes is off. This way
    # a failure leaves the booking intact and the caller correctly told
    # it is still on.
    calendar_cleared = False
    if resolved.calendar_event_id:
        try:
            client = await get_calendar_client(connection, tenant_id)
            await client.cancel_event(resolved.calendar_event_id)
            calendar_cleared = True
        except CalendarNotConfiguredError:
            # No calendar connected: the booking is database-only
            # anyway, so cancelling the row is the whole job.
            calendar_cleared = True

    await connection.execute(
        "UPDATE appointments SET status = 'cancelled' WHERE id = $1 AND tenant_id = $2",
        resolved.id,
        tenant_id,
    )

    return {
        "cancelled": True,
        "appointment_id": resolved.id,
        "scheduled_at": resolved.scheduled_at.astimezone(tz).isoformat(),
        # False only for a booking made before migration 020, whose
        # event id was never recorded. The agent must say a person will
        # clear the diary entry rather than implying it is gone.
        "calendar_entry_cleared": calendar_cleared,
    }
