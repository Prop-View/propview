"""Finding the appointment a caller means.

Cancelling and rescheduling both start from the same question, and it is
not a question the caller can answer precisely: nobody says "cancel
appointment 235". They say "cancel my viewing", and the system has to
work out which one that is from who is on the phone.

Resolution is scoped to the caller's *contact*, not to a single lead
row, and limited to upcoming `scheduled` rows. A caller cannot cancel
somebody else's visit, and cannot cancel one that has already happened.

Contact rather than lead is load-bearing. `ensure_contact_and_lead`
creates a fresh lead whenever a tool runs without a lead_id threaded
through, so lead rows multiply across calls while the contact stays
fixed (it is upserted on the phone number). Keying on the lead would
mean a caller who booked yesterday and rings back today to cancel is
told they have nothing booked -- true of that lead row, and useless to
them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import asyncpg


class NoAppointmentError(ValueError):
    """The caller has nothing upcoming to change."""

    def __init__(self) -> None:
        super().__init__("No upcoming appointment found for this caller")


@dataclass(frozen=True)
class Appointment:
    id: int
    scheduled_at: datetime
    property_id: int | None
    calendar_event_id: str | None

    def to_dict(self, time_zone: ZoneInfo | None = None) -> dict:
        """`time_zone` is the tenant's. Postgres hands these back in UTC,
        and anything the agent reads aloud or compares must be in the
        agency's own clock -- otherwise a caller who booked 11:00 is
        told they have 17:00, which is both wrong and unrecognisable."""
        moment = self.scheduled_at.astimezone(time_zone) if time_zone else self.scheduled_at
        return {
            "appointment_id": self.id,
            "scheduled_at": moment.isoformat(),
            "property_id": self.property_id,
            # Surfaced so the agent can tell the caller plainly that the
            # diary entry needs a person, rather than implying the whole
            # thing is done. NULL only for rows predating migration 020.
            "calendar_entry_removable": self.calendar_event_id is not None,
        }


async def list_upcoming_appointments(
    connection: asyncpg.Connection, tenant_id: str, contact_id: int
) -> list[Appointment]:
    rows = await connection.fetch(
        """
        SELECT a.id, a.scheduled_at, a.property_id, a.calendar_event_id
          FROM appointments a
          JOIN leads l ON l.id = a.lead_id AND l.tenant_id = a.tenant_id
         WHERE a.tenant_id = $1 AND l.contact_id = $2
           AND a.status = 'scheduled' AND a.scheduled_at >= now()
         ORDER BY a.scheduled_at
        """,
        tenant_id,
        contact_id,
    )
    return [Appointment(**dict(row)) for row in rows]


async def resolve_appointment(
    connection: asyncpg.Connection,
    tenant_id: str,
    contact_id: int,
    appointment_id: int | None,
) -> Appointment | list[Appointment]:
    """One appointment, or the list to disambiguate against.

    Returning a list rather than guessing is deliberate. A caller with
    two visits booked who says "cancel it" has not said which, and
    picking the soonest would silently cancel the wrong one -- an error
    they would discover by turning up to a viewing that no longer
    exists. The agent asks instead.
    """
    upcoming = await list_upcoming_appointments(connection, tenant_id, contact_id)
    if not upcoming:
        raise NoAppointmentError()

    if appointment_id is not None:
        for appointment in upcoming:
            if appointment.id == appointment_id:
                return appointment
        # Naming an id that is not theirs is the same answer as naming
        # one that does not exist -- never a leak of another caller's row.
        raise NoAppointmentError()

    if len(upcoming) == 1:
        return upcoming[0]
    return upcoming
