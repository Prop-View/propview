"""Put real events on the connected Google Calendar, so a test call can
exercise the half of the booking logic an empty calendar cannot.

A clear calendar makes every requested time available, so a scripted
call against one only ever proves the happy path -- `already_booked` and
the travel buffer never fire, and neither does the alternatives ranking
they feed. This seeds a believable working day and removes it again
afterwards.

Lives in tool-router rather than scheduling on purpose: it needs that
service's own `db.py` and `tools/_calendar_context.py`, so it runs with
no cross-service sys.path juggling and cannot repeat the module-shadowing
bug CLAUDE.md s16 records.

    python seed_test_calendar.py --tenant-id default              # tomorrow
    python seed_test_calendar.py --days-ahead 2                   # a specific day
    python seed_test_calendar.py --clean                          # remove them again

Every event it writes is titled with MARKER, and --clean deletes exactly
those -- it will not touch a real appointment that happens to share a
time slot.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.append(str(Path(__file__).resolve().parent.parent / "scheduling"))

from dotenv import load_dotenv  # noqa: E402

# Same reason main.py calls it: run directly, nothing else populates
# DATABASE_URL/ENCRYPTION_KEY, and asyncpg then falls back to the OS
# username and fails with a misleading password error.
load_dotenv(Path(__file__).resolve().parent / ".env")

from calendar_client import TimeSlot  # noqa: E402
from db import tenant_connection  # noqa: E402
from tools._calendar_context import get_calendar_client  # noqa: E402

MARKER = "[PropView test]"

# A plausible working day rather than a wall of busy: leaves real gaps
# for the agent to offer, and puts a commitment immediately after 14:00
# so a caller asking for "2 o'clock" is genuinely refused.
DEFAULT_BLOCKS = [
    ((10, 0), (11, 0), "Listing appointment"),
    ((14, 0), (15, 0), "Showing on Oak Street"),
    ((16, 0), (16, 30), "Vendor call"),
]


async def _client(tenant_id: str):
    async with tenant_connection(tenant_id) as conn:
        return await get_calendar_client(conn, tenant_id)


def _target_day(client, days_ahead: int) -> datetime:
    day = datetime.now(client.time_zone).replace(hour=0, minute=0, second=0, microsecond=0)
    return day + timedelta(days=days_ahead)


async def seed(tenant_id: str, days_ahead: int) -> None:
    client = await _client(tenant_id)
    day = _target_day(client, days_ahead)
    print(f"{day.date()} ({day.strftime('%A')}), {client.time_zone}")

    window = client.weekly_hours.window_for(day)
    if window is None:
        print("  that weekday is closed for bookings -- nothing to seed against.")
        return

    for (sh, sm), (eh, em), title in DEFAULT_BLOCKS:
        slot = TimeSlot(day.replace(hour=sh, minute=sm), day.replace(hour=eh, minute=em))
        event_id = await client.book_event(slot, f"{MARKER} {title}", "Seeded for a test call.")
        print(f"  {slot.start:%H:%M}-{slot.end:%H:%M}  {title}  ({event_id})")

    print(f"\n  bookable window that day: {window[0]}:00-{window[1]}:00")
    print(f"  travel buffer: {client.buffer_minutes}m -- so 09:30, 13:30 and 15:00 are gone too")
    print("\nRemove with: python seed_test_calendar.py --clean" + (f" --days-ahead {days_ahead}" if days_ahead != 1 else ""))


async def clean(tenant_id: str, days_ahead: int) -> None:
    client = await _client(tenant_id)
    day = _target_day(client, days_ahead)

    def _list_and_delete() -> list[str]:
        events = (
            client._service.events()
            .list(
                calendarId="primary",
                timeMin=day.isoformat(),
                timeMax=(day + timedelta(days=1)).isoformat(),
                singleEvents=True,
            )
            .execute()
            .get("items", [])
        )
        removed = []
        for event in events:
            # Title match, not time match: deleting by slot would remove a
            # real appointment that happens to sit in the same hour.
            if event.get("summary", "").startswith(MARKER):
                client._service.events().delete(calendarId="primary", eventId=event["id"]).execute()
                removed.append(event.get("summary", event["id"]))
        return removed

    removed = await asyncio.to_thread(_list_and_delete)
    print(f"{day.date()}: removed {len(removed)} seeded event(s)")
    for summary in removed:
        print("  ", summary)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", default=os.environ.get("TENANT_ID", "default"))
    parser.add_argument("--days-ahead", type=int, default=1)
    parser.add_argument("--clean", action="store_true", help="Delete seeded events instead of creating them.")
    args = parser.parse_args()

    asyncio.run(clean(args.tenant_id, args.days_ahead) if args.clean else seed(args.tenant_id, args.days_ahead))


if __name__ == "__main__":
    main()
