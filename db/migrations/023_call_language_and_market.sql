-- Arabic / UAE support (2026-12-17): per-tenant call language and market.
--
-- call_language
--   'en'  English only. The agent stays in English whatever it hears --
--         the behaviour every tenant had before this migration.
--   'ar'  Arabic and English. The agent opens in Arabic and then follows
--         the caller between the two, and no other language.
-- market
--   'US' | 'AE'. Decides currency, property vocabulary and which legal
--   wording the agent uses. Separate from the language on purpose: a UAE
--   agency may well want English-only calls priced in dirhams.
--
-- NOT NULL with defaults, so every existing tenant keeps its behaviour.
-- A new value needs prompt text, recorded clips and guardrail patterns
-- before it is safe to offer, which is why these are CHECK-constrained.

ALTER TABLE tenant_settings
    ADD COLUMN IF NOT EXISTS call_language TEXT NOT NULL DEFAULT 'en',
    ADD COLUMN IF NOT EXISTS market TEXT NOT NULL DEFAULT 'US';

ALTER TABLE tenant_settings DROP CONSTRAINT IF EXISTS tenant_settings_call_language_check;
ALTER TABLE tenant_settings ADD CONSTRAINT tenant_settings_call_language_check
    CHECK (call_language IN ('en', 'ar'));

ALTER TABLE tenant_settings DROP CONSTRAINT IF EXISTS tenant_settings_market_check;
ALTER TABLE tenant_settings ADD CONSTRAINT tenant_settings_market_check
    CHECK (market IN ('US', 'AE'));
