"""PV-PRIV-06 (2026-12-11): retention scan against a real local Postgres,
as the propview_app role. Only test tenants are scanned: the tenant list is
narrowed to them so a run never touches other local data."""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DATABASE_URL", "postgresql://propview_app:devpassword@localhost/propview_dev")
os.environ.setdefault("PLATFORM_DATABASE_URL", "postgresql://propview_platform_admin@localhost/propview_dev")
SUPERUSER_URL = os.environ.get("SUPERUSER_DATABASE_URL", "postgresql://localhost/propview_dev")

import retention_scan  # noqa: E402
from db import close_pool, tenant_connection  # noqa: E402


@pytest.fixture(autouse=True)
async def _pool_per_test():
    yield
    await close_pool()


@pytest.fixture
async def tenants(monkeypatch):
    created: list[tuple[str, str]] = []
    admin = await asyncpg.connect(SUPERUSER_URL)

    async def make(status: str) -> str:
        slug = f"test-ret-{uuid.uuid4().hex[:12]}"
        await admin.execute("INSERT INTO tenants (slug, name, status) VALUES ($1, $1, $2)", slug, status)
        created.append((slug, status))
        return slug

    async def listed():
        return list(created)

    monkeypatch.setattr(retention_scan, "_list_tenants", listed)
    yield make
    for slug, _ in created:
        for table in ("conversation_turns", "tool_invocations", "compliance_events", "consent_records",
                      "interactions", "contacts", "tenant_data_retention", "account_sessions",
                      "account_tokens", "account_users", "audit_log"):
            await admin.execute(f"DELETE FROM {table} WHERE tenant_id = $1", slug)
        await admin.execute("DELETE FROM tenants WHERE slug = $1", slug)
    await admin.close()


async def _seed(tenant_id: str, days_old: int, retention_days: int | None = 30) -> None:
    age = f"now() - interval '{days_old} days'"
    async with tenant_connection(tenant_id) as conn:
        if retention_days is not None:
            await conn.execute(
                "INSERT INTO tenant_data_retention (tenant_id, retention_days) VALUES ($1, $2)", tenant_id, retention_days
            )
        contact = await conn.fetchval(
            "INSERT INTO contacts (tenant_id, phone_number) VALUES ($1, '+15555550191') RETURNING id", tenant_id
        )
        await conn.execute(
            f"INSERT INTO interactions (tenant_id, contact_id, call_id, transcript, created_at) VALUES ($1, $2, 'c-old', 'old words', {age})",
            tenant_id, contact,
        )
        await conn.execute(
            "INSERT INTO interactions (tenant_id, contact_id, call_id, transcript) VALUES ($1, $2, 'c-new', 'new words')",
            tenant_id, contact,
        )
        await conn.execute(
            f"INSERT INTO conversation_turns (tenant_id, call_id, turn_index, speaker, text, timestamp_ms, created_at) VALUES ($1, 'c-old', 0, 'caller', 'x', 0, {age})",
            tenant_id,
        )
        await conn.execute(
            f"INSERT INTO tool_invocations (tenant_id, call_id, tool_name, created_at) VALUES ($1, 'c-old', 't', {age})", tenant_id
        )
        await conn.execute(
            f"INSERT INTO compliance_events (tenant_id, call_id, speaker, matched_text, created_at) VALUES ($1, 'c-old', 'caller', 'x', {age})",
            tenant_id,
        )
        # Consent: an old superseded record and the old-but-latest one.
        for granted, when in ((True, "now() - interval '2000 days'"), (False, "now() - interval '1900 days'")):
            await conn.execute(
                f"INSERT INTO consent_records (tenant_id, contact_id, purpose, granted, capture_method, captured_at) VALUES ($1, $2, 'marketing', $3, 'other', {when})",
                tenant_id, contact, granted,
            )
        user = await conn.fetchval(
            "INSERT INTO account_users (tenant_id, email, display_name, password_hash, role) VALUES ($1, 'ret@example.com', 'R', 'x', 'owner') RETURNING id",
            tenant_id,
        )
        await conn.execute(
            "INSERT INTO account_sessions (tenant_id, user_id, token_hash, expires_at) VALUES ($1, $2, $3, now() - interval '40 days')",
            tenant_id, user, uuid.uuid4().hex,
        )


async def _state(tenant_id: str) -> dict:
    async with tenant_connection(tenant_id) as conn:
        return {
            "old_transcript": await conn.fetchval("SELECT transcript FROM interactions WHERE tenant_id = $1 AND call_id = 'c-old'", tenant_id),
            "new_transcript": await conn.fetchval("SELECT transcript FROM interactions WHERE tenant_id = $1 AND call_id = 'c-new'", tenant_id),
            "turns": await conn.fetchval("SELECT count(*) FROM conversation_turns WHERE tenant_id = $1", tenant_id),
            "tools": await conn.fetchval("SELECT count(*) FROM tool_invocations WHERE tenant_id = $1", tenant_id),
            "compliance": await conn.fetchval("SELECT count(*) FROM compliance_events WHERE tenant_id = $1", tenant_id),
            "consents": [r["granted"] for r in await conn.fetch("SELECT granted FROM consent_records WHERE tenant_id = $1 ORDER BY id", tenant_id)],
            "sessions": await conn.fetchval("SELECT count(*) FROM account_sessions WHERE tenant_id = $1", tenant_id),
        }


async def test_all_data_classes_purged_for_active_and_suspended(tenants):
    active = await tenants("active")
    suspended = await tenants("suspended")
    for tenant_id in (active, suspended):
        await _seed(tenant_id, days_old=60)
    results = await retention_scan.run_retention_scan()
    assert set(results) == {active, suspended}
    for tenant_id in (active, suspended):
        assert await _state(tenant_id) == {
            "old_transcript": None,
            "new_transcript": "new words",
            "turns": 0,
            "tools": 0,
            "compliance": 0,
            "consents": [False],  # superseded old row gone, latest kept
            "sessions": 0,
        }


async def test_recent_data_and_young_consent_are_kept(tenants):
    tenant_id = await tenants("active")
    await _seed(tenant_id, days_old=5)
    await retention_scan.run_retention_scan()
    state = await _state(tenant_id)
    assert state["old_transcript"] == "old words" and state["turns"] == 1 and state["compliance"] == 1


async def test_consent_retention_never_shorter_than_tenant_policy(tenants, monkeypatch):
    tenant_id = await tenants("active")
    await _seed(tenant_id, days_old=60, retention_days=2500)
    await retention_scan.run_retention_scan()
    assert (await _state(tenant_id))["consents"] == [True, False]


async def test_missing_policy_fails_closed_only_when_content_exists(tenants, monkeypatch):
    monkeypatch.delenv("DEFAULT_RETENTION_DAYS", raising=False)
    empty = await tenants("suspended")
    skipped = await retention_scan.run_retention_scan()
    assert "turns_deleted" not in skipped.get(empty, {})  # nothing held: skipped
    holder = await tenants("active")
    await _seed(holder, days_old=60, retention_days=None)
    with pytest.raises(RuntimeError, match=holder):
        await retention_scan.run_retention_scan()
    assert (await _state(holder))["turns"] == 1  # nothing deleted
    monkeypatch.setenv("DEFAULT_RETENTION_DAYS", "30")
    results = await retention_scan.run_retention_scan()
    assert results[holder]["turns_deleted"] == 1
    assert results[empty]["turns_deleted"] == 0  # default now applies to it too


async def test_audit_log_purged_through_platform_function(tenants, monkeypatch):
    tenant_id = await tenants("active")
    await _seed(tenant_id, days_old=60)
    admin = await asyncpg.connect(SUPERUSER_URL)
    try:
        await admin.execute(
            "INSERT INTO audit_log (tenant_id, action, created_at) VALUES ($1, 'old', now() - interval '3000 days'), ($1, 'new', now())",
            tenant_id,
        )
        results = await retention_scan.run_retention_scan()
        assert results[tenant_id]["audit_rows_deleted"] == 1
        assert [r["action"] for r in await admin.fetch("SELECT action FROM audit_log WHERE tenant_id = $1", tenant_id)] == ["new"]
    finally:
        await admin.close()
