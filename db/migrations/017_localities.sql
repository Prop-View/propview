-- Per-tenant conversational colour about a city, so the agent can sound
-- like a local without inventing facts (CLAUDE.md s30).
--
-- The agent is being given more personality: a bit of warmth and light
-- persuasion, the way a human agent talks. Two hard constraints shape
-- this table.
--
-- 1. FABRICATION. Asked to be charming about a place, a model will
--    happily invent a landmark, a festival, or a famous former
--    resident. On a real call that is embarrassing; about a real person
--    it is worse. So anything specific the agent says about a place
--    must come from here, written by the agency, not from the model's
--    own recall. (Same reasoning as s11's fabricated-measurement
--    finding, applied before it can happen rather than after.)
--
-- 2. FAIR HOUSING. "Lovely area", "great neighborhood", "safe",
--    "family-friendly", "good schools", "up-and-coming" are the classic
--    steering proxies -- they are restricted precisely because they
--    track demographics. So `notes` must describe the PLACE, never rank
--    it as somewhere to live: landmarks, geography, employers, what the
--    town is known for. See STEERING_TERMS in
--    db/ingestion/seed_localities.py, which refuses to load a note
--    containing one, and the tests next to it.
--
-- Returned inline by search_properties rather than via a tool of its
-- own: the agent already has the row in hand, so it adds no round trip.
-- Full-turn latency is already over the plan's target (s8), and a
-- second lookup purely for small talk is not where to spend more.

CREATE TABLE IF NOT EXISTS localities (
    id              BIGSERIAL PRIMARY KEY,
    tenant_id       TEXT NOT NULL DEFAULT 'default',
    city            TEXT NOT NULL,
    state           TEXT,
    -- One or two spoken-length, factual, non-evaluative sentences.
    notes           TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Lookup is by the city string search_properties was given, which is
-- matched case-insensitively there (`city ILIKE $n`), so the uniqueness
-- and the index must be case-insensitive too or a "round rock" search
-- misses a "Round Rock" row.
CREATE UNIQUE INDEX IF NOT EXISTS idx_localities_tenant_city
    ON localities (tenant_id, lower(city), coalesce(state, ''));

ALTER TABLE localities ENABLE ROW LEVEL SECURITY;
ALTER TABLE localities FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON localities;
CREATE POLICY tenant_isolation ON localities
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));

-- Section 2's recurring sequence-grant gotcha; see 016.
DO $$
BEGIN
    EXECUTE 'GRANT USAGE, SELECT ON SEQUENCE localities_id_seq TO propview_app';
EXCEPTION WHEN undefined_object THEN
    NULL;
END $$;
