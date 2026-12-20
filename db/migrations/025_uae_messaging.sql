-- UAE launch (2026-12-20): WhatsApp as the follow-up channel.
-- See docs/uae/UAE_LAUNCH.md section "Messaging".
--
-- Why templates: a phone call does not open WhatsApp's 24-hour customer
-- service window, so every message we start after a call has to be a
-- template Meta approved in advance. Twilio identifies an approved
-- template by its Content SID (HX + 32 hex). The agency registers its own
-- WhatsApp sender and templates (each agency is its own business to Meta),
-- and stores the SIDs here:
--
--   {"visit_confirmation": {"en": "HX...", "ar": "HX..."},
--    "no_show":            {"en": "HX...", "ar": "HX..."},
--    "nurture":            {"en": "HX...", "ar": "HX..."}}
--
-- The variables each template receives are fixed in
-- services/scheduling/followup_channel.py (TEMPLATE_VARIABLES).
--
-- follow_up_channel
--   'sms'       every follow-up by SMS: the behaviour before this migration.
--   'whatsapp'  WhatsApp template when the sender and the template for that
--               message and language are configured, SMS otherwise.

ALTER TABLE tenant_settings
    ADD COLUMN IF NOT EXISTS follow_up_channel TEXT NOT NULL DEFAULT 'sms',
    ADD COLUMN IF NOT EXISTS whatsapp_templates JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE tenant_settings DROP CONSTRAINT IF EXISTS tenant_settings_follow_up_channel_check;
ALTER TABLE tenant_settings ADD CONSTRAINT tenant_settings_follow_up_channel_check
    CHECK (follow_up_channel IN ('sms', 'whatsapp'));

ALTER TABLE tenant_settings DROP CONSTRAINT IF EXISTS tenant_settings_whatsapp_templates_check;
ALTER TABLE tenant_settings ADD CONSTRAINT tenant_settings_whatsapp_templates_check
    CHECK (jsonb_typeof(whatsapp_templates) = 'object');
