"""get_commute_times -- travel time from listings to where the caller needs to be.

Added after the 2026-12-15 test call, where the caller asked "how far is it
from downtown?" and the agent could only offer an agent follow-up. The
caller also said what they actually care about: *time* on the road, not
miles. So this tool reports minutes only, never distance, and ranks
listings shortest-trip first. That makes it double as "which of your homes
is the easiest commute to X".

Driving times are traffic-aware for a realistic departure (next weekday
rush hour in the agency's own time zone, unless the caller says otherwise),
because an empty-road estimate is the number a commuter never actually gets.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from tools import _google_maps as maps
from tools._tenant_settings import get_tenant_operational_settings
from tools._untrusted_content import ScreenReport, screen_text

MAX_PROPERTIES = 25

_MODES = {"drive": "DRIVE", "transit": "TRANSIT", "walk": "WALK", "bicycle": "BICYCLE"}


class GetCommuteTimesArgs(BaseModel):
    """Travel time (minutes, not distance) from listings to a place the caller
    needs to get to -- their office, a school, downtown, the airport. Results
    come back sorted shortest trip first. Call it whenever the caller asks how
    far, how long, or how close a home is to somewhere, or wants the homes
    with the easiest commute. Leave property_ids empty to compare every active
    listing."""

    model_config = ConfigDict(extra="forbid")

    destination: str = Field(
        ...,
        min_length=2,
        max_length=200,
        description="Where the caller needs to get to, as they described it, plus the city if they named one, "
        "e.g. 'downtown Austin', 'Dell Technologies, Round Rock TX', 'Austin airport'.",
    )
    property_ids: list[int] = Field(
        default_factory=list,
        max_length=MAX_PROPERTIES,
        description="Listing ids to compare (from search_properties). Empty = all active listings.",
    )
    travel_mode: Literal["drive", "transit", "walk", "bicycle"] = Field(
        "drive", description="How the caller would travel. Default drive."
    )
    when: Literal["weekday_morning_rush", "weekday_evening_rush", "now"] = Field(
        "weekday_morning_rush",
        description="Morning rush = leaving home ~8am on the next weekday; evening rush = heading home ~5:30pm; "
        "now = current traffic.",
    )
    max_minutes: int | None = Field(
        None, ge=1, le=240, description="Only return homes within this many minutes, if the caller gave a limit."
    )


def _departure(when: str, time_zone: str, now: datetime | None = None) -> tuple[str | None, str]:
    """(RFC 3339 departure time or None for 'now', spoken description)."""
    tz = ZoneInfo(time_zone)
    now = (now or datetime.now(tz)).astimezone(tz)
    if when == "now":
        return None, "right now"
    hour, minute = (8, 0) if when == "weekday_morning_rush" else (17, 30)
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    # Next weekday at that time, strictly in the future (Routes rejects a
    # past departure for driving).
    while candidate <= now or candidate.weekday() >= 5:
        candidate = (candidate + timedelta(days=1)).replace(hour=hour, minute=minute)
    label = candidate.strftime("%A") + (" around 8 AM" if hour == 8 else " around 5:30 PM")
    return candidate.isoformat(), label


def _address(row: asyncpg.Record) -> str:
    parts = [row["address"], row["city"], " ".join(p for p in (row["state"], row["zip_code"]) if p)]
    return ", ".join(p for p in parts if p)


async def get_commute_times(connection: asyncpg.Connection, args: GetCommuteTimesArgs, *, tenant_id: str) -> dict:
    if args.property_ids:
        rows = await connection.fetch(
            """
            SELECT id, address, city, state, zip_code, beds, baths, price, property_type
            FROM properties
            WHERE tenant_id = $1 AND id = ANY($2::bigint[]) AND status = 'active'
            """,
            tenant_id,
            args.property_ids,
        )
    else:
        rows = await connection.fetch(
            """
            SELECT id, address, city, state, zip_code, beds, baths, price, property_type
            FROM properties
            WHERE tenant_id = $1 AND status = 'active'
            ORDER BY id
            LIMIT $2
            """,
            tenant_id,
            MAX_PROPERTIES,
        )
    if not rows:
        return {"results": [], "message": "No matching active listings to compare."}

    settings = await get_tenant_operational_settings(connection, tenant_id)
    departure_time, departure_label = _departure(args.when, settings.time_zone)
    mode = _MODES[args.travel_mode]

    homes = [maps.waypoint_for_address(_address(r)) for r in rows]
    place = [maps.waypoint_for_address(args.destination)]
    evening = args.when == "weekday_evening_rush"
    try:
        # Evening rush is the trip home, so the listing is the destination.
        elements = await maps.route_matrix(
            place if evening else homes,
            homes if evening else place,
            travel_mode=mode,
            departure_time=departure_time,
        )
    except maps.MapsNotConfigured:
        return {
            "error": "travel_times_unavailable",
            "message": "Travel times aren't set up for this agency yet. Say you can't look that up right now "
            "and offer to have an agent follow up with commute details.",
        }
    except maps.MapsRequestFailed:
        return {
            "error": "travel_times_unavailable",
            "message": "The travel-time lookup failed. Say you couldn't get the commute time just now and offer "
            "an agent follow-up; do not guess a time.",
        }

    minutes_by_home: dict[int, int] = {}
    for element in elements:
        idx = element["destination_index"] if evening else element["origin_index"]
        minutes_by_home[idx] = element["minutes"]

    report = ScreenReport(tool="get_commute_times", tenant_id=tenant_id)
    results, unreachable = [], []
    for idx, row in enumerate(rows):
        entry = {
            "property_id": row["id"],
            "address": screen_text(row["address"], max_chars=120, report=report, field_name="address"),
            "city": row["city"],
            "property_type": row["property_type"],
            "beds": row["beds"],
            "price": float(row["price"]) if row["price"] is not None else None,
        }
        minutes = minutes_by_home.get(idx)
        if minutes is None:
            unreachable.append(entry)
            continue
        if args.max_minutes is not None and minutes > args.max_minutes:
            continue
        entry["travel_minutes"] = minutes
        results.append(entry)
    results.sort(key=lambda r: r["travel_minutes"])

    payload = {
        "destination": screen_text(args.destination, max_chars=200, report=report, field_name="destination"),
        "travel_mode": args.travel_mode,
        "assumed_departure": departure_label,
        "results": results,
        "how_to_use": "Quote travel time in minutes, never distance. Lead with the shortest trip. Say it is an "
        f"estimate for {departure_label}" + (" in typical traffic." if mode == "DRIVE" else "."),
    }
    if unreachable:
        payload["no_route_found"] = unreachable
    if args.max_minutes is not None and not results:
        payload["message"] = f"None of these homes is within {args.max_minutes} minutes."
    return report.apply(payload)
