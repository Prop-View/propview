"""get_property_details tool -- named in the Sprint Plan's Sprint 3 feature
list alongside search_properties, though not broken out as its own PROP
ticket. Built alongside search_properties since it shares the same
tool-dispatch infrastructure and is trivial once that exists."""

from __future__ import annotations

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from db import record_to_dict
from tools._projects import PROJECT_COLUMNS, PROJECT_JOIN, attach_project, screen_permit
from tools._untrusted_content import ScreenReport, screen_listing


class GetPropertyDetailsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # BIGSERIAL range: an out-of-range id is a 422 here rather than an
    # asyncpg overflow surfacing as a 500.
    property_id: int = Field(..., ge=1, le=2**63 - 1)


async def get_property_details(connection: asyncpg.Connection, args: GetPropertyDetailsArgs, *, tenant_id: str) -> dict | None:
    row = await connection.fetchrow(
        f"""
        SELECT p.id, p.address, p.city, p.state, p.property_type, p.status, p.beds, p.baths, p.sqft,
               p.price, p.hoa_fee, p.amenities, p.floor_plan_url, p.listing_agent,
               p.completion_status, p.advertising_permit,
               {PROJECT_COLUMNS}
        FROM properties p
        {PROJECT_JOIN}
        WHERE p.tenant_id = $1 AND p.id = $2
        """,
        tenant_id,
        args.property_id,
    )
    if row is None:
        return None
    # PV-AI-02: same screening and envelope as search_properties. The flag
    # sits alongside the listing's own keys so existing readers of
    # `price`, `address`, ... are unaffected.
    report = ScreenReport(tool="get_property_details", tenant_id=tenant_id)
    listing = screen_permit(screen_listing(record_to_dict(row), report), report)
    return report.apply(attach_project(listing, report))
