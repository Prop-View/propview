# Tenant Data Retention

`retention_scan.py` is a one-shot job that enumerates active tenants through
the restricted platform registry function and applies each tenant's
`tenant_data_retention.retention_days` policy inside `tenant_connection()`.
It clears old interaction transcript text and deletes old structured
conversation turns and tool invocations. Call analytics and consent records
are retained.

Apply database migrations through `015_data_governance.sql`, then configure a
positive retention period for each tenant through the Admin API:

```http
PUT /admin/tenants/{tenant_id}/privacy/retention
Authorization: Bearer <tenant API key>
Content-Type: application/json

{"retention_days": 365}
```

Run the one-shot scan from a scheduler or manually:

```bash
cd services/data-retention
DATABASE_URL=postgresql://propview_app:<password>@<host>/<database> \
  python retention_scan.py
```

No retention interval is invented as a global default: a tenant without an
explicit policy causes the job to fail for that run rather than deleting data
under an undocumented assumption. The registry function enumerates active
tenants without granting the application role broad access to platform tables.

## 2026-12-11: every tenant, every data class (PV-PRIV-06)

The scan now enumerates **all** registry tenants (`platform_list_tenants()`:
active, pending and suspended) and covers interactions transcripts,
conversation turns, tool invocations, compliance events, finished webhook
deliveries and emails (tenant `retention_days`), expired sessions/tokens (30
days), consent records (longer: max(retention_days, 1826 days); a contact's
latest record per purpose is never deleted), and audit_log (7 years, through
the platform-only purge function, only when `PLATFORM_DATABASE_URL` is set).
call_analytics and usage_events are retained (no content). The full table
is in `retention_scan.py`'s docstring. A tenant without a policy is skipped
if it holds no call content, otherwise the run fails before deleting
anything unless `DEFAULT_RETENTION_DAYS` is set.

Also fixed: the previous version called `tenant_registry.list_active_tenant_ids(DATABASE_URL)`,
which resolved to tool-router's zero-argument `get_pool()` and raised
`TypeError` on every run; `pgvector` (needed by tool-router's `db.py`) was
missing from `requirements.txt`.

**Verified 2026-12-11**: `tests/test_retention_scan.py` 5/5 against real
Postgres as `propview_app` (test tenants only -- the tenant list is narrowed
in the test so other local data is never touched). Not scheduled anywhere
yet (still needs Cloud Scheduler or cron).
