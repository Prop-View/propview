"""
PROP-304: search_properties tool -- schema + parameterized SQL execution.

SQL injection prevention (PROP-307): column names and SQL structure are
fixed strings this code controls; every user-supplied VALUE goes through
asyncpg's $n positional parameters (true wire-protocol parameterization,
not string escaping), never concatenated into the query text. Enum-like
fields are additionally constrained by Pydantic's Literal type, which
rejects invalid values before a query is ever built.
"""

from __future__ import annotations

from typing import Literal

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from db import record_to_dict
from tools._projects import PROJECT_COLUMNS, PROJECT_JOIN, attach_project, screen_permit
from tools._untrusted_content import MAX_LOCALITY_NOTE_CHARS, ScreenReport, screen_listing, screen_text

# Returns {"results": [...], "result_count": N}, plus "available_inventory"
# when N is 0. The wrapper (rather than a bare list) exists so an empty
# search can carry *why* it was empty -- see _available_inventory.

# Must cover every value the `properties` table actually carries, or those
# rows become unreachable by type: `commercial` was missing, so the 11
# commercial listings in the seeded dataset could never be filtered to.
# `land` is kept even though the current seed has none -- an agency that
# sells plots is a real case, and the enum describes what the schema
# supports, not what one tenant happens to stock. Making a type the caller
# asks for *searchable* is this enum's job; telling the agent that nothing
# of that type exists is the empty-result payload's job.
PropertyType = Literal["house", "condo", "townhouse", "land", "commercial"]
PropertyStatus = Literal["active", "pending", "sold", "off_market"]
# Migration 024. Off-plan: sold by a developer before or during
# construction, handed over later, paid for in milestones.
CompletionStatus = Literal["ready", "off_plan"]


class SearchPropertiesArgs(BaseModel):
    # PV-AI-05: unknown keys are a 422, not silently ignored, and every
    # field is bounded.
    model_config = ConfigDict(extra="forbid")

    city: str | None = Field(None, max_length=100)
    property_type: PropertyType | None = None
    min_beds: int | None = Field(None, ge=0, le=20)
    max_beds: int | None = Field(None, ge=0, le=20)
    min_baths: float | None = Field(None, ge=0, le=20)
    min_price: float | None = Field(None, ge=0, le=1_000_000_000)
    max_price: float | None = Field(None, ge=0, le=1_000_000_000)
    status: PropertyStatus = "active"
    completion_status: CompletionStatus | None = Field(
        None,
        description="'ready' for a finished home available now, 'off_plan' for one bought from the "
        "developer before or during construction. Leave out when the caller has not said.",
    )
    handover_by_year: int | None = Field(
        None,
        ge=2000,
        le=2100,
        description="Off-plan only: the latest year the caller will accept for handover. "
        "Listings with no handover estimate are left out when this is set.",
    )
    limit: int = Field(10, ge=1, le=50)


async def _available_inventory(connection: asyncpg.Connection, tenant_id: str) -> dict:
    """What this tenant actually stocks, for an agent that just found nothing.

    An empty `results` list is indistinguishable from "wrong city", "wrong
    type" and "we carry nothing of the kind" -- on a real call the agent
    responded to six consecutive empty results by trying six different
    cities while never questioning a `property_type=land` filter the
    inventory could never satisfy, and the caller heard six apologies.

    Returned only when a search comes back empty, so a successful search
    does not pay for this on every turn.
    """
    rows = await connection.fetch(
        """
        SELECT property_type, city, completion_status
        FROM properties
        WHERE tenant_id = $1 AND status = 'active'
        """,
        tenant_id,
    )
    return {
        "property_types": sorted({r["property_type"] for r in rows if r["property_type"]}),
        "cities": sorted({r["city"] for r in rows if r["city"]}),
        # A caller asking for off-plan at an agency that only lists ready
        # homes (or the reverse) is a dead end the agent should name.
        "completion_statuses": sorted({r["completion_status"] for r in rows if r["completion_status"]}),
    }


async def _locality_note(connection: asyncpg.Connection, tenant_id: str, city: str) -> str | None:
    """One factual line about the city, for the agent to sound local with.

    Returned inline here rather than behind a tool of its own because
    the agent is already waiting on this query -- a second round trip
    purely for small talk is not where to spend latency we are already
    over budget on (CLAUDE.md s8).

    Matched case-insensitively to agree with the `city ILIKE` filter
    above: a model that sends "round rock" must get the same note as one
    that sends "Round Rock".
    """
    return await connection.fetchval(
        """
        SELECT notes FROM localities
        WHERE tenant_id = $1 AND lower(city) = lower($2)
        LIMIT 1
        """,
        tenant_id,
        city,
    )


async def search_properties(connection: asyncpg.Connection, args: SearchPropertiesArgs, *, tenant_id: str) -> dict:
    conditions = ["p.tenant_id = $1", "p.status = $2"]
    params: list = [tenant_id, args.status]

    def add(condition_column_expr: str, value) -> None:
        params.append(value)
        conditions.append(f"{condition_column_expr} ${len(params)}")

    if args.city:
        # UAE listings carry the community in `city` ("Dubai Hills") and the
        # emirate in `state` ("Dubai"), and callers ask for either. Without
        # this the agent told a caller there were no villas in Dubai while
        # one was listed in Dubai Hills (live run, 2026-12-17). Only for that
        # market: in the US it would make "New York" match the whole state.
        params.append(args.city)
        conditions.append(
            f"(p.city ILIKE ${len(params)} OR (p.state ILIKE ${len(params)} AND EXISTS ("
            "SELECT 1 FROM tenant_settings ts WHERE ts.tenant_id = $1 AND ts.market = 'AE')))"
        )
    if args.property_type:
        add("p.property_type =", args.property_type)
    if args.min_beds is not None:
        add("p.beds >=", args.min_beds)
    if args.max_beds is not None:
        add("p.beds <=", args.max_beds)
    if args.min_baths is not None:
        add("p.baths >=", args.min_baths)
    if args.min_price is not None:
        add("p.price >=", args.min_price)
    if args.max_price is not None:
        add("p.price <=", args.max_price)
    if args.completion_status:
        add("p.completion_status =", args.completion_status)
    if args.handover_by_year is not None:
        # Handover by the end of that year. A ready home is already handed
        # over, so it satisfies any deadline; an off-plan unit with no
        # estimate does not, because nothing says it will make it.
        params.append(args.handover_by_year)
        conditions.append(
            f"(p.completion_status = 'ready' OR "
            f"(pr.expected_handover IS NOT NULL AND EXTRACT(YEAR FROM pr.expected_handover) <= ${len(params)}))"
        )

    params.append(args.limit)
    query = f"""
        SELECT p.id, p.address, p.city, p.state, p.property_type, p.beds, p.baths, p.sqft,
               p.price, p.hoa_fee, p.amenities, p.completion_status, p.advertising_permit,
               {PROJECT_COLUMNS}
        FROM properties p
        {PROJECT_JOIN}
        WHERE {' AND '.join(conditions)}
        ORDER BY p.price ASC
        LIMIT ${len(params)}
    """

    rows = await connection.fetch(query, *params)
    # PV-AI-02: amenities/address are typed in by people outside the call.
    report = ScreenReport(tool="search_properties", tenant_id=tenant_id)
    results = [
        attach_project(screen_permit(screen_listing(record_to_dict(row), report), report), report)
        for row in rows
    ]
    payload: dict = {"results": results, "result_count": len(results)}
    if not results:
        # Give the model something to redirect with instead of apologising.
        payload["available_inventory"] = await _available_inventory(connection, tenant_id)

    # Only when the caller named a city. Without one the results span
    # several, and there is no single place to be colourful about.
    if args.city:
        note = screen_text(
            await _locality_note(connection, tenant_id, args.city),
            max_chars=MAX_LOCALITY_NOTE_CHARS,
            report=report,
            field_name="locality_note",
        )
        if note:
            payload["locality_note"] = note
    return report.apply(payload)
