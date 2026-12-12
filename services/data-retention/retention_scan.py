"""One-shot per-tenant retention job (PV-PRIV-06, extended 2026-12-11).

Covers EVERY tenant in the registry -- active, pending and suspended (a
suspended tenant's call content must age out too; it used to be skipped)
-- and every data class below. All tenant work runs as propview_app
through tenant_connection() (RLS-scoped). Policies are resolved for all
tenants before anything is deleted, so a configuration error deletes
nothing.

Data class                          Rule
----------------------------------  -----------------------------------------
interactions.transcript             cleared after retention_days (row kept:
                                    call metadata, outcome, duration)
conversation_turns                  deleted after retention_days
tool_invocations                    deleted after retention_days
compliance_events (matched text)    deleted after retention_days
webhook_deliveries (finished)       deleted after retention_days
email_outbox (sent/failed)          deleted after retention_days
account_sessions / account_tokens   deleted 30 days after expiry/use/revocation
                                    (AUTH_ARTIFACT_RETENTION_DAYS)
consent_records                     LONGER: max(retention_days,
                                    CONSENT_RETENTION_DAYS=1826 ~ 5 years,
                                    covering the 4-year TCPA limitation period);
                                    a contact's latest record per purpose is
                                    never deleted (it is the live consent state)
call_analytics                      retained: counts/outcome only, no content
usage_events                        retained: billing records (no content)
audit_log                           AUDIT_LOG_RETENTION_DAYS (default 2557 ~ 7y),
                                    only when PLATFORM_DATABASE_URL is set --
                                    audit_log is append-only for propview_app
                                    (migration 021); purge goes through the
                                    platform-only platform_purge_audit_log()
Redis call_context / verification   TTL-bound (4h / 10min / 1h), not this job

Tenants with no tenant_data_retention row: skipped when they hold no call
content; otherwise the run fails before deleting anything, unless
DEFAULT_RETENTION_DAYS is set (then used for them).
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path

import asyncpg
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tool-router"))

load_dotenv()

from db import close_pool, get_pool, tenant_connection  # noqa: E402

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("data_retention")


def _int_env(name: str, default: int | None) -> int | None:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    value = int(raw)
    if value <= 0:
        raise RuntimeError(f"{name} must be a positive number of days")
    return value


CONSENT_RETENTION_DAYS = 1826
AUTH_ARTIFACT_RETENTION_DAYS = 30
AUDIT_LOG_RETENTION_DAYS = 2557

_CONTENT_TABLES = ("interactions", "conversation_turns", "tool_invocations", "compliance_events")


async def _count(connection, sql: str, *args) -> int:
    return await connection.fetchval(f"WITH changed AS ({sql} RETURNING 1) SELECT count(*) FROM changed", *args)


async def _purge_tenant(tenant_id: str, retention_days: int) -> dict[str, int]:
    consent_days = max(retention_days, _int_env("CONSENT_RETENTION_DAYS", CONSENT_RETENTION_DAYS))
    auth_days = _int_env("AUTH_ARTIFACT_RETENTION_DAYS", AUTH_ARTIFACT_RETENTION_DAYS)
    cutoff = "now() - make_interval(days => $2)"
    async with tenant_connection(tenant_id) as connection:
        result = {
            "transcripts_cleared": await _count(
                connection,
                f"UPDATE interactions SET transcript = NULL WHERE tenant_id = $1 AND created_at < {cutoff} AND transcript IS NOT NULL",
                tenant_id, retention_days,
            ),
            "turns_deleted": await _count(
                connection, f"DELETE FROM conversation_turns WHERE tenant_id = $1 AND created_at < {cutoff}",
                tenant_id, retention_days,
            ),
            "tool_invocations_deleted": await _count(
                connection, f"DELETE FROM tool_invocations WHERE tenant_id = $1 AND created_at < {cutoff}",
                tenant_id, retention_days,
            ),
            "compliance_events_deleted": await _count(
                connection, f"DELETE FROM compliance_events WHERE tenant_id = $1 AND created_at < {cutoff}",
                tenant_id, retention_days,
            ),
            "webhook_deliveries_deleted": await _count(
                connection,
                f"DELETE FROM webhook_deliveries WHERE tenant_id = $1 AND status <> 'pending' AND created_at < {cutoff}",
                tenant_id, retention_days,
            ),
            "emails_deleted": await _count(
                connection,
                f"DELETE FROM email_outbox WHERE tenant_id = $1 AND status <> 'pending' AND created_at < {cutoff}",
                tenant_id, retention_days,
            ),
            "sessions_deleted": await _count(
                connection,
                f"""DELETE FROM account_sessions WHERE tenant_id = $1
                    AND COALESCE(revoked_at, expires_at) < {cutoff}""",
                tenant_id, auth_days,
            ),
            "account_tokens_deleted": await _count(
                connection,
                f"""DELETE FROM account_tokens WHERE tenant_id = $1
                    AND COALESCE(used_at, expires_at) < {cutoff}""",
                tenant_id, auth_days,
            ),
            "consent_records_deleted": await _count(
                connection,
                f"""DELETE FROM consent_records AS r WHERE r.tenant_id = $1 AND r.captured_at < {cutoff}
                    AND EXISTS (
                        SELECT 1 FROM consent_records AS newer
                        WHERE newer.tenant_id = r.tenant_id
                          AND newer.contact_id IS NOT DISTINCT FROM r.contact_id
                          AND newer.purpose = r.purpose
                          AND (newer.captured_at, newer.id) > (r.captured_at, r.id)
                    )""",
                tenant_id, consent_days,
            ),
        }
    return result


async def _purge_audit(tenant_ids: list[str]) -> dict[str, int]:
    platform_url = os.environ.get("PLATFORM_DATABASE_URL")
    if not platform_url:
        logger.info("PLATFORM_DATABASE_URL unset: audit_log retention skipped this run")
        return {}
    days = _int_env("AUDIT_LOG_RETENTION_DAYS", AUDIT_LOG_RETENTION_DAYS)
    connection = await asyncpg.connect(platform_url)
    try:
        return {
            tenant_id: await connection.fetchval(
                "SELECT public.platform_purge_audit_log($1, now() - make_interval(days => $2))",
                tenant_id, days,
            )
            for tenant_id in tenant_ids
        }
    finally:
        await connection.close()


async def _list_tenants() -> list[tuple[str, str]]:
    pool = await get_pool()
    async with pool.acquire() as connection:
        rows = await connection.fetch("SELECT slug, status FROM public.platform_list_tenants()")
    return [(row["slug"], row["status"]) for row in rows]


async def _holds_call_content(tenant_id: str) -> bool:
    async with tenant_connection(tenant_id) as connection:
        for table in _CONTENT_TABLES:
            if await connection.fetchval(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE tenant_id = $1)", tenant_id):
                return True
    return False


async def run_retention_scan() -> dict[str, dict[str, int]]:
    if not os.environ.get("DATABASE_URL"):
        raise RuntimeError("DATABASE_URL is required for data retention")
    default_days = _int_env("DEFAULT_RETENTION_DAYS", None)

    tenants = await _list_tenants()
    if not tenants:
        logger.info("No tenants; no retention work was needed")
        return {}

    policies: dict[str, int] = {}
    missing: list[str] = []
    for tenant_id, _status in tenants:
        async with tenant_connection(tenant_id) as connection:
            retention_days = await connection.fetchval(
                "SELECT retention_days FROM tenant_data_retention WHERE tenant_id = $1", tenant_id
            )
        if retention_days is not None:
            policies[tenant_id] = retention_days
        elif default_days is not None:
            policies[tenant_id] = default_days
        elif await _holds_call_content(tenant_id):
            missing.append(tenant_id)
        else:
            logger.info("Tenant %s has no policy and no call content; skipped", tenant_id)

    if missing:
        raise RuntimeError(
            "No retention policy configured for tenant(s) holding call content: "
            + ", ".join(missing)
            + "; no data was deleted"
        )

    results: dict[str, dict[str, int]] = {}
    for tenant_id, retention_days in policies.items():
        results[tenant_id] = await _purge_tenant(tenant_id, retention_days)
        logger.info("Retention completed for tenant %s: %s", tenant_id, results[tenant_id])
    for tenant_id, removed in (await _purge_audit([t for t, _ in tenants])).items():
        results.setdefault(tenant_id, {})["audit_rows_deleted"] = removed
    return results


async def _main() -> None:
    try:
        await run_retention_scan()
    finally:
        await close_pool()


if __name__ == "__main__":
    asyncio.run(_main())
