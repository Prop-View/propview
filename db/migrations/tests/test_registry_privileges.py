"""
PV-AUTH-06 / PV-LOG-01 (2026-12-11): privilege tests for migration 021.

Runs against a real local Postgres with the migrations applied. Connects
as the real roles -- propview_app (every service), propview_platform_admin
(platform-operator endpoints only) -- because the property under test is
what each role can and cannot do; a superuser connection would pass every
check vacuously.

Run: python -m pytest tests/test_registry_privileges.py -v
"""

import os
import uuid

import asyncpg
import pytest
import pytest_asyncio

SUPERUSER_URL = os.environ.get("DATABASE_URL", "postgresql://localhost/propview_dev")
APP_URL = os.environ.get(
    "APP_DATABASE_URL", "postgresql://propview_app:devpassword@localhost/propview_dev"
)
PLATFORM_URL = os.environ.get(
    "PLATFORM_DATABASE_URL", "postgresql://propview_platform_admin@localhost/propview_dev"
)
TEST_NUMBER = "+15555550142"


def _slug() -> str:
    return f"test-priv-{uuid.uuid4().hex[:16]}"


@pytest_asyncio.fixture
async def admin():
    conn = await asyncpg.connect(SUPERUSER_URL)
    created: list[str] = []
    yield conn, created
    for slug in created:
        await conn.execute("DELETE FROM tenant_phone_numbers WHERE tenant_id = $1", slug)
        await conn.execute("DELETE FROM audit_log WHERE tenant_id = $1", slug)
        await conn.execute("DELETE FROM account_users WHERE tenant_id = $1", slug)
        await conn.execute("DELETE FROM tenants WHERE slug = $1", slug)
    await conn.execute("DELETE FROM tenant_phone_numbers WHERE phone_number = $1", TEST_NUMBER)
    await conn.close()


@pytest_asyncio.fixture
async def app_conn():
    conn = await asyncpg.connect(APP_URL)
    yield conn
    await conn.close()


@pytest_asyncio.fixture
async def platform_conn():
    conn = await asyncpg.connect(PLATFORM_URL)
    yield conn
    await conn.close()


async def _seed_tenant(admin_conn, created, status="active") -> str:
    slug = _slug()
    created.append(slug)
    await admin_conn.execute(
        "INSERT INTO tenants (slug, name, status) VALUES ($1, $1, $2)", slug, status
    )
    return slug


@pytest.mark.parametrize(
    "sql, args",
    [
        ("SELECT public.platform_ensure_tenant($1)", ("test-priv-x",)),
        ("SELECT public.platform_upsert_tenant($1, 'n', 'active', 'starter')", ("test-priv-x",)),
        ("SELECT public.platform_set_tenant_phone_number($1, 'test-priv-x')", (TEST_NUMBER,)),
        ("SELECT public.platform_remove_tenant_phone_number($1)", (TEST_NUMBER,)),
        ("SELECT public.platform_purge_audit_log('test-priv-x', now())", ()),
    ],
)
async def test_app_role_cannot_execute_registry_writers(app_conn, sql, args):
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_conn.execute(sql, *args)


async def test_app_role_keeps_call_path_read_functions(admin, app_conn):
    admin_conn, created = admin
    slug = await _seed_tenant(admin_conn, created)
    await admin_conn.execute(
        "INSERT INTO tenant_phone_numbers (phone_number, tenant_id) VALUES ($1, $2)",
        TEST_NUMBER,
        slug,
    )
    assert await app_conn.fetchval(
        "SELECT public.platform_resolve_tenant_by_phone($1)", TEST_NUMBER
    ) == slug
    active = await app_conn.fetch("SELECT public.platform_list_active_tenants() AS t")
    assert slug in {row["t"] for row in active}
    listed = await app_conn.fetch("SELECT slug FROM public.platform_list_tenants()")
    assert slug in {row["slug"] for row in listed}
    numbers = await app_conn.fetch(
        "SELECT phone_number FROM public.platform_list_tenant_phone_numbers()"
    )
    assert TEST_NUMBER in {row["phone_number"] for row in numbers}


async def test_platform_role_can_write_registry_but_not_read_tenant_data(admin, platform_conn):
    admin_conn, created = admin
    slug = _slug()
    created.append(slug)
    await platform_conn.execute(
        "SELECT public.platform_upsert_tenant($1, 'Priv Test', 'active', 'starter')", slug
    )
    await platform_conn.execute(
        "SELECT public.platform_set_tenant_phone_number($1, $2)", TEST_NUMBER, slug
    )
    assert await admin_conn.fetchval(
        "SELECT tenant_id FROM tenant_phone_numbers WHERE phone_number = $1", TEST_NUMBER
    ) == slug
    assert await platform_conn.fetchval(
        "SELECT public.platform_remove_tenant_phone_number($1)", TEST_NUMBER
    ) is True
    for table in ("contacts", "tenant_settings", "audit_log", "tenants"):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await platform_conn.fetch(f"SELECT 1 FROM {table} LIMIT 1")


async def test_platform_role_is_not_privileged(platform_conn):
    row = await platform_conn.fetchrow(
        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
    )
    assert row["rolsuper"] is False and row["rolbypassrls"] is False


async def test_self_service_register_and_activate_bound_to_scoped_tenant(admin, app_conn):
    admin_conn, created = admin
    slug = _slug()
    other = _slug()
    created.extend([slug, other])
    async with app_conn.transaction():
        await app_conn.execute("SELECT set_config('app.tenant_id', $1, true)", slug)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with app_conn.transaction():
                await app_conn.execute("SELECT public.platform_register_tenant($1, 'x')", other)
        await app_conn.execute("SELECT public.platform_register_tenant($1, 'Mine')", slug)
    assert await admin_conn.fetchval("SELECT status FROM tenants WHERE slug = $1", slug) == "pending"

    pending_other = await _seed_tenant(admin_conn, created, status="pending")
    async with app_conn.transaction():
        await app_conn.execute("SELECT set_config('app.tenant_id', $1, true)", slug)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with app_conn.transaction():
                await app_conn.execute("SELECT public.platform_activate_tenant($1)", pending_other)
        assert await app_conn.fetchval("SELECT public.platform_activate_tenant($1)", slug) is True
    assert await admin_conn.fetchval(
        "SELECT status FROM tenants WHERE slug = $1", pending_other
    ) == "pending"


async def test_suspend_current_tenant_only_touches_scoped_tenant(admin, app_conn):
    admin_conn, created = admin
    target = await _seed_tenant(admin_conn, created)
    bystander = await _seed_tenant(admin_conn, created)
    await admin_conn.execute(
        "INSERT INTO tenant_phone_numbers (phone_number, tenant_id) VALUES ($1, $2)",
        TEST_NUMBER,
        bystander,
    )
    async with app_conn.transaction():
        await app_conn.execute("SELECT set_config('app.tenant_id', $1, true)", target)
        assert await app_conn.fetchval("SELECT public.platform_suspend_current_tenant()") == 0
    assert await admin_conn.fetchval("SELECT status FROM tenants WHERE slug = $1", target) == "suspended"
    assert await admin_conn.fetchval("SELECT status FROM tenants WHERE slug = $1", bystander) == "active"
    assert await admin_conn.fetchval(
        "SELECT tenant_id FROM tenant_phone_numbers WHERE phone_number = $1", TEST_NUMBER
    ) == bystander

    # No tenant in scope -> refused, never "all tenants".
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_conn.fetchval("SELECT public.platform_suspend_current_tenant()")


async def test_audit_log_is_append_only_for_app_role(admin, app_conn):
    admin_conn, created = admin
    slug = await _seed_tenant(admin_conn, created)
    async with app_conn.transaction():
        await app_conn.execute("SELECT set_config('app.tenant_id', $1, true)", slug)
        audit_id = await app_conn.fetchval(
            "INSERT INTO audit_log (tenant_id, action) VALUES ($1, 'test.event') RETURNING id", slug
        )
        assert await app_conn.fetchval("SELECT action FROM audit_log WHERE id = $1", audit_id) == "test.event"
    for statement in (
        "UPDATE audit_log SET action = 'tampered' WHERE id = $1",
        "DELETE FROM audit_log WHERE id = $1",
    ):
        async with app_conn.transaction():
            await app_conn.execute("SELECT set_config('app.tenant_id', $1, true)", slug)
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await app_conn.execute(statement, audit_id)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_conn.execute("TRUNCATE audit_log")
    assert await admin_conn.fetchval("SELECT action FROM audit_log WHERE id = $1", audit_id) == "test.event"


async def test_audit_row_survives_actor_deletion_and_platform_purge_works(admin, app_conn, platform_conn):
    admin_conn, created = admin
    slug = await _seed_tenant(admin_conn, created)
    async with app_conn.transaction():
        await app_conn.execute("SELECT set_config('app.tenant_id', $1, true)", slug)
        user_id = await app_conn.fetchval(
            """
            INSERT INTO account_users (tenant_id, email, display_name, password_hash, role)
            VALUES ($1, 'priv-owner@example.com', 'Owner', 'x', 'owner') RETURNING id
            """,
            slug,
        )
        audit_id = await app_conn.fetchval(
            "INSERT INTO audit_log (tenant_id, actor_user_id, action) VALUES ($1, $2, 'test.actor') RETURNING id",
            slug,
            user_id,
        )
        # Deleting the actor must neither fail nor rewrite the audit row.
        await app_conn.execute("DELETE FROM account_users WHERE id = $1", user_id)
    assert await admin_conn.fetchval(
        "SELECT actor_user_id FROM audit_log WHERE id = $1", audit_id
    ) == user_id

    removed = await platform_conn.fetchval(
        "SELECT public.platform_purge_audit_log($1, now() + interval '1 minute')", slug
    )
    assert removed == 1
    assert await admin_conn.fetchval("SELECT count(*) FROM audit_log WHERE tenant_id = $1", slug) == 0
