"""Thin async client for the two Google Maps Platform APIs the area tools use.

* Routes API ``computeRouteMatrix`` -- travel *time* (traffic-aware for
  driving) between listings and wherever the caller needs to get to.
* Places API (New) ``searchText`` / ``searchNearby`` -- geocoding a listing's
  address, and the everyday places around it.

Both need ``GOOGLE_MAPS_API_KEY`` with "Routes API" and "Places API (New)"
enabled on its GCP project. Without the key every call raises
``MapsNotConfigured``, which the tools turn into a structured result the
agent can say something sensible about, never a 500 mid-call.

Plain REST over httpx rather than the google-maps client libraries: two
endpoints, one header-based auth scheme, and no extra dependency to keep
in step with three services' lockfiles.
"""

from __future__ import annotations

import os
import re
from typing import Any

import httpx

ROUTES_MATRIX_URL = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
PLACES_TEXT_URL = "https://places.googleapis.com/v1/places:searchText"
PLACES_NEARBY_URL = "https://places.googleapis.com/v1/places:searchNearby"

# Tool calls run while the caller waits on the line; a Maps call slower than
# this is better reported as unavailable than waited on.
TIMEOUT_SECONDS = float(os.environ.get("GOOGLE_MAPS_TIMEOUT_SECONDS", "6"))

_DURATION_RE = re.compile(r"^(\d+(?:\.\d+)?)s$")

# Listing addresses barely change; geocoding each once per process saves a
# paid Places call on every follow-up question about the same home.
_geocode_cache: dict[str, tuple[float, float] | None] = {}


class MapsNotConfigured(RuntimeError):
    pass


class MapsRequestFailed(RuntimeError):
    pass


def _api_key() -> str:
    key = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
    if not key:
        raise MapsNotConfigured("GOOGLE_MAPS_API_KEY is not set")
    return key


async def _post(url: str, body: dict, field_mask: str) -> Any:
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": _api_key(),
        "X-Goog-FieldMask": field_mask,
    }
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
            resp = await client.post(url, json=body, headers=headers)
    except httpx.HTTPError as exc:
        raise MapsRequestFailed(f"{type(exc).__name__} calling Google Maps") from exc
    if resp.status_code != 200:
        # Google's error body names the cause (API not enabled, key
        # restricted, bad request) and never echoes the key.
        raise MapsRequestFailed(f"Google Maps HTTP {resp.status_code}: {resp.text[:300]}")
    return resp.json()


def duration_minutes(duration: str | None) -> int | None:
    """Routes API durations are strings like "1234s"; rounded up to whole minutes."""
    if not duration:
        return None
    match = _DURATION_RE.match(duration)
    if not match:
        return None
    seconds = float(match.group(1))
    return max(1, int(-(-seconds // 60)))


def waypoint_for_address(address: str) -> dict:
    return {"waypoint": {"address": address}}


def waypoint_for_place_id(place_id: str) -> dict:
    return {"waypoint": {"placeId": place_id}}


def waypoint_for_latlng(lat: float, lng: float) -> dict:
    return {"waypoint": {"location": {"latLng": {"latitude": lat, "longitude": lng}}}}


async def route_matrix(
    origins: list[dict],
    destinations: list[dict],
    *,
    travel_mode: str,
    departure_time: str | None = None,
) -> list[dict]:
    """Returns one element per (origin, destination) pair that has a route:
    ``{"origin_index", "destination_index", "minutes"}``. Pairs with no route
    are simply absent, so callers report them as unreachable."""
    body: dict = {"origins": origins, "destinations": destinations, "travelMode": travel_mode}
    if travel_mode == "DRIVE":
        # TRAFFIC_AWARE is what makes "how long at rush hour" a real answer
        # rather than an empty-road estimate.
        body["routingPreference"] = "TRAFFIC_AWARE"
    if departure_time and travel_mode in ("DRIVE", "TRANSIT"):
        body["departureTime"] = departure_time
    elements = await _post(
        ROUTES_MATRIX_URL,
        body,
        # `status` must be in the mask or every element reads as OK.
        "originIndex,destinationIndex,status,condition,duration",
    )
    out = []
    for element in elements or []:
        status = element.get("status") or {}
        if status.get("code") not in (None, 0):
            continue
        if element.get("condition") != "ROUTE_EXISTS":
            continue
        minutes = duration_minutes(element.get("duration"))
        if minutes is None:
            continue
        out.append(
            {
                "origin_index": element.get("originIndex", 0),
                "destination_index": element.get("destinationIndex", 0),
                "minutes": minutes,
            }
        )
    return out


async def geocode(address: str) -> tuple[float, float] | None:
    if address in _geocode_cache:
        return _geocode_cache[address]
    data = await _post(PLACES_TEXT_URL, {"textQuery": address, "pageSize": 1}, "places.location")
    places = (data or {}).get("places") or []
    result = None
    if places and places[0].get("location"):
        loc = places[0]["location"]
        result = (float(loc["latitude"]), float(loc["longitude"]))
    _geocode_cache[address] = result
    return result


async def nearby_places(
    lat: float,
    lng: float,
    *,
    included_types: list[str],
    radius_m: float,
    max_results: int,
) -> list[dict]:
    data = await _post(
        PLACES_NEARBY_URL,
        {
            "includedTypes": included_types,
            "maxResultCount": max_results,
            "rankPreference": "DISTANCE",
            "locationRestriction": {
                "circle": {"center": {"latitude": lat, "longitude": lng}, "radius": radius_m}
            },
        },
        "places.id,places.displayName,places.primaryTypeDisplayName,places.rating,places.userRatingCount",
    )
    return (data or {}).get("places") or []
