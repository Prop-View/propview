-- UAE launch (2026-12-20): off-plan projects, advertising permits and the
-- brokerage licence number. See docs/uae/UAE_LAUNCH.md.
--
-- Off-plan means buying from a developer before or during construction:
-- the unit often has only a project and a unit number, it is handed over
-- at a future date, and it is paid for in milestone instalments. Those
-- facts belong to the project (every unit in a tower shares the handover
-- date, construction progress and payment plan), so they go on `projects`,
-- which has existed since 001 and already carries `developer`.
--
-- All new columns are nullable or defaulted, so existing tenants and the
-- US market are untouched: a listing is 'ready' unless someone says
-- otherwise.

ALTER TABLE projects
    -- Dubai Land Department project number. Shown on DLD's project
    -- status pages; how a broker or caller checks the project is registered.
    ADD COLUMN IF NOT EXISTS dld_project_number TEXT,
    -- DLD's own project statuses. 'on_hold' and 'cancelled' are kept so the
    -- agent can say so rather than describe a stalled project as live.
    ADD COLUMN IF NOT EXISTS construction_status TEXT,
    -- Law 8/2007: a developer must sell off-plan through a project escrow
    -- account, and buyers pay into it. NULL = not entered. The agent may
    -- mention escrow only when this is true.
    ADD COLUMN IF NOT EXISTS escrow_account_registered BOOLEAN,
    -- Completion as last published (DLD/RERA inspections), and the date it
    -- was published, so the agent can say "about 40 percent, as of March"
    -- rather than present a stale number as current.
    ADD COLUMN IF NOT EXISTS completion_percent NUMERIC(5,2),
    ADD COLUMN IF NOT EXISTS completion_as_of DATE,
    -- The developer's estimate. The agent presents it as an estimate.
    ADD COLUMN IF NOT EXISTS expected_handover DATE,
    -- Ordered milestones, e.g.
    --   [{"milestone": "On booking", "percent": 20},
    --    {"milestone": "At 40% construction", "percent": 10},
    --    {"milestone": "On handover", "percent": 40},
    --    {"milestone": "12 months after handover", "percent": 30}]
    -- Shape and the 100% total are validated by the Admin API at write time.
    ADD COLUMN IF NOT EXISTS payment_plan JSONB NOT NULL DEFAULT '[]'::jsonb,
    -- Advertising permit (Trakheesi in Dubai) for the project as a whole.
    ADD COLUMN IF NOT EXISTS advertising_permit TEXT,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

ALTER TABLE projects DROP CONSTRAINT IF EXISTS projects_construction_status_check;
ALTER TABLE projects ADD CONSTRAINT projects_construction_status_check
    CHECK (construction_status IS NULL
           OR construction_status IN ('not_started', 'under_construction', 'on_hold', 'completed', 'cancelled'));

ALTER TABLE projects DROP CONSTRAINT IF EXISTS projects_completion_percent_check;
ALTER TABLE projects ADD CONSTRAINT projects_completion_percent_check
    CHECK (completion_percent IS NULL OR completion_percent BETWEEN 0 AND 100);

ALTER TABLE projects DROP CONSTRAINT IF EXISTS projects_payment_plan_array_check;
ALTER TABLE projects ADD CONSTRAINT projects_payment_plan_array_check
    CHECK (jsonb_typeof(payment_plan) = 'array');

ALTER TABLE properties
    ADD COLUMN IF NOT EXISTS completion_status TEXT NOT NULL DEFAULT 'ready',
    -- Advertising permit for this listing (Trakheesi in Dubai). A unit in
    -- an off-plan project may instead rely on the project's permit.
    ADD COLUMN IF NOT EXISTS advertising_permit TEXT;

ALTER TABLE properties DROP CONSTRAINT IF EXISTS properties_completion_status_check;
ALTER TABLE properties ADD CONSTRAINT properties_completion_status_check
    CHECK (completion_status IN ('ready', 'off_plan'));

CREATE INDEX IF NOT EXISTS idx_properties_completion
    ON properties (tenant_id, completion_status);

-- The brokerage's own licence number: RERA ORN in Dubai. Free text with a
-- length cap so other emirates' regulators fit too.
ALTER TABLE tenant_settings
    ADD COLUMN IF NOT EXISTS brokerage_licence_number TEXT;

ALTER TABLE tenant_settings DROP CONSTRAINT IF EXISTS tenant_settings_brokerage_licence_number_check;
ALTER TABLE tenant_settings ADD CONSTRAINT tenant_settings_brokerage_licence_number_check
    CHECK (brokerage_licence_number IS NULL OR length(brokerage_licence_number) <= 40);
