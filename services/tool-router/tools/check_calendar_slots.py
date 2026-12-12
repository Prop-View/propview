"""
PROP-403: check_calendar_slots -- reads agent calendar availability.

Returns at most 3 open slots (the plan's demo scenario: "checks calendar,
offers slot... presents top choice" / "identifies conflict, queries next
3 available slots"), not an exhaustive availability list -- a voice
conversation can't usefully enumerate more than that out loud anyway.

Two shapes, depending on whether the caller named a time:

- No `preferred_start`: "what have you got?" -- the next few open slots.
- With `preferred_start`: "can I come Tuesday at 2?" -- a verdict on that
  exact time, plus ranked alternatives when the answer is no. The verdict
  carries a reason, because "that's already booked", "that's outside our
  viewing hours" and "I need a couple of hours' notice" are three
  different things to say, and an agent that only knows "no" says the
  wrong one.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from calendar_client import parse_iso_datetime
from tools._calendar_context import get_calendar_client


class CheckCalendarSlotsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")  # PV-AI-05

    earliest: str | None = Field(
        None, max_length=40, description="ISO 8601 datetime to start searching from; defaults to now if omitted."
    )
    preferred_start: str | None = Field(
        None,
        max_length=40,
        description=(
            "ISO 8601 datetime the caller specifically asked for, e.g. '2026-12-18T14:00:00'. "
            "Set this whenever the caller names a time, rather than putting it in 'earliest'. "
            "The result then says whether that exact time is free and, if not, why -- and "
            "offers the closest alternatives instead."
        ),
    )
    search_days: int = Field(7, ge=1, le=30, description="How many days ahead to search for an open slot.")
    duration_minutes: int = Field(30, ge=15, le=120)


async def check_calendar_slots(
    connection: asyncpg.Connection, args: CheckCalendarSlotsArgs, *, tenant_id: str
) -> dict:
    client = await get_calendar_client(connection, tenant_id)

    if args.preferred_start:
        preferred = client.normalize_datetime(parse_iso_datetime(args.preferred_start))
        verdict = await client.evaluate_slot(preferred, duration_minutes=args.duration_minutes)
        if verdict.available:
            # available_slots is populated either way, so a caller that
            # ignores `requested` still has something to offer out loud.
            return {"requested": verdict.to_dict(), "available_slots": [verdict.slot.to_dict()]}

        alternatives = await client.find_alternatives(
            preferred,
            duration_minutes=args.duration_minutes,
            search_days=min(args.search_days, 3),
            max_results=3,
        )
        return {
            "requested": verdict.to_dict(),
            "available_slots": [s.to_dict() for s in alternatives],
        }

    time_min = parse_iso_datetime(args.earliest) if args.earliest else datetime.now(client.time_zone)
    time_min = client.normalize_datetime(time_min)
    time_max = time_min + timedelta(days=args.search_days)

    slots = await client.find_open_slots(time_min, time_max, duration_minutes=args.duration_minutes)
    return {"available_slots": [s.to_dict() for s in slots]}
