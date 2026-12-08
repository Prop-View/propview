-- Travel buffer and minimum booking notice.
--
-- Two things find_open_slots did not model, both of which produced slots
-- a real agent could not actually honour:
--
-- 1. Back-to-back showings at different addresses. Google's freebusy
--    says 11:00-12:00 is busy, so 12:00 is "free" -- but the agent is
--    standing in someone's kitchen across town at 12:00. The buffer
--    inflates every busy block on both sides so a slot cannot butt up
--    against an existing commitment.
--
-- 2. Same-minute bookings. A caller could take a slot twenty minutes
--    out, which the agent learns about when their phone buzzes. The
--    notice floor pushes the earliest offerable slot forward.
--
-- Plain integer columns rather than folding into booking_hours (018):
-- these are scalars that apply to the whole week, not per-weekday
-- structure, and keeping them separate means they can be validated and
-- read without parsing JSON.
--
-- NULL means "use the service default" (BOOKING_BUFFER_MINUTES /
-- BOOKING_MIN_NOTICE_MINUTES, defaulting to 30 and 120), matching how
-- every other optional setting on this table already behaves. 0 is a
-- meaningful, distinct value: an agent who genuinely wants back-to-back
-- slots, or same-minute bookings, sets 0 rather than NULL.

ALTER TABLE tenant_settings
    ADD COLUMN IF NOT EXISTS booking_buffer_minutes SMALLINT,
    ADD COLUMN IF NOT EXISTS booking_min_notice_minutes SMALLINT;

ALTER TABLE tenant_settings
    DROP CONSTRAINT IF EXISTS tenant_settings_booking_buffer_minutes_check;
ALTER TABLE tenant_settings
    ADD CONSTRAINT tenant_settings_booking_buffer_minutes_check
    CHECK (booking_buffer_minutes IS NULL OR booking_buffer_minutes BETWEEN 0 AND 240);

ALTER TABLE tenant_settings
    DROP CONSTRAINT IF EXISTS tenant_settings_booking_min_notice_minutes_check;
ALTER TABLE tenant_settings
    ADD CONSTRAINT tenant_settings_booking_min_notice_minutes_check
    CHECK (booking_min_notice_minutes IS NULL OR booking_min_notice_minutes BETWEEN 0 AND 10080);

COMMENT ON COLUMN tenant_settings.booking_buffer_minutes IS
    'Travel time held either side of an existing calendar commitment, in minutes. '
    'NULL = service default (30). 0 = allow back-to-back showings.';

COMMENT ON COLUMN tenant_settings.booking_min_notice_minutes IS
    'Earliest a visit may be booked, in minutes from now. NULL = service default (120). '
    '0 = allow same-minute booking. Applied when offering slots, not when confirming '
    'one already offered -- see tools/book_site_visit.py.';
