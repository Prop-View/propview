"""
PROP-403: Google Calendar integration -- availability lookup + booking.

Credentials come from tenant_settings.encrypted_calendar_credentials
(../admin-api/crypto.py, PROP-407) -- a JSON blob shaped
{"refresh_token": ..., "client_id": ..., "client_secret": ...} that
../admin-api/main.py's PUT /admin/tenants/{id}/calendar-credentials
already accepts and stores encrypted. This module is the consumer of
that credential, not a second place credentials get stored.

The Google API client (`googleapiclient`) is synchronous -- every call
here runs it in a thread via `asyncio.to_thread` so it never blocks the
orchestrator's event loop, matching the rest of this codebase's
async-first style.

**Not live-verified**: no real Google Cloud OAuth client/consent flow has
been run against this (same category of gap as PROP-101/102's Twilio/GCP
credentials -- needs a real account, not something obtainable in this
environment). Unit-tested against a mocked `googleapiclient` service
object instead (tests/test_calendar_client.py), which verifies the
request shapes and slot-computation logic are correct, but not that
Google's actual API accepts them as-is.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

DEFAULT_BUSINESS_HOURS = (9, 17)  # 9am-5pm, tenant-local time (see book_appointment's tz note)
DEFAULT_SLOT_MINUTES = 30
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"

# Travel time held either side of an existing commitment. Google's
# freebusy reports 12:00 as free when an event ends at 12:00, but the
# agent is still across town; without this the system offers slots it
# cannot honour. Per-tenant via tenant_settings.booking_buffer_minutes.
DEFAULT_BUFFER_MINUTES = 30

# How far ahead the earliest offerable slot must be. Stops a caller
# taking a slot twenty minutes out that the agent finds out about when
# their phone buzzes. Per-tenant via booking_min_notice_minutes.
DEFAULT_MIN_NOTICE_MINUTES = 120

# Monday-first, matching datetime.weekday() (Monday == 0).
WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass
class TimeSlot:
    start: datetime
    end: datetime

    def to_dict(self) -> dict:
        return {"start": self.start.isoformat(), "end": self.end.isoformat()}


@dataclass(frozen=True)
class WeeklyHours:
    """Bookable window per weekday, in the tenant's own time zone.

    `days` maps a WEEKDAY_KEYS entry to an (start_hour, end_hour) pair, or
    to None for a day the agent does not take visits. A key that is absent
    is closed as well, so a tenant can configure only the days they work.

    Deliberately one window per day -- see 018_booking_hours.sql for why
    split shifts are out of scope and what adding them would cost.
    """

    days: dict[str, tuple[int, int] | None]

    @classmethod
    def uniform(cls, start_hour: int, end_hour: int) -> "WeeklyHours":
        """The pre-018 behaviour: the same window every day, Sunday included.
        This is what a tenant with no booking_hours configured still gets."""
        return cls({key: (start_hour, end_hour) for key in WEEKDAY_KEYS})

    @classmethod
    def from_config(cls, config: dict | None) -> "WeeklyHours | None":
        """Builds from tenant_settings.booking_hours. None in, None out, so
        the caller can tell "not configured" from "configured as closed"."""
        if not config:
            return None
        days: dict[str, tuple[int, int] | None] = {}
        for key in WEEKDAY_KEYS:
            window = config.get(key)
            if not window:
                days[key] = None
                continue
            days[key] = (int(window["start"]), int(window["end"]))
        return cls(days)

    def window_for(self, moment: datetime) -> tuple[int, int] | None:
        """The (start, end) hours bookable on this datetime's weekday, or
        None if the agent is closed that day."""
        return self.days.get(WEEKDAY_KEYS[moment.weekday()])

    @property
    def has_any_open_day(self) -> bool:
        """False means every day is closed -- a search would otherwise walk
        the entire window one day at a time and return nothing."""
        return any(window is not None for window in self.days.values())


class GoogleCalendarClient:
    def __init__(
        self,
        credentials_dict: dict,
        calendar_id: str = "primary",
        time_zone: str = "UTC",
        business_hours: tuple[int, int] = DEFAULT_BUSINESS_HOURS,
        weekly_hours: "WeeklyHours | None" = None,
        buffer_minutes: int = DEFAULT_BUFFER_MINUTES,
        min_notice_minutes: int = DEFAULT_MIN_NOTICE_MINUTES,
    ):
        """`credentials_dict` -- the decrypted JSON blob from
        tenant_settings (see module docstring). Missing required keys
        raises KeyError immediately rather than failing confusingly on
        the first real API call."""
        self._creds = Credentials(
            token=None,
            refresh_token=credentials_dict["refresh_token"],
            client_id=credentials_dict["client_id"],
            client_secret=credentials_dict["client_secret"],
            token_uri=GOOGLE_TOKEN_URI,
        )
        self._calendar_id = calendar_id
        self.time_zone = ZoneInfo(time_zone)
        self.business_hours = business_hours
        # weekly_hours wins when present; otherwise the flat pair is
        # expanded to every day, which is exactly the pre-018 behaviour.
        # Resolved once here so find_open_slots never has to care which
        # of the two a tenant actually configured.
        self.weekly_hours = weekly_hours or WeeklyHours.uniform(*business_hours)
        self.buffer_minutes = max(0, buffer_minutes)
        self.min_notice_minutes = max(0, min_notice_minutes)
        self._service = build("calendar", "v3", credentials=self._creds, cache_discovery=False)

    def normalize_datetime(self, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=self.time_zone)
        return value.astimezone(self.time_zone)

    def _list_busy_slots_sync(self, time_min: datetime, time_max: datetime) -> list[TimeSlot]:
        body = {"timeMin": time_min.isoformat(), "timeMax": time_max.isoformat(), "items": [{"id": self._calendar_id}]}
        result = self._service.freebusy().query(body=body).execute()
        busy = result["calendars"][self._calendar_id]["busy"]
        # Normalized on the way in, exactly like time_min/time_max in
        # find_open_slots: an ISO string without an offset parses to a naive
        # datetime, and comparing it against the aware cursor raises
        # "can't compare offset-naive and offset-aware datetimes".
        return [
            TimeSlot(
                self.normalize_datetime(_parse_google_datetime(b["start"])),
                self.normalize_datetime(_parse_google_datetime(b["end"])),
            )
            for b in busy
        ]

    async def find_open_slots(
        self,
        time_min: datetime,
        time_max: datetime,
        duration_minutes: int = DEFAULT_SLOT_MINUTES,
        business_hours: tuple[int, int] | None = None,
        max_results: int = 3,
        min_notice_minutes: int | None = None,
    ) -> list[TimeSlot]:
        """Candidate slots at `duration_minutes` granularity within the
        tenant's bookable hours, minus whatever Google's freebusy API
        reports as busy. Returns at most `max_results` -- the plan's demo
        scenario wants "the next 3 available slots," not an exhaustive list.

        `business_hours` overrides the configured schedule with one flat
        window applied to every day; it exists for callers that want to
        search a specific range regardless of configuration (and for the
        pre-018 call shape). Normal use leaves it None and gets the
        tenant's per-weekday schedule.

        `min_notice_minutes` overrides the configured notice floor. Pass 0
        to check a specific slot that was already offered -- re-applying
        the floor there would reject a slot that was legitimately offered
        moments earlier and merely drifted inside the window while the
        caller was talking (see tools/book_site_visit.py).
        """
        time_min = self.normalize_datetime(time_min)
        time_max = self.normalize_datetime(time_max)

        # Nothing before now + notice is offerable, so start the search
        # there rather than generating slots only to filter them out.
        notice = self.min_notice_minutes if min_notice_minutes is None else max(0, min_notice_minutes)
        if notice:
            # Add in UTC, then convert: adding to a zone-aware local time
            # is wall-clock arithmetic and would be an hour out across a DST
            # boundary.
            earliest = self.normalize_datetime(now_utc() + timedelta(minutes=notice))
            if earliest > time_min:
                time_min = earliest
                # The floor lands at an arbitrary instant ("now + 2h" is
                # 10:48:33), and the loop below starts the first candidate
                # exactly there. Offering a caller 10:48:33 is not an
                # offer anyone can act on -- round up onto a clean slot
                # boundary first.
                time_min = _round_up_to_slot(time_min, duration_minutes)
        if time_min >= time_max:
            return []
        schedule = WeeklyHours.uniform(*business_hours) if business_hours else self.weekly_hours

        # A tenant whose every day is closed would otherwise send the loop
        # below walking the whole window one day at a time to return [].
        # Same answer, no Google round trip and no wasted iterations.
        if not schedule.has_any_open_day:
            return []

        # Widen the freebusy window by the buffer as well: an event ending
        # shortly BEFORE time_min still eats into the first bookable slot,
        # and Google would not have reported it otherwise.
        buffer = timedelta(minutes=self.buffer_minutes)
        busy = await asyncio.to_thread(
            self._list_busy_slots_sync, time_min - buffer, time_max + buffer
        )
        if buffer:
            # Travel time: a slot may not touch either side of a real
            # commitment. Inflating the busy blocks keeps the overlap test
            # below a plain interval comparison rather than three cases.
            busy = [TimeSlot(b.start - buffer, b.end + buffer) for b in busy]

        open_slots: list[TimeSlot] = []
        cursor = time_min
        duration = timedelta(minutes=duration_minutes)

        def next_day_start(moment: datetime) -> datetime:
            """Midnight tomorrow. The loop re-resolves the window from
            there, because tomorrow may open at a different hour -- or not
            at all -- which is the whole point of a per-weekday schedule."""
            return (moment + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)

        while cursor < time_max and len(open_slots) < max_results:
            window = schedule.window_for(cursor)
            if window is None:  # closed this weekday
                cursor = next_day_start(cursor)
                continue
            start_hour, end_hour = window

            if cursor.hour < start_hour:
                cursor = cursor.replace(hour=start_hour, minute=0, second=0, microsecond=0)
                continue
            if cursor.hour >= end_hour:
                cursor = next_day_start(cursor)
                continue

            candidate = TimeSlot(cursor, cursor + duration)
            # A slot must finish inside the same day's window, so a 30-minute
            # visit cannot start at 16:45 against a 17:00 close.
            if candidate.end.hour > end_hour or (candidate.end.hour == end_hour and candidate.end.minute > 0):
                cursor = next_day_start(cursor)
                continue

            overlaps = any(candidate.start < b.end and candidate.end > b.start for b in busy)
            if not overlaps:
                open_slots.append(candidate)
            cursor += duration

        return open_slots

    def _book_event_sync(self, slot: TimeSlot, summary: str, description: str) -> str:
        event = {
            "summary": summary,
            "description": description,
            "start": {"dateTime": slot.start.isoformat()},
            "end": {"dateTime": slot.end.isoformat()},
        }
        created = self._service.events().insert(calendarId=self._calendar_id, body=event).execute()
        return created["id"]

    async def book_event(self, slot: TimeSlot, summary: str, description: str = "") -> str:
        """Returns the Google Calendar event id. Callers should still
        treat this as best-effort under concurrent booking attempts for
        the *same* slot -- Google's own API doesn't prevent a double
        booking, so redis_lock.py's SlotLock must be held by the caller
        around this (see tools/book_site_visit.py) to avoid the race the
        plan's risk register flags."""
        return await asyncio.to_thread(self._book_event_sync, slot, summary, description)


def _parse_google_datetime(value: str) -> datetime:
    """Google's freebusy API returns UTC as a trailing 'Z'
    ("2026-12-18T17:00:00Z"). datetime.fromisoformat only learned to
    accept that in Python 3.11, and this project still supports 3.10 --
    where it raises "Invalid isoformat string" instead.

    This was invisible for as long as the connected calendar had no
    events at all: an empty busy list never reaches the parser. The
    first real booking made every availability check raise.
    """
    if value.endswith(("Z", "z")):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value)


def _round_up_to_slot(moment: datetime, duration_minutes: int) -> datetime:
    """The next clean slot boundary at or after `moment`.

    Slots are offered on a grid running from the top of the hour. A
    duration longer than an hour has no sub-hour grid to land on, so it
    aligns to the hour itself.
    """
    grid = duration_minutes if 0 < duration_minutes <= 60 else 60
    if moment.second or moment.microsecond:
        moment = moment.replace(second=0, microsecond=0) + timedelta(minutes=1)
    remainder = moment.minute % grid
    if remainder:
        moment += timedelta(minutes=grid - remainder)
    return moment


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
