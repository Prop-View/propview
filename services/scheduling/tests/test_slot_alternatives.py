"""Verdicts on a specifically-requested time, and the alternatives
offered when it cannot be had.

The ranking is the product decision under test: a caller who cannot have
Tuesday 2pm wants either a time near 2pm on Tuesday or 2pm on another
day, and three near-2pm-Tuesday offers bury the second kind.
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
# 2026-12-14 is a Monday, so the dates below read as weekdays.
MONDAY = datetime(2026, 12, 14, 0, 0, tzinfo=CHI)


def at(day_offset: int, hour: int, minute: int = 0) -> datetime:
    return MONDAY.replace(hour=hour, minute=minute) + timedelta(days=day_offset)


class Fake:
    """Real evaluate_slot/find_alternatives/find_open_slots, no network."""

    time_zone = CHI
    business_hours = (9, 17)

    def __init__(self, busy=None, buffer_minutes=0, min_notice_minutes=0, closed=()):
        self.weekly_hours = WeeklyHours(
            {
                key: (None if key in closed else (9, 17))
                for key in calendar_client.WEEKDAY_KEYS
            }
        )
        self._busy = busy or []
        self.buffer_minutes = buffer_minutes
        self.min_notice_minutes = min_notice_minutes

    normalize_datetime = GoogleCalendarClient.normalize_datetime
    find_open_slots = GoogleCalendarClient.find_open_slots
    evaluate_slot = GoogleCalendarClient.evaluate_slot
    find_alternatives = GoogleCalendarClient.find_alternatives

    def _list_busy_slots_sync(self, time_min, time_max):
        return [b for b in self._busy if b.end > time_min and b.start < time_max]


@pytest.fixture
def frozen_now(monkeypatch):
    def _freeze(moment: datetime):
        monkeypatch.setattr(calendar_client, "now_utc", lambda: moment.astimezone(timezone.utc))

    return _freeze


@pytest.mark.asyncio
class TestVerdict:
    async def test_a_free_time_is_available_with_no_reason(self, frozen_now):
        frozen_now(at(0, 8))
        verdict = await Fake().evaluate_slot(at(0, 14))

        assert verdict.available is True
        assert verdict.reason is None

    async def test_a_taken_time_reads_as_booked(self, frozen_now):
        frozen_now(at(0, 8))
        client = Fake(busy=[TimeSlot(at(0, 14), at(0, 15))])

        verdict = await client.evaluate_slot(at(0, 14))

        assert (verdict.available, verdict.reason) == (False, "already_booked")

    async def test_a_time_outside_the_days_window_is_not_merely_booked(self, frozen_now):
        """'We close at five' and 'someone else has it' are different
        sentences, and the agent picks between them on this field."""
        frozen_now(at(0, 8))

        verdict = await Fake().evaluate_slot(at(0, 19))

        assert (verdict.available, verdict.reason) == (False, "outside_hours")

    async def test_a_slot_that_would_run_past_closing_is_outside_hours(self, frozen_now):
        frozen_now(at(0, 8))

        verdict = await Fake().evaluate_slot(at(0, 16, 45), duration_minutes=30)

        assert verdict.reason == "outside_hours"

    async def test_a_closed_weekday_says_so(self, frozen_now):
        frozen_now(at(0, 8))
        client = Fake(closed={"tue"})

        verdict = await client.evaluate_slot(at(1, 14))

        assert (verdict.available, verdict.reason) == (False, "closed_that_day")

    async def test_inside_the_notice_window_is_too_soon_not_booked(self, frozen_now):
        frozen_now(at(0, 13))
        client = Fake(min_notice_minutes=120)

        verdict = await client.evaluate_slot(at(0, 14))

        assert (verdict.available, verdict.reason) == (False, "too_soon")

    async def test_a_past_time_is_distinguished_from_too_soon(self, frozen_now):
        """A caller who says "two o'clock" at 3pm meant tomorrow. That is
        a different repair from "I need more notice"."""
        frozen_now(at(0, 15))
        client = Fake(min_notice_minutes=120)

        verdict = await client.evaluate_slot(at(0, 14))

        assert verdict.reason == "in_the_past"

    async def test_the_buffer_applies_to_a_named_time_too(self, frozen_now):
        """Asking for 12:00 when an event ends at 12:00 is the same
        defect the buffer exists for -- it must not be waved through
        just because the caller named the time."""
        frozen_now(at(0, 8))
        client = Fake(busy=[TimeSlot(at(0, 11), at(0, 12))], buffer_minutes=30)

        verdict = await client.evaluate_slot(at(0, 12))

        assert (verdict.available, verdict.reason) == (False, "already_booked")


@pytest.mark.asyncio
class TestAlternatives:
    async def test_nearest_same_day_comes_first(self, frozen_now):
        frozen_now(at(0, 8))
        client = Fake(busy=[TimeSlot(at(0, 14), at(0, 14, 30))])

        alternatives = await client.find_alternatives(at(0, 14), max_results=3)

        assert alternatives[0].start in (at(0, 13, 30), at(0, 14, 30))
        assert abs(alternatives[0].start - at(0, 14)) <= timedelta(minutes=30)

    async def test_same_clock_time_on_a_later_day_is_offered_too(self, frozen_now):
        """Not three consecutive half-hours around the requested time --
        a caller whose Tuesday is the problem needs another day."""
        frozen_now(at(0, 8))
        client = Fake(busy=[TimeSlot(at(0, 14), at(0, 14, 30))])

        alternatives = await client.find_alternatives(at(0, 14), max_results=3)

        later = [s for s in alternatives if s.start.date() > at(0, 14).date()]
        assert later, f"no later-day option in {[s.start.isoformat() for s in alternatives]}"
        assert later[0].start == at(1, 14)

    async def test_same_day_alternatives_are_capped(self, frozen_now):
        frozen_now(at(0, 8))

        alternatives = await Fake().find_alternatives(at(0, 14), max_results=3)

        same_day = [s for s in alternatives if s.start.date() == at(0, 14).date()]
        assert len(same_day) <= calendar_client.MAX_SAME_DAY_ALTERNATIVES

    async def test_a_fully_booked_day_falls_through_to_other_days(self, frozen_now):
        frozen_now(at(0, 8))
        client = Fake(busy=[TimeSlot(at(0, 0), at(0, 23, 59))])

        alternatives = await client.find_alternatives(at(0, 14), max_results=3)

        assert alternatives
        assert all(s.start.date() > at(0, 14).date() for s in alternatives)

    async def test_the_requested_slot_is_never_offered_back(self, frozen_now):
        """It is only called when that time cannot be had; echoing it
        would have the agent offer what it just declined."""
        frozen_now(at(0, 8))

        alternatives = await Fake().find_alternatives(at(0, 14), max_results=3)

        assert all(s.start != at(0, 14) for s in alternatives)

    async def test_alternatives_respect_the_notice_floor(self, frozen_now):
        frozen_now(at(0, 13))
        client = Fake(min_notice_minutes=120)

        alternatives = await client.find_alternatives(at(0, 13, 30), max_results=3)

        assert all(s.start >= at(0, 15) for s in alternatives), [
            s.start.isoformat() for s in alternatives
        ]

    async def test_offers_do_not_pile_onto_one_day(self, frozen_now):
        """Found by printing real output, not by a failing assertion: the
        first version answered a full day with 'Wed 2pm, Thu 2pm, Tue 9am'
        -- two of three offers spent on the same kind of option, with the
        soonest buried. One per day keeps three offers worth three
        choices."""
        frozen_now(at(0, 8))
        client = Fake(busy=[TimeSlot(at(0, 0), at(0, 23, 59))])

        alternatives = await client.find_alternatives(at(0, 14), max_results=3)
        days = [s.start.date() for s in alternatives]

        assert len(set(days)) == len(days), [s.start.isoformat() for s in alternatives]

    async def test_at_most_one_same_clock_time_offer(self, frozen_now):
        frozen_now(at(0, 8))
        client = Fake(busy=[TimeSlot(at(0, 0), at(0, 23, 59))])

        alternatives = await client.find_alternatives(at(0, 14), max_results=3)
        at_two = [s for s in alternatives if (s.start.hour, s.start.minute) == (14, 0)]

        assert len(at_two) <= calendar_client.MAX_SAME_TIME_ALTERNATIVES

    async def test_a_closed_day_is_skipped_when_ranking(self, frozen_now):
        frozen_now(at(0, 8))
        client = Fake(closed={"tue"}, busy=[TimeSlot(at(0, 0), at(0, 23, 59))])

        alternatives = await client.find_alternatives(at(0, 14), max_results=3)

        assert all(s.start.weekday() != 1 for s in alternatives)
