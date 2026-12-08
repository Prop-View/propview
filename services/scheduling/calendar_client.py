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
from googleapiclient.errors import HttpError

DEFAULT_BUSINESS_HOURS = (9, 17)  # 9am-5pm, tenant-local time (see book_appointment's tz note)
DEFAULT_SLOT_MINUTES = 30
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"

# Travel time held either side of an existing commitment. Google's
# freebusy reports 12:00 as free when an event ends at 12:00, but the
# agent is still across town; without this the system offers slots it
# cannot honour. Per-tenant via tenant_settings.booking_buffer_minutes.
# A caller who cannot have Tuesday 2pm usually wants one of two things:
# a time near 2pm on Tuesday, or 2pm on another day. Filling all three
# voice-sized offers with near-2pm-Tuesday times buries the second kind,
# so same-day alternatives are capped and the rest go to other days.
MAX_SAME_DAY_ALTERNATIVES = 2
# And the mirror of that: three offers at the requested clock time on
# three different days is the same failure pointed the other way. One of
# each kind, then fill with the soonest.
MAX_SAME_TIME_ALTERNATIVES = 1
# Ranking happens locally over one freebusy round trip rather than one
# probe per candidate day -- full-turn latency is already over target.
MAX_ALTERNATIVE_CANDIDATES = 120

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


@dataclass(frozen=True)
class SlotVerdict:
    """Whether one specific requested time can be offered, and if not, why.

    The reason is the point. "That's already booked", "that's outside our
    viewing hours" and "I need a couple of hours' notice" are three
    different things to say to a caller, and an agent that only knows
    "no" says the wrong one.
    """

    slot: "TimeSlot"
    available: bool
    reason: str | None = None

    def to_dict(self) -> dict:
        return {
            "start": self.slot.start.isoformat(),
            "end": self.slot.end.isoformat(),
            "available": self.available,
            "reason": self.reason,
        }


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
                self.normalize_datetime(parse_iso_datetime(b["start"])),
                self.normalize_datetime(parse_iso_datetime(b["end"])),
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
        ignore_busy_within: "TimeSlot | None" = None,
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

        `ignore_busy_within` drops busy blocks that fall entirely inside
        it, before the buffer is applied. Rescheduling needs this: the
        appointment being moved is still in the diary, so its own event
        (plus the buffer either side) makes the times around it look
        taken, and a caller asking to push their 11:30 visit back to
        12:00 would be told 12:00 is unavailable -- by themselves.
        Matching is by window because freebusy returns no event ids at
        all, only ranges.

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
        if ignore_busy_within is not None:
            busy = [
                b for b in busy
                if not (b.start >= ignore_busy_within.start and b.end <= ignore_busy_within.end)
            ]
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

    async def evaluate_slot(self, start: datetime, duration_minutes: int = DEFAULT_SLOT_MINUTES) -> SlotVerdict:
        """Can this exact time be offered, and if not, why not.

        Policy reasons (past, too soon, closed, outside hours) are
        decided locally and short-circuit before any Google call -- only
        "is something already in the diary" needs a round trip.
        """
        start = self.normalize_datetime(start)
        slot = TimeSlot(start, start + timedelta(minutes=duration_minutes))
        now = self.normalize_datetime(now_utc())

        if start < now:
            return SlotVerdict(slot, False, "in_the_past")
        if self.min_notice_minutes and start < now + timedelta(minutes=self.min_notice_minutes):
            return SlotVerdict(slot, False, "too_soon")

        window = self.weekly_hours.window_for(start)
        if window is None:
            return SlotVerdict(slot, False, "closed_that_day")
        start_hour, end_hour = window
        ends_past_close = slot.end.hour > end_hour or (slot.end.hour == end_hour and slot.end.minute > 0)
        if start.hour < start_hour or start.hour >= end_hour or ends_past_close:
            return SlotVerdict(slot, False, "outside_hours")

        # find_open_slots applies the buffer and returns this exact start
        # only if it is genuinely free. min_notice is already settled
        # above, so pass 0 rather than letting it re-decide.
        open_here = await self.find_open_slots(
            slot.start, slot.end + timedelta(seconds=1),
            duration_minutes=duration_minutes, max_results=1, min_notice_minutes=0,
        )
        if open_here and open_here[0].start == slot.start:
            return SlotVerdict(slot, True, None)
        return SlotVerdict(slot, False, "already_booked")

    async def find_alternatives(
        self,
        preferred_start: datetime,
        duration_minutes: int = DEFAULT_SLOT_MINUTES,
        search_days: int = 3,
        max_results: int = 3,
    ) -> list[TimeSlot]:
        """Offers ranked for a caller who cannot have the time they asked
        for: nearest same-day first, then the same clock time on a later
        day, then whatever else is open.

        One freebusy query covers the whole horizon and the ranking is
        done locally -- probing each candidate day separately would be a
        round trip per day inside a live conversation.
        """
        preferred_start = self.normalize_datetime(preferred_start)
        day_start = preferred_start.replace(hour=0, minute=0, second=0, microsecond=0)
        candidates = await self.find_open_slots(
            day_start,
            day_start + timedelta(days=search_days + 1),
            duration_minutes=duration_minutes,
            max_results=MAX_ALTERNATIVE_CANDIDATES,
        )
        candidates = [s for s in candidates if s.start != preferred_start]

        same_day = sorted(
            (s for s in candidates if s.start.date() == preferred_start.date()),
            # Ties broken by the later time: offered "1:30 or 2:30?" for a
            # 2:00 request, a caller hears the two as equivalent, and the
            # later one leaves their morning alone.
            key=lambda s: (abs(s.start - preferred_start), -s.start.timestamp()),
        )[:MAX_SAME_DAY_ALTERNATIVES]

        later = [s for s in candidates if s.start.date() > preferred_start.date()]
        wanted_clock = (preferred_start.hour, preferred_start.minute)
        same_time = [s for s in later if (s.start.hour, s.start.minute) == wanted_clock][
            :MAX_SAME_TIME_ALTERNATIVES
        ]

        ranked: list[TimeSlot] = [*same_day, *same_time]
        # Whatever is left goes to days not yet represented, soonest
        # first. Offering 9:00 and 9:30 on one day is one option read out
        # twice; a caller rejecting the day rejects both.
        spoken_for = {s.start.date() for s in ranked}
        for slot in later:
            if len(ranked) >= max_results:
                break
            if slot.start.date() not in spoken_for:
                ranked.append(slot)
                spoken_for.add(slot.start.date())
        return ranked[:max_results]

    async def book_event(self, slot: TimeSlot, summary: str, description: str = "") -> str:
        """Returns the Google Calendar event id. Callers should still
        treat this as best-effort under concurrent booking attempts for
        the *same* slot -- Google's own API doesn't prevent a double
        booking, so redis_lock.py's SlotLock must be held by the caller
        around this (see tools/book_site_visit.py) to avoid the race the
        plan's risk register flags."""
        return await asyncio.to_thread(self._book_event_sync, slot, summary, description)

    def _event_window_sync(self, event_id: str) -> "TimeSlot | None":
        try:
            event = self._service.events().get(calendarId=self._calendar_id, eventId=event_id).execute()
        except HttpError:
            return None
        start = event.get("start", {}).get("dateTime")
        end = event.get("end", {}).get("dateTime")
        if not isinstance(start, str) or not isinstance(end, str):
            # An all-day event has `date`, not `dateTime`. Nothing this
            # system books looks like that, and guessing a window for one
            # would exclude a whole day of real busy time. Anything else
            # unreadable lands here too: None costs a reschedule its
            # self-exclusion, which is a worse answer, not a crash.
            return None
        return TimeSlot(self.normalize_datetime(parse_iso_datetime(start)),
                        self.normalize_datetime(parse_iso_datetime(end)))

    async def event_window(self, event_id: str) -> "TimeSlot | None":
        """When an existing event actually runs, or None if it cannot be
        read. Used to exclude an appointment from the availability check
        that is about to move it."""
        return await asyncio.to_thread(self._event_window_sync, event_id)

    def _cancel_event_sync(self, event_id: str) -> bool:
        try:
            self._service.events().delete(calendarId=self._calendar_id, eventId=event_id).execute()
            return True
        except HttpError as exc:
            # 404 (never existed, or already deleted) and 410 (gone) both
            # mean the diary is already in the state the caller asked
            # for. Reporting failure would have the agent apologise for
            # not doing something that is done.
            if exc.resp.status in (404, 410):
                return False
            raise

    async def cancel_event(self, event_id: str) -> bool:
        """True if this call removed it, False if it was already gone.

        Both are success from the caller's point of view; the
        distinction exists so the tool can tell "cancelled" from
        "there was nothing there" in its own logging.
        """
        return await asyncio.to_thread(self._cancel_event_sync, event_id)

    def _move_event_sync(self, event_id: str, slot: TimeSlot) -> None:
        self._service.events().patch(
            calendarId=self._calendar_id,
            eventId=event_id,
            body={"start": {"dateTime": slot.start.isoformat()},
                  "end": {"dateTime": slot.end.isoformat()}},
        ).execute()

    async def move_event(self, event_id: str, slot: TimeSlot) -> None:
        """Patch an existing event to a new time, keeping its id.

        Deliberately a patch rather than delete-then-insert: the id is
        what `appointments.calendar_event_id` holds, so recreating it
        would orphan the row if the insert failed after the delete
        succeeded -- exactly the half-applied state rescheduling exists
        to prevent. A patch is one call that either moves it or does
        not.
        """
        await asyncio.to_thread(self._move_event_sync, event_id, slot)


def parse_iso_datetime(value: str) -> datetime:
    """datetime.fromisoformat, but accepting the trailing 'Z' it will
    not take before Python 3.11 ("2026-12-18T17:00:00Z").

    Both ends of this system emit it. Google's freebusy API returns UTC
    that way -- invisible for as long as the connected calendar had no
    events, because an empty busy list never reaches a parser, and then
    every availability check raised on the first real booking. And
    Gemini writes it into tool arguments unprompted, where the same
    ValueError surfaces as a 422 on a perfectly valid ISO 8601 string:
    two check_calendar_slots calls died that way on the 2026-12-08 test
    call.

    Public, and named for the format rather than the source, because
    fixing only the half you happened to find is how this bug survived
    its first fix.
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
