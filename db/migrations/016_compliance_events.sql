-- Durable record of Fair Housing filter matches (CLAUDE.md s30).
--
-- Until now a match existed only as a `fair_housing_shadow_match` line
-- in whatever log file the orchestrator happened to be writing to. That
-- is not a compliance record: it is not tenant-scoped, not queryable,
-- not retained, not visible to the broker, and gone the moment the
-- process is restarted on a different machine. A broker asked to show
-- that their AI agent declines steering questions has nothing to show.
--
-- This table is the record. It is written in BOTH shadow and enforcing
-- mode -- the distinction is what the caller heard, not whether the
-- event happened -- so `enforced` carries that, and the shadow period's
-- data stays comparable with the enforcing period's.
--
-- `matched_text` is PII-masked by the orchestrator before it gets here,
-- the same as conversation_turns (s14). A compliance record that leaks
-- a caller's name or number creates a second problem while documenting
-- the first.

CREATE TABLE IF NOT EXISTS compliance_events (
    id              BIGSERIAL PRIMARY KEY,
    tenant_id       TEXT NOT NULL DEFAULT 'default',
    call_id         TEXT NOT NULL,
    -- 'fair_housing' today. A column rather than a one-table-per-rule
    -- design because TCPA disclosure and consent records are the
    -- obvious next entries and share every other column.
    event_type      TEXT NOT NULL DEFAULT 'fair_housing',
    -- Which side of the conversation tripped it. Caller-side is a
    -- steering *question*; agent-side would be a steering *answer*,
    -- which is the one that is actually a violation.
    speaker         TEXT NOT NULL CHECK (speaker IN ('caller', 'agent')),
    matched_text    TEXT NOT NULL,
    -- FALSE while FAIR_HOUSING_ENFORCE is off: the match was recorded
    -- but the caller heard Gemini's own reply, not the redirect.
    enforced        BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_compliance_events_tenant ON compliance_events (tenant_id);
CREATE INDEX IF NOT EXISTS idx_compliance_events_call_id ON compliance_events (tenant_id, call_id);
CREATE INDEX IF NOT EXISTS idx_compliance_events_created ON compliance_events (tenant_id, created_at DESC);

-- RLS: same pattern as 004_row_level_security.sql
ALTER TABLE compliance_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE compliance_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON compliance_events;
CREATE POLICY tenant_isolation ON compliance_events
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));

-- Section 2's recurring sequence-grant gotcha: 000's ALTER DEFAULT
-- PRIVILEGES does not reach a volume where 000 was already applied
-- before that fix existed, so a new BIGSERIAL is unreachable by
-- propview_app until granted. Harmless to repeat on a healthy database.
DO $$
BEGIN
    EXECUTE 'GRANT USAGE, SELECT ON SEQUENCE compliance_events_id_seq TO propview_app';
EXCEPTION WHEN undefined_object THEN
    -- role absent (a bare local Postgres, not the Docker setup)
    NULL;
END $$;
