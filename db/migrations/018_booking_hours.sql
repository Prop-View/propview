-- Per-weekday bookable hours for site visits.
--
-- business_hours_start_hour/business_hours_end_hour (005/011) express one
-- window applied to every day of the week, including Sunday, so
-- find_open_slots would cheerfully offer a caller 9am Sunday. A real
-- estate agent works Saturdays and not Sundays, or takes Mondays off --
-- a single pair cannot say that.
--
-- JSONB on the existing row rather than a new table: this is at most
-- seven entries of configuration per tenant, never queried across
-- tenants, and keeping it here means no new RLS policy (section 2 of
-- CLAUDE.md) and no join on the booking path, which is already over its
-- latency target.
--
-- Shape, validated in admin-api (TenantSettingsRequest) and read by
-- tool-router/tools/_tenant_settings.py:
--
--   {"mon": {"start": 9, "end": 17},
--    ...
--    "sat": {"start": 10, "end": 14},
--    "sun": null}
--
-- null for a day means closed. A missing key means closed too, so a
-- partial object is legal and says only what the agent actually works.
-- Hours are whole numbers in the tenant's own time_zone, matching the
-- existing columns.
--
-- Deliberately ONE window per day. Split shifts (a lunch break, or
-- mornings-and-evenings-only) would need a list of windows per day and
-- were explicitly out of scope for this round -- adding them later is a
-- shape change to this same column, not a new one.
--
-- Authority: when this is non-null it wins outright for booking. When it
-- is null, booking falls back to the two integer columns, so every
-- tenant configured before this migration keeps its current behaviour.
-- The integer columns are NOT deprecated by this -- they remain the
-- general "the business is open" notion.

ALTER TABLE tenant_settings
    ADD COLUMN IF NOT EXISTS booking_hours JSONB;

COMMENT ON COLUMN tenant_settings.booking_hours IS
    'Per-weekday bookable windows for site visits: {"mon": {"start": 9, "end": 17}, "sun": null}. '
    'Null/missing day = closed. Null column = fall back to business_hours_start_hour/end_hour. '
    'Hours are in the tenant''s time_zone.';
