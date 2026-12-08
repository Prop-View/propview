"""Per-weekday bookable hours (migration 018).

WeeklyHours is deliberately a pure structure, so everything here runs
without Google, a database, or a mock -- the slot arithmetic is the part
that decides what a caller is offered, and it should be verifiable on its
own.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from calendar_client import (  # noqa: E402
    WEEKDAY_KEYS,
    GoogleCalendarClient,
    TimeSlot,
    WeeklyHours,
)

CHICAGO = ZoneInfo("America/Chicago")

# 2026-12-07 is a Monday, which makes every date below readable as a weekday.
MONDAY = datetime(2026, 12, 7, 0, 0, tzinfo=CHICAGO)


def day(offset: int, hour: int = 0, minute: int = 0) -> datetime:
    return (MONDAY + timedelta(days=offset)).replace(hour=hour, minute=minute)


class TestWeekdayResolution:
    def test_weekday_keys_align_with_datetime_weekday(self):
        """WEEKDAY_KEYS is indexed by datetime.weekday(), so a drift here
        would silently shift every tenant's schedule by a day."""
        for offset, expected in enumerate(WEEKDAY_KEYS):
            assert WEEKDAY_KEYS[day(offset).weekday()] == expected

    def test_window_for_returns_that_days_hours(self):
        hours = WeeklyHours({**{k: None for k in WEEKDAY_KEYS}, "wed": (10, 14)})
        assert hours.window_for(day(2)) == (10, 14)  # Wednesday
        assert hours.window_for(day(1)) is None  # Tuesday

    def test_missing_key_is_closed_not_an_error(self):
        """A tenant may configure only the days they work, so an absent key
        must read as closed rather than raising."""
        hours = WeeklyHours({"mon": (9, 17)})
        assert hours.window_for(day(0)) == (9, 17)
        assert hours.window_for(day(5)) is None  # Saturday, never configured

    def test_uniform_reproduces_pre_018_behaviour(self):
        hours = WeeklyHours.uniform(9, 17)
        for offset in range(7):
            assert hours.window_for(day(offset)) == (9, 17)

    def test_has_any_open_day(self):
        assert WeeklyHours.uniform(9, 17).has_any_open_day
        assert not WeeklyHours({k: None for k in WEEKDAY_KEYS}).has_any_open_day


class TestFromConfig:
    def test_none_and_empty_return_none_so_caller_can_fall_back(self):
        """None means "not configured" and must stay distinguishable from
        "configured as closed every day", which is a real choice."""
        assert WeeklyHours.from_config(None) is None
        assert WeeklyHours.from_config({}) is None

    def test_parses_the_documented_shape(self):
        hours = WeeklyHours.from_config(
            {
                "mon": {"start": 9, "end": 17},
                "sat": {"start": 10, "end": 14},
                "sun": None,
            }
        )
        assert hours.window_for(day(0)) == (9, 17)
        assert hours.window_for(day(5)) == (10, 14)
        assert hours.window_for(day(6)) is None
        assert hours.window_for(day(1)) is None  # absent -> closed


class FakeBusyCalendar:
    """GoogleCalendarClient with the network removed.

    Subclassing rather than mocking the Google service object keeps the
    real find_open_slots arithmetic under test -- that is the logic worth
    verifying, and a mock of the transport would not exercise it.
    """

    def __init__(self, weekly_hours: WeeklyHours | None, busy: list[TimeSlot] | None = None):
        self.time_zone = CHICAGO
        self.business_hours = (9, 17)
        self.weekly_hours = weekly_hours or WeeklyHours.uniform(9, 17)
        self._busy = busy or []
        # These tests are about the weekday schedule, so neither policy is
        # in play here; migration 019's own behaviour is covered by
        # tests/test_buffer_and_notice.py.
        self.buffer_minutes = 0
        self.min_notice_minutes = 0

    normalize_datetime = GoogleCalendarClient.normalize_datetime

    def _list_busy_slots_sync(self, time_min, time_max):
        return self._busy


def make_client(weekly_hours=None, busy=None):
    """Binds the real find_open_slots onto the fake, so the method under
    test is the shipped one."""
    from calendar_client import GoogleCalendarClient

    fake = FakeBusyCalendar(weekly_hours, busy)
    fake.find_open_slots = GoogleCalendarClient.find_open_slots.__get__(fake)
    return fake


@pytest.mark.asyncio
class TestFindOpenSlotsRespectsWeekdays:
    async def test_closed_day_is_skipped_entirely(self):
        """The bug this feature exists to fix: a single business-hours pair
        offered Sunday 9am to anyone who asked."""
        hours = WeeklyHours({**{k: None for k in WEEKDAY_KEYS}, "mon": (9, 17)})
        client = make_client(hours)

        # Search starts Sunday; the only open day is the Monday after.
        slots = await client.find_open_slots(day(-1), day(2), duration_minutes=30, max_results=3)

        assert slots, "expected Monday slots"
        assert all(s.start.weekday() == 0 for s in slots)
        assert slots[0].start.hour == 9

    async def test_each_day_uses_its_own_window(self):
        hours = WeeklyHours({**{k: None for k in WEEKDAY_KEYS}, "sat": (10, 12)})
        client = make_client(hours)

        slots = await client.find_open_slots(day(5), day(6), duration_minutes=60, max_results=5)

        assert [s.start.hour for s in slots] == [10, 11]
        assert all(s.end.hour <= 12 for s in slots)

    async def test_slot_must_finish_inside_the_window(self):
        """A 60-minute visit cannot start at 11:30 against a 12:00 close."""
        hours = WeeklyHours({**{k: None for k in WEEKDAY_KEYS}, "sat": (10, 12)})
        client = make_client(hours)

        slots = await client.find_open_slots(day(5, 11, 30), day(6), duration_minutes=60, max_results=5)

        assert slots == []

    async def test_busy_blocks_still_subtract(self):
        hours = WeeklyHours({**{k: None for k in WEEKDAY_KEYS}, "mon": (9, 12)})
        busy = [TimeSlot(day(0, 9, 0), day(0, 10, 0))]
        client = make_client(hours, busy)

        slots = await client.find_open_slots(day(0), day(1), duration_minutes=60, max_results=5)

        assert [s.start.hour for s in slots] == [10, 11]

    async def test_all_days_closed_returns_empty_without_querying_google(self):
        """has_any_open_day short-circuits before the freebusy call. If the
        guard regressed this would still return [], so assert the call was
        never made rather than just the result."""
        hours = WeeklyHours({k: None for k in WEEKDAY_KEYS})
        client = make_client(hours)
        called = False

        def _tracking(*args, **kwargs):
            nonlocal called
            called = True
            return []

        client._list_busy_slots_sync = _tracking

        slots = await client.find_open_slots(day(0), day(7), max_results=3)

        assert slots == []
        assert not called, "freebusy was queried despite every day being closed"

    async def test_explicit_business_hours_argument_overrides_the_schedule(self):
        """The pre-018 call shape still works and still wins, for callers
        that want a specific range regardless of configuration."""
        hours = WeeklyHours({k: None for k in WEEKDAY_KEYS})  # everything closed
        client = make_client(hours)

        slots = await client.find_open_slots(
            day(0), day(1), duration_minutes=60, business_hours=(9, 11), max_results=5
        )

        assert [s.start.hour for s in slots] == [9, 10]
