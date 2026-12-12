"""Shared asyncpg connection pools for the Tenant Admin API. Same
tenant_connection() pattern as services/tool-router/db.py -- RLS
(PROP-601) is fail-closed, so every query must set app.tenant_id first.

PV-AUTH-06 (2026-12-11): a second, separate pool -- platform_connection()
-- for the platform-operator endpoints only. It connects as
propview_platform_admin (PLATFORM_DATABASE_URL), the only login role that
can EXECUTE the registry WRITE functions (migration 021). The tenant-facing
pool (DATABASE_URL, propview_app) can no longer call them. If
PLATFORM_DATABASE_URL is unset, the operator write endpoints fail closed
with 503 rather than falling back to the app role.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

import asyncpg
from fastapi import HTTPException
from pgvector.asyncpg import register_vector

_pool: asyncpg.Pool | None = None
_platform_pool: asyncpg.Pool | None = None


async def get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        database_url = os.environ.get("DATABASE_URL", "postgresql://localhost/propview_dev")
        # init=register_vector: knowledge_base_chunks.embedding is a pgvector
        # column. Without the codec, binding the embedding list raised
        # DataError, so every real knowledge upload failed (found 2026-12-11
        # while testing PV-PRIV-02; same fix as services/tool-router/db.py).
        _pool = await asyncpg.create_pool(
            database_url, min_size=1, max_size=10, init=register_vector
        )
    return _pool


async def _assert_unprivileged(conn: asyncpg.Connection) -> None:
    privileged = await conn.fetchval(
        "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"
    )
    if privileged:
        raise RuntimeError(
            "PLATFORM_DATABASE_URL must use the propview_platform_admin role, "
            "not a superuser/BYPASSRLS role"
        )


async def get_platform_pool() -> asyncpg.Pool:
    global _platform_pool
    if _platform_pool is None:
        database_url = os.environ.get("PLATFORM_DATABASE_URL")
        if not database_url:
            raise HTTPException(
                status_code=503,
                detail="PLATFORM_DATABASE_URL is not configured; platform registry writes are disabled",
            )
        pool = await asyncpg.create_pool(database_url, min_size=0, max_size=2)
        async with pool.acquire() as conn:
            try:
                await _assert_unprivileged(conn)
            except RuntimeError:
                await pool.close()
                raise
        _platform_pool = pool
    return _platform_pool


async def close_pool() -> None:
    global _pool, _platform_pool
    if _pool is not None:
        await _pool.close()
        _pool = None
    if _platform_pool is not None:
        await _platform_pool.close()
        _platform_pool = None


@asynccontextmanager
async def tenant_connection(tenant_id: str):
    pool = await get_pool()
    async with pool.acquire() as connection:
        async with connection.transaction():
            await connection.execute("SELECT set_config('app.tenant_id', $1, true)", tenant_id)
            yield connection


@asynccontextmanager
async def platform_connection():
    """Connection for the platform-operator registry writers only.

    No app.tenant_id is set: propview_platform_admin holds no tenant-table
    privileges, only EXECUTE on the registry functions."""
    pool = await get_platform_pool()
    async with pool.acquire() as connection:
        async with connection.transaction():
            yield connection
