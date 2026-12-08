-- Remember which Google Calendar event an appointment created.
--
-- book_site_visit has always *returned* the event id and never stored
-- it, which was fine for as long as booking was the only thing the
-- system could do. The moment a caller says "actually, make it Friday"
-- or "cancel that", there is no way back from the appointments row to
-- the event on the agent's calendar -- so the agent's diary and this
-- table drift apart permanently, and the only repair is by hand.
--
-- Found on the 2026-12-08 test call: asked to reschedule, the agent
-- booked a second visit and told the caller it had "updated" the first;
-- asked to cancel, it said it had, and nothing happened. Three events
-- were left on the real calendar. Both tools need this column to exist
-- before they can do anything truthful.
--
-- Nullable, because every row written before this migration has no
-- event id to backfill: the association was never recorded anywhere, so
-- it cannot be recovered. Those appointments can still be cancelled in
-- this table; their calendar events have to be removed by hand, and the
-- cancel tool says so rather than pretending otherwise.

ALTER TABLE appointments
    ADD COLUMN IF NOT EXISTS calendar_event_id TEXT;

-- Cancelling and rescheduling both start from "what does this caller
-- have booked?", which is a lead-scoped lookup over upcoming rows.
CREATE INDEX IF NOT EXISTS idx_appointments_lead_upcoming
    ON appointments (tenant_id, lead_id, scheduled_at)
    WHERE status = 'scheduled';

COMMENT ON COLUMN appointments.calendar_event_id IS
    'Google Calendar event id created by book_site_visit. NULL for rows written '
    'before migration 020, and for any booking whose calendar write is not '
    'recoverable -- cancel/reschedule treat NULL as "database only, tell the '
    'caller a person will clear the diary entry".';
