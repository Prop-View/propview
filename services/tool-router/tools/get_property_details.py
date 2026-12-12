"""get_property_details tool -- named in the Sprint Plan's Sprint 3 feature
list alongside search_properties, though not broken out as its own PROP
ticket. Built alongside search_properties since it shares the same
tool-dispatch infrastructure and is trivial once that exists."""

from __future__ import annotations

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from db import record_to_dict
from tools._untrusted_content import ScreenReport, screen_listing


class GetPropertyDetailsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # BIGSERIAL range: an out-of-range id is a 422 here rather than an
    # asyncpg overflow surfacing as a 500.
    property_id: int = Field(..., ge=1, le=2**63 - 1)


async def get_property_details(connection: asyncpg.Connection, args: GetPropertyDetailsArgs, *, tenant_id: str) -> dict | None:
    row = await connection.fetchrow(
        """
        SELECT id, address, city, state, property_type, status, beds, baths, sqft,
               price, hoa_fee, amenities, floor_plan_url, listing_agent
        FROM properties
        WHERE tenant_id = $1 AND id = $2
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
    return report.apply(screen_listing(record_to_dict(row), report))
