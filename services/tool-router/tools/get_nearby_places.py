"""get_nearby_places -- what is around a listing, and how long it takes to get there.

Added after the 2026-12-15 test call, where the caller wanted to hear what
is near a home and what the area is like. The answer this gives is factual:
named places in everyday categories (groceries, parks, cafes, transit, ...)
with the travel time to each. Walking time when it's a short walk, driving
time otherwise, because the caller cares about time rather than distance.

Fair housing (see services/prompts/system_prompt.py, "Never rate an area"):
this tool deliberately returns *places*, never a verdict on the neighbourhood.
Places of worship are never searched (religion is a protected class, and
"near a church" is a classic steering line), and schools come back as names
and travel times only. Ratings are withheld for schools because a school's
score is the most common steering proxy of all.

Place names are third-party text (Google listings anyone can edit), so they
go through the same injection screening and `untrusted_content` envelope as
tenant-typed listing text.
"""

from __future__ import annotations

import asyncio
from typing import Literal

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from tools import _google_maps as maps
from tools._untrusted_content import ScreenReport, screen_text

Category = Literal[
    "groceries", "parks", "restaurants_cafes", "transit", "fitness", "shopping", "healthcare", "schools"
]

# Google Places (New) types per category, with a search radius. Never add
# place-of-worship types here (see module docstring).
CATEGORY_TYPES: dict[str, tuple[list[str], float]] = {
    "groceries": (["supermarket", "grocery_store"], 4000),
    "parks": (["park", "dog_park", "hiking_area"], 4000),
    "restaurants_cafes": (["restaurant", "cafe", "coffee_shop"], 2500),
    "transit": (["transit_station", "train_station", "subway_station", "bus_station"], 3000),
    "fitness": (["gym", "fitness_center"], 4000),
    "shopping": (["shopping_mall", "department_store"], 6000),
    "healthcare": (["hospital", "pharmacy", "doctor"], 6000),
    "schools": (["primary_school", "secondary_school", "school"], 5000),
}
DEFAULT_CATEGORIES = ["groceries", "parks", "restaurants_cafes", "transit", "fitness"]
NO_RATING_CATEGORIES = {"schools"}
PER_CATEGORY = 3
# Up to this many minutes on foot, say the walk; beyond it, say the drive.
WALKABLE_MINUTES = 20


class GetNearbyPlacesArgs(BaseModel):
    """What's around a listing: named nearby places in everyday categories
    (groceries, parks, restaurants and cafes, transit, gyms, shopping,
    healthcare, schools), each with the walking or driving time from the home.
    Call it when the caller asks what's nearby, what the area or neighbourhood
    is like, or what's around a home. Facts about places only -- it never
    rates the neighbourhood."""

    model_config = ConfigDict(extra="forbid")

    property_id: int = Field(..., ge=1, le=2**63 - 1)
    categories: list[Category] = Field(
        default_factory=list,
        max_length=8,
        description="Which kinds of places. Empty = a general mix (groceries, parks, restaurants/cafes, "
        "transit, fitness). Pick the ones the caller asked about.",
    )


def _address(row: asyncpg.Record) -> str:
    parts = [row["address"], row["city"], " ".join(p for p in (row["state"], row["zip_code"]) if p)]
    return ", ".join(p for p in parts if p)


async def get_nearby_places(connection: asyncpg.Connection, args: GetNearbyPlacesArgs, *, tenant_id: str) -> dict:
    row = await connection.fetchrow(
        "SELECT id, address, city, state, zip_code FROM properties WHERE tenant_id = $1 AND id = $2",
        tenant_id,
        args.property_id,
    )
    if row is None:
        return {"error": "property_not_found", "message": "No listing with that id."}

    categories = list(dict.fromkeys(args.categories)) or DEFAULT_CATEGORIES
    home_address = _address(row)
    try:
        location = await maps.geocode(home_address)
        if location is None:
            return {
                "error": "address_not_found",
                "message": "Couldn't place this listing on the map. Offer an agent follow-up about the area.",
            }
        lat, lng = location
        found = await asyncio.gather(
            *(
                maps.nearby_places(
                    lat,
                    lng,
                    included_types=CATEGORY_TYPES[c][0],
                    radius_m=CATEGORY_TYPES[c][1],
                    max_results=PER_CATEGORY,
                )
                for c in categories
            )
        )
        # One matrix per mode, home -> every place found, run together.
        flat = [(c, p) for c, places in zip(categories, found, strict=True) for p in places if p.get("id")]
        walk, drive = ([], [])
        if flat:
            origin = [maps.waypoint_for_latlng(lat, lng)]
            dests = [maps.waypoint_for_place_id(p["id"]) for _, p in flat]
            walk, drive = await asyncio.gather(
                maps.route_matrix(origin, dests, travel_mode="WALK"),
                maps.route_matrix(origin, dests, travel_mode="DRIVE"),
            )
    except maps.MapsNotConfigured:
        return {
            "error": "nearby_places_unavailable",
            "message": "Area information isn't set up for this agency yet. Say you can't look up what's nearby "
            "right now and offer an agent follow-up. Do not describe the area from your own knowledge.",
        }
    except maps.MapsRequestFailed:
        return {
            "error": "nearby_places_unavailable",
            "message": "The nearby-places lookup failed. Say so briefly and offer an agent follow-up. Do not "
            "describe the area from your own knowledge.",
        }

    walk_min = {e["destination_index"]: e["minutes"] for e in walk}
    drive_min = {e["destination_index"]: e["minutes"] for e in drive}

    report = ScreenReport(tool="get_nearby_places", tenant_id=tenant_id)
    by_category: dict[str, list[dict]] = {c: [] for c in categories}
    for idx, (category, place) in enumerate(flat):
        name = screen_text(
            (place.get("displayName") or {}).get("text"), max_chars=80, report=report, field_name="place_name"
        )
        if not name:
            continue
        entry: dict = {"name": name}
        kind = (place.get("primaryTypeDisplayName") or {}).get("text")
        if kind:
            entry["kind"] = screen_text(kind, max_chars=40, report=report, field_name="place_kind")
        if idx in walk_min and walk_min[idx] <= WALKABLE_MINUTES:
            entry["walk_minutes"] = walk_min[idx]
        elif idx in drive_min:
            entry["drive_minutes"] = drive_min[idx]
        if category not in NO_RATING_CATEGORIES and place.get("rating") and (place.get("userRatingCount") or 0) >= 20:
            entry["google_rating"] = place["rating"]
        by_category[category].append(entry)

    for entries in by_category.values():
        # Walkable places first (by walk time), then the rest by drive time.
        entries.sort(key=lambda e: (0, e["walk_minutes"]) if "walk_minutes" in e else (1, e.get("drive_minutes", 999)))

    walkable = sum(1 for entries in by_category.values() for e in entries if "walk_minutes" in e)
    payload = {
        "property_id": row["id"],
        "address": screen_text(row["address"], max_chars=120, report=report, field_name="address"),
        "nearby": by_category,
        "everyday_places_within_walking_distance": walkable,
        "how_to_use": (
            "Mention two or three places that match what the caller asked about, with the time to get there "
            "('the H-E-B is a 6-minute drive'). Quote minutes, never miles. These are facts about places, not a "
            "judgement of the neighbourhood: never call the area safe, nice, family-friendly, up-and-coming or "
            "similar, and give no opinion or rating of any school."
        ),
    }
    return report.apply(payload)
