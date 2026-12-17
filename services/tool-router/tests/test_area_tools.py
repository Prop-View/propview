"""get_commute_times / get_nearby_places -- the parts that don't need a paid
Maps key: departure-time maths, duration parsing, the no-key fallback (real
Postgres, RLS-scoped like every other tool test), and the fair-housing shape
of the category table. The Maps calls themselves are checked to the API
boundary in test_area_tools_maps_boundary below and live with a real key."""

import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio

os.environ.setdefault("DATABASE_URL", "postgresql://localhost/propview_dev")

from db import close_pool, tenant_connection  # noqa: E402
from tools import _google_maps as maps  # noqa: E402
from tools.get_commute_times import GetCommuteTimesArgs, _departure, get_commute_times  # noqa: E402
from tools.get_nearby_places import CATEGORY_TYPES, GetNearbyPlacesArgs, get_nearby_places  # noqa: E402

TENANT = "test-area-tools"


@pytest_asyncio.fixture
async def pool_cleanup():
    yield
    await close_pool()


def test_duration_minutes_rounds_up():
    assert maps.duration_minutes("61s") == 2
    assert maps.duration_minutes("60s") == 1
    assert maps.duration_minutes("5s") == 1
    assert maps.duration_minutes(None) is None
    assert maps.duration_minutes("garbage") is None


def test_morning_rush_skips_to_next_weekday():
    tz = "America/Chicago"
    friday_noon = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo(tz))
    departure, label = _departure("weekday_morning_rush", tz, now=friday_noon)
    assert departure.startswith("2026-12-21T08:00")  # Monday, not Saturday
    assert label == "Monday around 8 AM"


def test_evening_rush_same_day_if_still_ahead():
    tz = "America/Chicago"
    tuesday_morning = datetime(2026, 12, 15, 9, 0, tzinfo=ZoneInfo(tz))
    departure, label = _departure("weekday_evening_rush", tz, now=tuesday_morning)
    assert departure.startswith("2026-12-15T17:30")
    assert label == "Tuesday around 5:30 PM"


def test_now_has_no_departure_time():
    assert _departure("now", "UTC") == (None, "right now")


def test_no_place_of_worship_types_are_ever_searched():
    worship = {"church", "mosque", "synagogue", "hindu_temple", "place_of_worship"}
    for types, _radius in CATEGORY_TYPES.values():
        assert worship.isdisjoint(types)


async def _seed_listing() -> int:
    async with tenant_connection(TENANT) as conn:
        await conn.execute("DELETE FROM properties WHERE tenant_id = $1", TENANT)
        return await conn.fetchval(
            """
            INSERT INTO properties (tenant_id, address, city, state, property_type, status, beds, baths, price)
            VALUES ($1, '1 Test Way', 'Austin', 'TX', 'house', 'active', 3, 2, 400000)
            RETURNING id
            """,
            TENANT,
        )


@pytest.mark.asyncio
async def test_commute_without_key_is_a_structured_result(monkeypatch, pool_cleanup):
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)
    await _seed_listing()
    async with tenant_connection(TENANT) as conn:
        result = await get_commute_times(conn, GetCommuteTimesArgs(destination="downtown Austin"), tenant_id=TENANT)
    assert result["error"] == "travel_times_unavailable"


@pytest.mark.asyncio
async def test_nearby_without_key_is_a_structured_result(monkeypatch, pool_cleanup):
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)
    property_id = await _seed_listing()
    async with tenant_connection(TENANT) as conn:
        result = await get_nearby_places(conn, GetNearbyPlacesArgs(property_id=property_id), tenant_id=TENANT)
    assert result["error"] == "nearby_places_unavailable"


@pytest.mark.asyncio
async def test_nearby_is_tenant_scoped(monkeypatch, pool_cleanup):
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "unused")
    property_id = await _seed_listing()
    async with tenant_connection("some-other-tenant") as conn:
        result = await get_nearby_places(conn, GetNearbyPlacesArgs(property_id=property_id), tenant_id="some-other-tenant")
    assert result["error"] == "property_not_found"


@pytest.mark.skipif(os.environ.get("SKIP_NETWORK_TESTS") == "1", reason="network")
@pytest.mark.asyncio
async def test_area_tools_maps_boundary(monkeypatch):
    """A real request with a fake key must reach Google and be refused there
    (the CLAUDE.md s4 API-boundary convention), proving URL, headers and body
    shape are accepted far enough for Google to check the key."""
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "fake-key-for-boundary-test")
    with pytest.raises(maps.MapsRequestFailed) as routes_err:
        await maps.route_matrix(
            [maps.waypoint_for_address("1 Test Way, Austin, TX")],
            [maps.waypoint_for_address("downtown Austin")],
            travel_mode="DRIVE",
        )
    with pytest.raises(maps.MapsRequestFailed) as places_err:
        await maps.geocode("1 Test Way, Austin, TX")
    for err in (routes_err.value, places_err.value):
        assert "API key not valid" in str(err) or "API_KEY_INVALID" in str(err)
