# Follow-up Manager

A post-plan addition — no Sprint Plan ticket, same category as
`PROP-50/51/52` (see `CLAUDE.md` section 1). Closes a real gap found
while auditing this repo's tools/business-logic coverage against the
product's full tool list: nothing anywhere re-contacted a caller after
the call ended. Two independent passes, both in `followup_scan.py`:

- **No-show re-contact**: an `appointments` row past its `scheduled_at`
  that's still `status = 'scheduled'` gets flipped to `'no_show'` and
  triggers one re-contact SMS.
- **Didn't-book nurture**: a `leads` row with at least one completed call
  (`interactions`, written by `../orchestrator/transcript_store.py`) but
  no appointment ever booked, where the most recent call is stale enough,
  gets one nurture SMS.

Neither is a Gemini-facing tool — both are deliberately asynchronous,
post-call decisions with no in-call moment to hook into, unlike every
other tool in `../tool-router/tools/`.

## Why a one-shot script, not a service

This repo has no deployed scheduler/cron anywhere yet — wiring one is a
separate, later infra decision. `followup_scan.py` is a plain script:

```bash
cd services/follow-up-manager
cp .env.example .env   # fill in DATABASE_URL, Twilio creds
python followup_scan.py
```

Run it by hand for now, or from any external scheduler (cron / Windows
Task Scheduler / a cloud scheduler) later without changing the script
itself.

## Retry safety (the part that matters right now)

The Twilio account for this project exists but **isn't funded yet** —
every real SMS send in this environment currently fails. `follow_ups`
(`db/migrations/008_follow_ups.sql`) is only written *after* a send
actually succeeds, so a failed send leaves no ledger row and the next
run retries it automatically. The no-show status flip itself is
idempotent and intentionally **not** the dedup signal (see
`_scan_no_shows`'s own comment in `followup_scan.py`) — if it were, a
failed send on one run would permanently exclude that appointment from
ever being retried, since the row would no longer match
`status = 'scheduled'` on the next pass.

## Tenant enumeration, settings, and usage

The scan enumerates active tenants through
`platform_list_active_tenants()`, a restricted `SECURITY DEFINER`
function. The function owner can access only the platform registry
tables; it cannot bypass tenant-table RLS. Every tenant's follow-up query
still runs inside `tenant_connection()`.

The agency name and SMS sender are read from that tenant's
`tenant_settings` row. `AGENCY_NAME`, `BUSINESS_TIME_ZONE`, and business
hours in `.env` are local-development fallbacks, not a tenant list.
Every successfully sent follow-up SMS is recorded in `usage_events`
under a stable source ID, while failed sends remain retryable and are not
metered.

The script remains a one-shot scheduler entrypoint:
`python followup_scan.py`. An external scheduler can invoke it
periodically; this repository does not deploy or configure that scheduler.

## Consent gate and quiet hours (PV-CONS-01, 2026-12-11) -- NEEDS LEGAL REVIEW

Policy lives in `../scheduling/sms_policy.py`; read its docstring first.

- **Behaviour change: nurture SMS now needs recorded marketing consent.** A
  nurture text is sent only if the contact's latest `consent_records` row
  with `purpose='marketing'` is `granted=true`. If there is no row, nothing
  is sent. Nothing in the call flow records marketing consent yet, so **the
  nurture pass currently sends nothing to anyone**. This is deliberate (TCPA)
  but needs sign-off.
- **No-show re-contact is treated as transactional.** It is sent without a
  consent row and blocked only when the latest marketing row is
  `granted=false`, which is how an opt-out (STOP) is recorded. The schema
  can't distinguish "declined marketing" from "STOP everything", so a
  declined-marketing contact also gets no no-show text. Whether a re-contact
  counts as transactional is itself a legal question.
- **Quiet hours.** Texts go out only between 08:00 and 21:00 in the
  recipient's local time. Contacts carry no time zone, so the tenant's
  `time_zone` (via `get_tenant_call_settings`) stands in, falling back to
  `BUSINESS_TIME_ZONE`/UTC. An out-of-window text is **deferred, not
  dropped**: no ledger row is written, so the next in-hours run sends it.
  The no-show status flip still happens every run.
- Not here: the STOP/HELP inbound webhook that writes opt-out rows (Admin
  API side) and DNC list checks.

## Testing

```bash
cd services/follow-up-manager
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt   # .venv/bin/python on Linux/macOS
DATABASE_URL=postgresql://propview_app:devpassword@localhost:5433/propview_dev \
.venv/Scripts/python -m pytest tests/ -v
```

Real Postgres (RLS-enforced), Twilio mocked — same convention as
`../scheduling/tests/test_sms_dispatch.py` and
`../tool-router/tests/test_booking.py`. Covers: the status flip, the
dedup ledger preventing a resend, the retry-after-failed-send case (the
scenario this environment is actually in right now), and both scan
queries' edge cases (not yet overdue, lead already has an appointment, no
interaction ever recorded, lead already past the qualification stages
nurture applies to).

**Verified 2026-10-18**: all tests passing against real Postgres with
Twilio mocked (no real Twilio credentials available — the account exists
but isn't funded; see `CLAUDE.md`'s Phase 3 notes).

Verified 2026-12-11 against real Postgres (RLS on `consent_records`):
28/28 passing (11 before). New: `test_sms_consent_gate.py` (17). The
existing tests now pin the quiet-hours clock to local noon and seed a
granted marketing-consent row by default, so each one still tests the
condition it is named for.

## Definition of Done

- [x] No-show detection and re-contact SMS.
- [x] Didn't-book nurture SMS, gated on at least one real completed call
      ever having been recorded for the lead.
- [x] Dedup ledger (`follow_ups`) preventing double-sends, with a
      retry-safe design verified against the Twilio-not-funded case this
      environment is actually in today.
- [x] Active tenants enumerated through the protected platform registry;
      per-tenant settings and successful SMS usage are read/written under
      tenant-scoped connections.
- [ ] Real scheduler/cron wiring — this is a one-shot script by design
      for now (see above); deploying it on a recurring trigger is a later
      infra step, not part of this work.
- [ ] Live-verified against a real, funded Twilio account — blocked on
      the same account-funding step as the rest of Phase 3's telephony
      work.
