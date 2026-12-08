"""
Shared helper for check_calendar_slots and book_site_visit: builds a
GoogleCalendarClient from a tenant's stored (encrypted) credentials.
Factored out so both tools fail the same clear way when a tenant hasn't
configured calendar integration yet, rather than each reimplementing the
lookup + decrypt + "what if it's missing" handling.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import asyncpg

from tools._tenant_settings import get_tenant_operational_settings

# append, not insert(0, ...): both admin-api and tool-router have their
# own main.py/db.py -- inserting these at the front of sys.path would let
# admin-api's same-named modules shadow tool-router's own on any
# not-yet-cached import elsewhere in the process. Append only adds a
# fallback location, never overrides an already-resolvable local import.
sys.path.append(str(Path(__file__).resolve().parent.parent.parent / "admin-api"))
from crypto import decrypt  # noqa: E402

sys.path.append(str(Path(__file__).resolve().parent.parent.parent / "scheduling"))
from calendar_client import GoogleCalendarClient, WeeklyHours  # noqa: E402


class CalendarNotConfiguredError(ValueError):
    def __init__(self, tenant_id: str):
        super().__init__(f"No calendar integration configured for tenant {tenant_id!r}")


async def get_calendar_client(connection: asyncpg.Connection, tenant_id: str) -> GoogleCalendarClient:
    row = await connection.fetchrow(
        "SELECT calendar_provider, encrypted_calendar_credentials FROM tenant_settings WHERE tenant_id = $1",
        tenant_id,
    )
    if row is None or row["encrypted_calendar_credentials"] is None:
        raise CalendarNotConfiguredError(tenant_id)

    # Only Google Calendar is implemented -- the plan names Cal.com as an
    # alternative but doesn't require both for MVP; a tenant configured
    # with a different provider string gets the same clear error rather
    # than silently being treated as Google.
    # 'google_calendar', not 'google' -- this must match exactly what the
    # writers store, and both of them store 'google_calendar':
    # admin-api/calendar_oauth.py's callback and the manual
    # PUT /admin/tenants/{id}/calendar-credentials endpoint. This check
    # read "google" until 2026-12-08, so a tenant that genuinely completed
    # the OAuth flow was still rejected here -- and because this raises
    # CalendarNotConfiguredError (a ValueError -> 422), the failure was
    # indistinguishable from "no calendar connected at all". Nothing caught
    # it because tests/test_booking.py's fixture inserted 'google' too,
    # agreeing with this bug rather than with the real writers.
    if row["calendar_provider"] != "google_calendar":
        raise CalendarNotConfiguredError(tenant_id)

    credentials_dict = json.loads(decrypt(row["encrypted_calendar_credentials"]))
    settings = await get_tenant_operational_settings(connection, tenant_id)
    return GoogleCalendarClient(
        credentials_dict,
        time_zone=settings.time_zone,
        business_hours=settings.business_hours,
        weekly_hours=WeeklyHours.from_config(settings.booking_hours),
        # Only override the client's defaults when the tenant actually set
        # a value. Passing None through would be read as zero and silently
        # disable both, which is the opposite of "not configured".
        **(
            {"buffer_minutes": settings.booking_buffer_minutes}
            if settings.booking_buffer_minutes is not None
            else {}
        ),
        **(
            {"min_notice_minutes": settings.booking_min_notice_minutes}
            if settings.booking_min_notice_minutes is not None
            else {}
        ),
    )
