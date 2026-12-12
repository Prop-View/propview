-- PV-AUTH-01 / PV-AUTH-02 (2026-12-11): TOTP MFA for agency accounts,
-- session idle timeout, and recent-re-authentication tracking.
--
-- TOTP secrets are stored only as MultiFernet ciphertext (admin-api
-- crypto.py, ENCRYPTION_KEY). Recovery codes are random 80-bit values
-- stored only as SHA-256 digests (high-entropy random secrets, same
-- reasoning as API keys in auth.py -- argon2 would add nothing but
-- latency). mfa_last_used_step blocks replay of an accepted TOTP code
-- inside its validity window.

ALTER TABLE account_users
    ADD COLUMN IF NOT EXISTS mfa_secret_encrypted BYTEA,
    ADD COLUMN IF NOT EXISTS mfa_pending_secret_encrypted BYTEA,
    ADD COLUMN IF NOT EXISTS mfa_enabled_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS mfa_last_used_step BIGINT;

ALTER TABLE account_sessions
    ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ADD COLUMN IF NOT EXISTS reauthenticated_at TIMESTAMPTZ NOT NULL DEFAULT now();

CREATE TABLE IF NOT EXISTS account_mfa_recovery_codes (
    id          BIGSERIAL PRIMARY KEY,
    tenant_id   TEXT NOT NULL,
    user_id     BIGINT NOT NULL REFERENCES account_users(id) ON DELETE CASCADE,
    code_hash   TEXT NOT NULL,
    used_at     TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, user_id, code_hash)
);

CREATE INDEX IF NOT EXISTS account_mfa_recovery_codes_user_idx
    ON account_mfa_recovery_codes (tenant_id, user_id) WHERE used_at IS NULL;

ALTER TABLE account_mfa_recovery_codes ENABLE ROW LEVEL SECURITY;
ALTER TABLE account_mfa_recovery_codes FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON account_mfa_recovery_codes;
CREATE POLICY tenant_isolation ON account_mfa_recovery_codes
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));

GRANT SELECT, INSERT, UPDATE, DELETE ON account_mfa_recovery_codes TO propview_app;
GRANT USAGE, SELECT ON SEQUENCE account_mfa_recovery_codes_id_seq TO propview_app;

-- PV-AUTH-05: PKCE verifier (encrypted) and the session that started the
-- Google Calendar connect flow.
ALTER TABLE tenant_settings
    ADD COLUMN IF NOT EXISTS google_oauth_code_verifier_encrypted BYTEA,
    ADD COLUMN IF NOT EXISTS google_oauth_binding_hash TEXT;
