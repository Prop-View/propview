"""Shared test environment defaults for admin-api.

PV-AUTH-06 (2026-12-11): platform-operator registry writes go through a
separate login role (propview_platform_admin, migration 021) via
PLATFORM_DATABASE_URL. Default it to the same host/port/database as
DATABASE_URL so a plain local run needs no extra configuration.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit, urlunsplit


def _platform_url_from(database_url: str) -> str:
    parts = urlsplit(database_url)
    host = parts.hostname or "localhost"
    netloc = "propview_platform_admin@" + host + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


os.environ.setdefault(
    "PLATFORM_DATABASE_URL",
    _platform_url_from(os.environ.get("DATABASE_URL", "postgresql://localhost/propview_dev")),
)
# Rate-limit budgets are read once at import (rate_limit.py), so the
# first test module to import main.py fixes them for the whole run. Set the
# generous test budgets here, before any test module is collected, so the
# result does not depend on file order. Tests that exercise a limit
# monkeypatch it explicitly.
for _name in (
    "RATE_LIMIT_AUTH_REQUESTS_PER_WINDOW",
    "RATE_LIMIT_ADMIN_REQUESTS_PER_WINDOW",
    "RATE_LIMIT_DASHBOARD_REQUESTS_PER_WINDOW",
    "RATE_LIMIT_PROVISION_REQUESTS_PER_WINDOW",
):
    os.environ.setdefault(_name, "10000")
# Deterministic test-only key for anything encrypted at rest (TOTP secrets,
# webhook secrets). Same value test_admin_api.py already uses.
os.environ.setdefault("ENCRYPTION_KEY", "FG6ZzLBZnosF1kPSMHKpkDwpdPrinkzVBQ5I9CdMHEE=")


async def purge_test_audit_rows(tenant_id: str) -> None:
    """audit_log is append-only for propview_app (PV-LOG-01). Test cleanup
    removes a test tenant's audit rows through the platform-only SECURITY
    DEFINER purge function instead of a direct DELETE."""
    import asyncpg

    conn = await asyncpg.connect(os.environ["PLATFORM_DATABASE_URL"])
    try:
        await conn.fetchval(
            "SELECT public.platform_purge_audit_log($1, now() + interval '1 minute')", tenant_id
        )
    finally:
        await conn.close()
