"""Travel buffer and minimum booking notice (migration 019).

Both exist because find_open_slots was returning slots a real agent could
not honour: one back-to-back with an existing showing across town, and one
twenty minutes from now. Pure arithmetic, so no Google and no mock.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import calendar_client  # noqa: E402
from calendar_client import (  # noqa: E402
    DEFAULT_BUFFER_MINUTES,
    DEFAULT_MIN_NOTICE_MINUTES,
    GoogleCalendarClient,
    TimeSlot,
    WeeklyHours,
)

CHI = ZoneInfo("America/Chicago")
# A Monday, well inside a 9-17 window.
MONDAY = datetime(2026, 12, 14, 0, 0, tzinfo=CHI)


def at(hour: int, minute: int = 0) -> datetime:
    return MONDAY.replace(hour=hour, minute=minute)


class Fake:
    """Real find_open_slots, no network. Subclassing rather than mocking
    keeps the shipped arithmetic under test."""

    time_zone = CHI
    business_hours = (9, 17)

    def __init__(self, busy=None, buffer_minutes=0, min_notice_minutes=0):
        self.weekly_hours = WeeklyHours.from_config({"mon": {"start": 9, "end": 17}})
        self._busy = busy or []
        self.buffer_minutes = buffer_minutes
        self.min_notice_minutes = min_notice_minutes
        self.requested_window: tuple[datetime, datetime] | None = None

    # Mirrors the real method: a naive value takes the tenant zone, an
    # aware one is converted into it. A stub that merely passed aware
    # values through left the notice floor in UTC, and the window walk
    # then read 17:00Z as 'past close'.
    normalize_datetime = GoogleCalendarClient.normalize_datetime

    def _list_busy_slots_sync(self, time_min, time_max):
        self.requested_window = (time_min, time_max)
        return self._busy

    find_open_slots = GoogleCalendarClient.find_open_slots


@pytest.fixture
def frozen_now(monkeypatch):
    """Pin now_utc so notice-floor assertions are deterministic. Set well
    before the window so the floor, not the clock, decides the result."""

    def _freeze(moment: datetime):
        monkeypatch.setattr(calendar_client, "now_utc", lambda: moment.astimezone(timezone.utc))

    return _freeze


@pytest.mark.asyncio
class TestTravelBuffer:
    async def test_slot_cannot_butt_against_an_existing_commitment(self):
        """The actual defect: freebusy calls 12:00 free when an event ends
        at 12:00, but the agent is still across town."""
        busy = [TimeSlot(at(11), at(12))]
        client = Fake(busy=busy, buffer_minutes=30)

        slots = await client.find_open_slots(at(9), at(17), duration_minutes=30, max_results=20)
        starts = [s.start.strftime("%H:%M") for s in slots]

        assert "12:00" not in starts, "offered a slot with no travel time after an event"
        assert "10:30" not in starts, "offered a slot running right up to an event"
        assert "12:30" in starts
        assert "10:00" in starts

    async def test_zero_buffer_allows_back_to_back(self):
        """0 is a real choice, not 'unset' -- an agent may want it."""
        busy = [TimeSlot(at(11), at(12))]
        client = Fake(busy=busy, buffer_minutes=0)

        starts = [
            s.start.strftime("%H:%M")
            for s in await client.find_open_slots(at(9), at(17), duration_minutes=30, max_results=20)
        ]

        assert "12:00" in starts
        assert "10:30" in starts

    async def test_freebusy_window_is_widened_by_the_buffer(self):
        """An event ending just before the search window still eats the
        first slot, and Google would not report it unless asked for."""
        client = Fake(buffer_minutes=30)

        await client.find_open_slots(at(9), at(17), duration_minutes=30, max_results=1)

        requested_min, requested_max = client.requested_window
        assert requested_min == at(9) - timedelta(minutes=30)
        assert requested_max == at(17) + timedelta(minutes=30)


@pytest.mark.asyncio
class TestMinimumNotice:
    async def test_slots_inside_the_notice_window_are_not_offered(self, frozen_now):
        frozen_now(at(9))  # 9am Monday; 120-minute floor -> nothing before 11:00
        client = Fake(min_notice_minutes=120)

        slots = await client.find_open_slots(at(9), at(17), duration_minutes=30, max_results=20)

        assert slots, "expected slots later in the day"
        assert min(s.start for s in slots) >= at(11)

    async def test_zero_notice_offers_immediately(self, frozen_now):
        frozen_now(at(9))
        client = Fake(min_notice_minutes=0)

        slots = await client.find_open_slots(at(9), at(17), duration_minutes=30, max_results=3)

        assert slots[0].start == at(9)

    async def test_explicit_override_beats_the_configured_floor(self, frozen_now):
        """book_site_visit passes 0 to re-check an already-offered slot."""
        frozen_now(at(9))
        client = Fake(min_notice_minutes=120)

        slots = await client.find_open_slots(
            at(9), at(10), duration_minutes=30, max_results=5, min_notice_minutes=0
        )

        assert slots[0].start == at(9)

    async def test_floor_past_the_window_returns_empty_without_querying_google(self, frozen_now):
        """A floor that swallows the whole search range should answer
        immediately, not walk the window."""
        frozen_now(at(16, 30))
        client = Fake(min_notice_minutes=120)

        slots = await client.find_open_slots(at(16, 30), at(17), duration_minutes=30)

        assert slots == []
        assert client.requested_window is None, "queried freebusy despite an empty range"


    async def test_floor_lands_on_a_clean_slot_boundary(self, frozen_now):
        """Found live: "now + 2h" is 10:48:33, and the first candidate
        started exactly there. A caller cannot act on an offer of
        10:48:33, so the floor rounds up onto the slot grid."""
        frozen_now(at(10, 18).replace(second=33, microsecond=223618))
        client = Fake(min_notice_minutes=30)

        slots = await client.find_open_slots(at(9), at(17), duration_minutes=30, max_results=1)

        assert slots[0].start == at(11), slots[0].start.isoformat()

    async def test_rounding_uses_the_requested_duration_as_the_grid(self, frozen_now):
        frozen_now(at(10, 5))
        client = Fake(min_notice_minutes=0)

        slots = await client.find_open_slots(
            at(10, 5), at(17), duration_minutes=15, max_results=1, min_notice_minutes=1
        )

        assert slots[0].start == at(10, 15)


def test_defaults_match_the_agreed_policy():
    """30-minute travel buffer, 2-hour notice -- the values decided when
    this was planned. A silent change to either alters what every tenant
    without explicit settings is offered."""
    assert DEFAULT_BUFFER_MINUTES == 30
    assert DEFAULT_MIN_NOTICE_MINUTES == 120


