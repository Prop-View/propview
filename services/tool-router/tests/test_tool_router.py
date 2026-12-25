"""
PROP-303/304/307: Tool Router tests against a real local Postgres.

Run: DATABASE_URL=postgresql://localhost/propview_dev python -m pytest tests/ -v
(assumes db/migrations/apply_migrations.py has already been run)
"""

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DATABASE_URL", "postgresql://localhost/propview_dev")
os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "test-internal-token")

import _call_token_helper as call_tokens  # noqa: E402  (installs CALL_TOKEN_PUBLIC_KEY)

import asyncpg
import pytest
from fastapi.testclient import TestClient

from main import app

TEST_TENANT = "test-tool-router"


async def _seed() -> None:
    # PROP-601's RLS is fail-closed (WITH CHECK included), so this
    # connection must set app.tenant_id before insert/delete or every
    # statement is rejected -- caught by actually running these tests
    # after enabling RLS, not assumed.
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
    await conn.execute("DELETE FROM leads WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM contacts WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM properties WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute(
        """
        INSERT INTO properties (tenant_id, address, city, state, property_type, beds, baths, sqft, price, amenities)
        VALUES
            ($1, '123 Oak St', 'Austin', 'TX', 'house', 3, 2.0, 1800, 520000, '["pool"]'),
            ($1, '456 Pine Ave', 'Austin', 'TX', 'house', 3, 2.5, 2100, 545000, '[]'),
            ($1, '789 Elm Dr', 'Austin', 'TX', 'condo', 2, 1.0, 1100, 310000, '[]'),
            ($1, '999 Cedar Ln', 'Austin', 'TX', 'house', 4, 3.0, 2600, 610000, '[]')
        """,
        TEST_TENANT,
    )
    await conn.execute("DELETE FROM localities WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute(
        "INSERT INTO localities (tenant_id, city, state, notes) VALUES ($1, 'Austin', 'TX', $2)",
        TEST_TENANT,
        "Austin's the state capital and sits right on the Colorado River.",
    )
    await conn.close()


async def _cleanup() -> None:
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
    await conn.execute("DELETE FROM leads WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM contacts WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM properties WHERE tenant_id = $1", TEST_TENANT)
    await conn.execute("DELETE FROM localities WHERE tenant_id = $1", TEST_TENANT)
    await conn.close()


@pytest.fixture(scope="module")
def client():
    asyncio.run(_seed())
    with TestClient(app) as c:
        c.headers["Authorization"] = f"Bearer {os.environ['INTERNAL_SERVICE_TOKEN']}"
        yield c
    asyncio.run(_cleanup())


def call_tool(client, name, args, tenant_id=TEST_TENANT, caller_phone_number=None, lead_id=None):
    return client.post(
        "/tools/call",
        json={"name": name, "args": args},
        headers=call_tokens.headers(tenant_id, caller_phone_number, lead_id),
    )


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_readiness_checks_postgres_and_redis(client):
    resp = client.get("/ready")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ready",
        "service": "tool-router",
        "dependencies": {"postgres": "connected", "redis": "connected"},
    }


def test_search_properties_filters_correctly(client):
    resp = call_tool(client, "search_properties", {"city": "Austin", "property_type": "house", "min_beds": 3, "max_price": 550000})
    assert resp.status_code == 200
    addresses = {r["address"] for r in resp.json()["result"]["results"]}
    assert addresses == {"123 Oak St", "456 Pine Ave"}  # excludes the condo and the $610k house


def test_search_properties_amenities_deserialized_as_list(client):
    resp = call_tool(client, "search_properties", {"city": "Austin", "min_price": 519000, "max_price": 521000})
    result = resp.json()["result"]["results"]
    assert result[0]["amenities"] == ["pool"]


def test_search_properties_price_is_json_number_not_string(client):
    resp = call_tool(client, "search_properties", {"city": "Austin", "max_price": 550000})
    for row in resp.json()["result"]["results"]:
        assert isinstance(row["price"], (int, float))


def test_search_properties_rejects_invalid_property_type(client):
    resp = call_tool(client, "search_properties", {"property_type": "castle"})
    assert resp.status_code == 422


def test_empty_search_reports_what_is_actually_available(client):
    """Six consecutive bare [] responses on a real call led the agent to
    try six cities while never questioning an impossible property_type.
    An empty result has to say what *does* exist."""
    resp = call_tool(client, "search_properties", {"city": "Austin", "property_type": "land"})
    assert resp.status_code == 200
    payload = resp.json()["result"]
    assert payload["results"] == []
    assert payload["result_count"] == 0
    inventory = payload["available_inventory"]
    assert "house" in inventory["property_types"]
    assert "land" not in inventory["property_types"]
    assert "Austin" in inventory["cities"]


def test_successful_search_carries_no_inventory_hint(client):
    """The hint is for recovery. Attaching it to every successful search
    would spend tokens on every turn for nothing."""
    resp = call_tool(client, "search_properties", {"city": "Austin"})
    payload = resp.json()["result"]
    assert payload["result_count"] > 0
    assert "available_inventory" not in payload


def test_commercial_is_a_searchable_property_type(client):
    """`commercial` rows exist in real data but were absent from the enum,
    so no property_type filter could ever reach them."""
    resp = call_tool(client, "search_properties", {"property_type": "commercial"})
    assert resp.status_code == 200


def test_search_properties_sql_injection_attempt_is_inert(client):
    resp = call_tool(client, "search_properties", {"city": "Austin'; DROP TABLE properties; --"})
    assert resp.status_code == 200
    assert resp.json()["result"]["results"] == []  # no city matches that literal string -- injection did not execute

    # table must still exist and be queryable
    resp2 = call_tool(client, "search_properties", {"city": "Austin"})
    assert resp2.status_code == 200
    assert len(resp2.json()["result"]["results"]) > 0


def test_get_property_details_returns_full_record(client):
    search_resp = call_tool(client, "search_properties", {"city": "Austin", "property_type": "condo"})
    prop_id = search_resp.json()["result"]["results"][0]["id"]

    detail_resp = call_tool(client, "get_property_details", {"property_id": prop_id})
    assert detail_resp.status_code == 200
    assert detail_resp.json()["result"]["address"] == "789 Elm Dr"


def test_get_property_details_nonexistent_returns_none(client):
    resp = call_tool(client, "get_property_details", {"property_id": 999999999})
    assert resp.status_code == 200
    assert resp.json()["result"] is None


def test_get_property_details_respects_tenant_isolation(client):
    search_resp = call_tool(client, "search_properties", {"city": "Austin"})
    prop_id = search_resp.json()["result"]["results"][0]["id"]

    resp = call_tool(client, "get_property_details", {"property_id": prop_id}, tenant_id="some-other-tenant")
    assert resp.json()["result"] is None


def test_search_properties_isolated_by_rls_not_just_app_filter(client):
    """PROP-601: even asking for this tenant's exact city/type, a
    different tenant_id must see nothing -- enforced by Postgres RLS
    (db/migrations/004_row_level_security.sql), not just this query's own
    WHERE tenant_id clause."""
    resp = call_tool(client, "search_properties", {"city": "Austin"}, tenant_id="some-other-tenant")
    assert resp.status_code == 200
    payload = resp.json()["result"]
    assert payload["results"] == []
    # The empty-result hint must respect RLS too, or it becomes a side
    # channel leaking one tenant's cities and stock to another.
    assert payload["available_inventory"] == {"property_types": [], "cities": [], "completion_statuses": []}


def test_unknown_tool_returns_404(client):
    resp = call_tool(client, "not_a_real_tool", {})
    assert resp.status_code == 404


def test_tools_schema_lists_all_tools(client):
    resp = client.get("/tools/schema")
    assert set(resp.json().keys()) == {
        "search_properties",
        "get_property_details",
        "search_knowledge_base",
        "get_commute_times",
        "get_nearby_places",
        "update_lead_qualification",
        "check_calendar_slots",
        "book_site_visit",
        "reschedule_appointment",
        "cancel_appointment",
        # PV-CALLER-01 step-up verification
        "send_verification_code",
        "confirm_verification_code",
        # UAE only; the orchestrator drops it from other markets' schema
        "record_marketing_consent",
    }


# Auth (closes infra/observability/SECURITY_AUDIT.md section 3). Reuses
# the shared `client` fixture (not a fresh TestClient(app)) with its
# Authorization header temporarily removed/overridden for one request,
# then restored -- a second TestClient(app) instance while the
# module-scoped one is still alive trips a real but unrelated asyncpg
# pool/event-loop conflict (both lifespans share the same module-level
# connection pool singleton in db.py).


def test_tools_call_without_token_is_rejected(client):
    saved = client.headers.pop("Authorization")
    try:
        resp = call_tool(client, "search_properties", {"city": "Austin"})
    finally:
        client.headers["Authorization"] = saved
    assert resp.status_code == 401


def test_tools_call_with_wrong_token_is_rejected(client):
    saved = client.headers["Authorization"]
    client.headers["Authorization"] = "Bearer wrong-token"
    try:
        resp = call_tool(client, "search_properties", {"city": "Austin"})
    finally:
        client.headers["Authorization"] = saved
    assert resp.status_code == 401


def test_tools_schema_without_token_is_rejected(client):
    saved = client.headers.pop("Authorization")
    try:
        resp = client.get("/tools/schema")
    finally:
        client.headers["Authorization"] = saved
    assert resp.status_code == 401


def test_health_does_not_require_auth(client):
    saved = client.headers.pop("Authorization")
    try:
        resp = client.get("/health")
    finally:
        client.headers["Authorization"] = saved
    assert resp.status_code == 200


def test_update_lead_qualification_requires_caller_phone_number(client):
    resp = call_tool(client, "update_lead_qualification", {"intent": "buy"})
    assert resp.status_code == 422


def test_update_lead_qualification_creates_contact_and_lead(client):
    resp = call_tool(
        client,
        "update_lead_qualification",
        {"caller_full_name": "Jane Doe", "intent": "buy", "budget_min": 500000, "timeline": "immediate"},
        caller_phone_number="+15125550100",
    )
    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["priority"] == "high"  # urgent timeline + budget + buy intent
    assert result["captured"]["intent"] == "buy"
    assert result["captured"]["budget_min"] == 500000


def test_update_lead_qualification_second_call_same_phone_reuses_contact(client):
    first = call_tool(
        client,
        "update_lead_qualification",
        {"intent": "buy"},
        caller_phone_number="+15125550101",
    )
    second = call_tool(
        client,
        "update_lead_qualification",
        {"timeline": "1-3mo"},
        caller_phone_number="+15125550101",
    )
    assert first.json()["result"]["contact_id"] == second.json()["result"]["contact_id"]
    # No lead_id passed either time -- each call without one creates a new
    # lead row for that contact (a repeat caller without an active
    # in-progress call gets a fresh lead, not silently merged into an old
    # one). The orchestrator is what threads lead_id across turns *within*
    # one call -- see services/orchestrator/orchestrator.py.
    assert first.json()["result"]["lead_id"] != second.json()["result"]["lead_id"]


def test_update_lead_qualification_repeated_calls_with_lead_id(client):
    first = call_tool(
        client,
        "update_lead_qualification",
        {"intent": "sell", "budget_max": 700000},
        caller_phone_number="+15125550102",
    )
    lead_id = first.json()["result"]["lead_id"]
    assert first.json()["result"]["priority"] == "medium"  # budget + real intent, no urgent timeline yet

    second = call_tool(
        client,
        "update_lead_qualification",
        {"timeline": "immediate"},
        caller_phone_number="+15125550102",
        lead_id=lead_id,
    )
    result = second.json()["result"]
    assert result["lead_id"] == lead_id  # same row, not a new one
    assert result["captured"]["intent"] == "sell"  # earlier field preserved via COALESCE
    assert result["captured"]["timeline"] == "immediate"  # new field applied
    assert result["priority"] == "high"  # re-scored with the fuller picture


def test_update_lead_qualification_null_fields_do_not_erase_existing_values(client):
    first = call_tool(
        client,
        "update_lead_qualification",
        {"intent": "rent", "budget_min": 2000},
        caller_phone_number="+15125550103",
    )
    lead_id = first.json()["result"]["lead_id"]

    second = call_tool(
        client,
        "update_lead_qualification",
        {"decision_maker": "solo"},  # intent/budget omitted, not explicitly nulled
        caller_phone_number="+15125550103",
        lead_id=lead_id,
    )
    result = second.json()["result"]["captured"]
    assert result["intent"] == "rent"
    assert result["budget_min"] == 2000
    assert result["decision_maker"] == "solo"


@pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="needs a real Gemini API key")
def test_search_knowledge_base_semantic_match(client):
    """Seeds one real-embedded chunk, then queries with different wording
    to confirm this is genuine semantic search, not a text match."""
    from google import genai
    from google.genai import types

    genai_client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    embedding = (
        genai_client.models.embed_content(
            model="gemini-embedding-001",
            contents="The HOA fee for this property is $200 per month.",
            config=types.EmbedContentConfig(output_dimensionality=768),
        )
        .embeddings[0]
        .values
    )

    async def seed():
        import asyncpg
        from pgvector.asyncpg import register_vector

        conn = await asyncpg.connect(os.environ["DATABASE_URL"])
        await register_vector(conn)
        await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
        await conn.execute("DELETE FROM knowledge_base_chunks WHERE tenant_id = $1", TEST_TENANT)
        await conn.execute(
            "INSERT INTO knowledge_base_chunks (tenant_id, source_type, source_name, content, embedding) "
            "VALUES ($1, 'faq', 'test.txt', $2, $3)",
            TEST_TENANT,
            "The HOA fee for this property is $200 per month.",
            embedding,
        )
        await conn.close()

    asyncio.run(seed())

    resp = call_tool(client, "search_knowledge_base", {"query": "How much are the monthly homeowners association dues?"})
    assert resp.status_code == 200
    # PV-AI-02 (2026-12-11): an envelope flagged untrusted, not a bare list.
    result = resp.json()["result"]
    assert result["untrusted_content"] is True
    assert result["result_count"] > 0
    assert "HOA fee" in result["results"][0]["content"]


def test_search_properties_carries_the_locality_note(client):
    """Inline, so sounding local costs no extra round trip.

    The note is the only source the agent is allowed to state a fact
    about a place from -- the prompt forbids using its own knowledge --
    so if this stops arriving the agent goes quiet about the area rather
    than making something up.
    """
    resp = call_tool(client, "search_properties", {"city": "Austin"})
    assert "Colorado River" in resp.json()["result"]["locality_note"]


def test_locality_note_matches_city_case_insensitively(client):
    """search_properties filters with `city ILIKE`, so a model that sends
    "austin" gets listings; it must get the note too, or the colour
    appears and disappears depending on how the model happened to
    capitalise."""
    resp = call_tool(client, "search_properties", {"city": "austin"})
    assert "Colorado River" in resp.json()["result"]["locality_note"]


def test_no_locality_note_for_a_city_without_one(client):
    """Absent, not empty: an agency that has not written a note for a
    city must leave the agent with nothing to say about it rather than
    something blank to read out."""
    resp = call_tool(client, "search_properties", {"city": "Lubbock"})
    assert "locality_note" not in resp.json()["result"]


def test_no_locality_note_when_no_city_was_asked_for(client):
    """Results span several cities, so there is no one place to be
    colourful about."""
    resp = call_tool(client, "search_properties", {"max_price": 600000})
    assert "locality_note" not in resp.json()["result"]
