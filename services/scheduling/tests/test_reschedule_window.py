"""Excluding an appointment from the availability check that moves it.

Without this a caller cannot move a visit to a time near the one they
already have: their own event is still in the diary, the travel buffer
extends either side of it, and the system refuses the new time on the
grounds that it is busy -- with the very booking being moved.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import calendar_client  # noqa: E402
from calendar_client import GoogleCalendarClient, TimeSlot, WeeklyHours  # noqa: E402

CHI = ZoneInfo("America/Chicago")
MONDAY = datetime(2026, 12, 14, 0, 0, tzinfo=CHI)


def at(hour: int, minute: int = 0) -> datetime:
    return MONDAY.replace(hour=hour, minute=minute)


class Fake:
    time_zone = CHI
    business_hours = (9, 17)

    def __init__(self, busy=None, buffer_minutes=30):
        self.weekly_hours = WeeklyHours.uniform(9, 17)
        self._busy = busy or []
        self.buffer_minutes = buffer_minutes
        self.min_notice_minutes = 0

    normalize_datetime = GoogleCalendarClient.normalize_datetime
    find_open_slots = GoogleCalendarClient.find_open_slots

    def _list_busy_slots_sync(self, time_min, time_max):
        return [b for b in self._busy if b.end > time_min and b.start < time_max]


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    monkeypatch.setattr(calendar_client, "now_utc", lambda: at(8).astimezone(timezone.utc))


@pytest.mark.asyncio
async def test_the_appointment_being_moved_blocks_its_own_new_time():
    """The defect, stated as it would be heard: "can we push my 11:30
    back to 12?" refused, because 11:30 is busy."""
    existing = TimeSlot(at(11, 30), at(12))
    client = Fake(busy=[existing])

    blocked = await client.find_open_slots(at(12), at(12) + timedelta(seconds=1), duration_minutes=30, max_results=5)
    assert not blocked, "precondition: the buffer around 11:30 should hide 12:00"

    allowed = await client.find_open_slots(
        at(12), at(12) + timedelta(seconds=1), duration_minutes=30, max_results=5, ignore_busy_within=existing
    )
    assert allowed and allowed[0].start == at(12)


@pytest.mark.asyncio
async def test_other_commitments_are_still_respected():
    """The exclusion must be narrow. A window that swallowed a real
    meeting would let a reschedule double-book the agent."""
    mine = TimeSlot(at(11, 30), at(12))
    someone_else = TimeSlot(at(14), at(15))
    client = Fake(busy=[mine, someone_else])

    slots = await client.find_open_slots(
        at(14), at(14) + timedelta(seconds=1), duration_minutes=30, max_results=5, ignore_busy_within=mine
    )

    assert slots == []


@pytest.mark.asyncio
async def test_a_block_merely_overlapping_the_window_is_not_dropped():
    """Containment, not overlap. A longer event that happens to start
    inside the appointment's window is somebody else's commitment."""
    mine = TimeSlot(at(11, 30), at(12))
    overlapping = TimeSlot(at(11, 45), at(13))
    client = Fake(busy=[overlapping], buffer_minutes=0)

    slots = await client.find_open_slots(
        at(12), at(12) + timedelta(seconds=1), duration_minutes=30, max_results=5, ignore_busy_within=mine
    )

    assert slots == []


@pytest.mark.asyncio
async def test_no_exclusion_leaves_behaviour_unchanged():
    client = Fake(busy=[TimeSlot(at(11), at(12))])

    with_none = await client.find_open_slots(
        at(9), at(17), duration_minutes=30, max_results=20, ignore_busy_within=None
    )
    plain = await client.find_open_slots(at(9), at(17), duration_minutes=30, max_results=20)

    assert [s.start for s in with_none] == [s.start for s in plain]
