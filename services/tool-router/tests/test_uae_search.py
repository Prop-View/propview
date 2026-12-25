"""Searching by emirate (market AE) against real Postgres.

Run: python -m pytest tests/test_uae_search.py -v
"""

import os
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.search_properties import SearchPropertiesArgs, search_properties

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://propview_app:devpassword@localhost:5433/propview_dev")


@pytest.mark.asyncio
@pytest.mark.parametrize("market, city, found", [
    ("AE", "dubai", 1), ("AE", "Dubai Hills", 1), ("AE", "Sharjah", 0),
    ("US", "dubai", 0), ("US", "Dubai Hills", 1),
])
async def test_emirate_matches_only_in_the_uae_market(market, city, found):
    tenant_id = f"test-uae-{uuid.uuid4().hex[:8]}"
    conn = await asyncpg.connect(DATABASE_URL)
    transaction = conn.transaction()
    await transaction.start()
    try:
        await conn.execute("SELECT set_config('app.tenant_id', $1, true)", tenant_id)
        await conn.execute("INSERT INTO tenant_settings (tenant_id, market) VALUES ($1, $2)", tenant_id, market)
        await conn.execute(
            "INSERT INTO properties (tenant_id, address, city, state, property_type, status, price) "
            "VALUES ($1, 'Villa 14', 'Dubai Hills', 'Dubai', 'house', 'active', 7400000)",
            tenant_id,
        )
        result = await search_properties(conn, SearchPropertiesArgs(city=city), tenant_id=tenant_id)
        assert len(result["results"]) == found
    finally:
        await transaction.rollback()
        await conn.close()
