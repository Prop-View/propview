-- PV-AUTH-06 / PV-LOG-01 (2026-12-11): database least privilege.
--
-- Before this migration the application role (propview_app) -- used by
-- every service on every request -- could EXECUTE the SECURITY DEFINER
-- registry WRITE functions from 011 with no authorization of its own:
-- any SQL reachable as propview_app could re-point any tenant's inbound
-- phone number, or create/activate/suspend any tenant. It could also
-- UPDATE/DELETE audit_log, so the audit trail was mutable by the very
-- code it audits, and tenant deletion wiped it.
--
-- After it:
--   * The four operator-only registry writers (ensure/upsert tenant,
--     set/remove phone number) are executable only by the NOLOGIN group
--     role propview_platform. admin-api's platform-operator endpoints reach
--     them through a SEPARATE login role, propview_platform_admin (member of
--     propview_platform), via PLATFORM_DATABASE_URL. Tenant-facing code
--     never holds that credential.
--   * The call path keeps exactly what it uses: resolve-by-phone and the
--     list functions (services/orchestrator/tenant_registry.py).
--   * Self-service signup keeps platform_register_tenant /
--     platform_activate_tenant, but both now refuse any slug other than the
--     one the current transaction is RLS-scoped to (app.tenant_id), so a
--     propview_app session scoped to tenant A cannot register/activate B.
--   * Tenant self-deletion (DELETE /privacy/data) no longer needs the
--     operator writers: platform_suspend_current_tenant() suspends only the
--     RLS-scoped tenant and unassigns only its numbers.
--   * audit_log is INSERT/SELECT-only for propview_app, survives tenant and
--     user deletion (the actor FK -- whose ON DELETE SET NULL was itself an
--     UPDATE of audit rows -- is dropped; actor_user_id stays as a plain
--     historical id), and can be purged only by the SECURITY DEFINER
--     platform_purge_audit_log(), executable by propview_platform alone.
--
-- propview_platform_admin is created WITHOUT a password. Local trust auth
-- (Homebrew Postgres) lets it connect as-is; anywhere password auth is
-- enforced, set the password from the secret manager:
--   ALTER ROLE propview_platform_admin PASSWORD '<from secret manager>';
-- Deliberately not hardcoded here (000's 'devpassword' is the anti-pattern
-- this control calls out).

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'propview_platform') THEN
        CREATE ROLE propview_platform NOLOGIN NOSUPERUSER NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'propview_platform_admin') THEN
        CREATE ROLE propview_platform_admin LOGIN NOSUPERUSER NOBYPASSRLS
            NOCREATEDB NOCREATEROLE INHERIT;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'propview_audit_purger') THEN
        CREATE ROLE propview_audit_purger NOLOGIN NOSUPERUSER NOBYPASSRLS;
    END IF;
END $$;

GRANT propview_platform TO propview_platform_admin;

DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO propview_platform_admin', current_database());
END $$;
GRANT USAGE ON SCHEMA public TO propview_platform, propview_audit_purger;

-- 1. Operator-only registry writers.
REVOKE EXECUTE ON FUNCTION public.platform_ensure_tenant(TEXT) FROM propview_app;
REVOKE EXECUTE ON FUNCTION public.platform_upsert_tenant(TEXT, TEXT, TEXT, TEXT) FROM propview_app;
REVOKE EXECUTE ON FUNCTION public.platform_set_tenant_phone_number(TEXT, TEXT) FROM propview_app;
REVOKE EXECUTE ON FUNCTION public.platform_remove_tenant_phone_number(TEXT) FROM propview_app;

GRANT EXECUTE ON FUNCTION public.platform_ensure_tenant(TEXT) TO propview_platform;
GRANT EXECUTE ON FUNCTION public.platform_upsert_tenant(TEXT, TEXT, TEXT, TEXT) TO propview_platform;
GRANT EXECUTE ON FUNCTION public.platform_set_tenant_phone_number(TEXT, TEXT) TO propview_platform;
GRANT EXECUTE ON FUNCTION public.platform_remove_tenant_phone_number(TEXT) TO propview_platform;
GRANT EXECUTE ON FUNCTION public.platform_list_tenants() TO propview_platform;
GRANT EXECUTE ON FUNCTION public.platform_list_tenant_phone_numbers() TO propview_platform;
GRANT EXECUTE ON FUNCTION public.platform_list_active_tenants() TO propview_platform;
GRANT EXECUTE ON FUNCTION public.platform_resolve_tenant_by_phone(TEXT) TO propview_platform;

-- 2. Self-service functions: bound to the RLS-scoped tenant.
-- CREATE OR REPLACE keeps the existing owner (propview_registry_owner) and
-- the existing EXECUTE grants.
CREATE OR REPLACE FUNCTION public.platform_register_tenant(p_slug TEXT, p_name TEXT)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_slug IS DISTINCT FROM current_setting('app.tenant_id', true) THEN
        RAISE EXCEPTION 'tenant registration must be scoped to the same tenant'
            USING ERRCODE = '42501';
    END IF;
    IF p_slug !~ '^[a-z0-9][a-z0-9-]{0,62}$'
       OR NULLIF(btrim(p_name), '') IS NULL THEN
        RAISE EXCEPTION 'invalid tenant identity' USING ERRCODE = '22023';
    END IF;
    INSERT INTO public.tenants (slug, name, status, plan)
    VALUES (p_slug, btrim(p_name), 'pending', 'starter');
END;
$$;

CREATE OR REPLACE FUNCTION public.platform_activate_tenant(p_slug TEXT)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    changed INTEGER;
BEGIN
    IF p_slug IS DISTINCT FROM current_setting('app.tenant_id', true) THEN
        RAISE EXCEPTION 'tenant activation must be scoped to the same tenant'
            USING ERRCODE = '42501';
    END IF;
    UPDATE public.tenants
    SET status = 'active', updated_at = now()
    WHERE slug = p_slug AND status = 'pending';
    GET DIAGNOSTICS changed = ROW_COUNT;
    RETURN changed > 0;
END;
$$;

-- 3. Tenant self-suspension for DELETE /privacy/data.
CREATE OR REPLACE FUNCTION public.platform_suspend_current_tenant()
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_slug TEXT := NULLIF(current_setting('app.tenant_id', true), '');
    removed INTEGER;
BEGIN
    IF v_slug IS NULL THEN
        RAISE EXCEPTION 'no tenant in scope' USING ERRCODE = '42501';
    END IF;
    UPDATE public.tenants SET status = 'suspended', updated_at = now() WHERE slug = v_slug;
    DELETE FROM public.tenant_phone_numbers WHERE tenant_id = v_slug;
    GET DIAGNOSTICS removed = ROW_COUNT;
    RETURN removed;
END;
$$;

ALTER FUNCTION public.platform_suspend_current_tenant() OWNER TO propview_registry_owner;
REVOKE ALL ON FUNCTION public.platform_suspend_current_tenant() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.platform_suspend_current_tenant() TO propview_app;

-- 4. Append-only audit log for the application role.
ALTER TABLE audit_log DROP CONSTRAINT IF EXISTS audit_log_actor_user_id_fkey;
REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM propview_app;
GRANT SELECT, INSERT ON audit_log TO propview_app;

GRANT SELECT, DELETE ON audit_log TO propview_audit_purger;

CREATE OR REPLACE FUNCTION public.platform_purge_audit_log(
    p_tenant_id TEXT,
    p_older_than TIMESTAMPTZ
)
RETURNS BIGINT
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    removed BIGINT;
BEGIN
    IF NULLIF(btrim(p_tenant_id), '') IS NULL OR p_older_than IS NULL THEN
        RAISE EXCEPTION 'tenant and cutoff are required' USING ERRCODE = '22023';
    END IF;
    -- audit_log has FORCE ROW LEVEL SECURITY; scope this transaction to the
    -- one tenant being purged so the tenant_isolation policy still applies.
    PERFORM set_config('app.tenant_id', p_tenant_id, true);
    DELETE FROM public.audit_log
    WHERE tenant_id = p_tenant_id AND created_at < p_older_than;
    GET DIAGNOSTICS removed = ROW_COUNT;
    RETURN removed;
END;
$$;

ALTER FUNCTION public.platform_purge_audit_log(TEXT, TIMESTAMPTZ) OWNER TO propview_audit_purger;
REVOKE ALL ON FUNCTION public.platform_purge_audit_log(TEXT, TIMESTAMPTZ) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.platform_purge_audit_log(TEXT, TIMESTAMPTZ) TO propview_platform;
