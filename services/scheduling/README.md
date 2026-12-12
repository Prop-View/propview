# PROP-403 / PROP-404: Calendar Booking & SMS Confirmations

Google Calendar availability/booking (`calendar_client.py`), a Redis
slot lock preventing double-booking (`redis_lock.py`), and Twilio SMS/
WhatsApp dispatch (`sms_dispatch.py`). The Gemini-facing tools that use
these live in `../tool-router/tools/check_calendar_slots.py` and
`book_site_visit.py` — this directory holds the underlying clients, not
the tool schemas themselves (same split as `../lead-engine/`).

PROP-503 (SIP call transfer) and PROP-504 (pre-transfer webhook) were
listed in this directory's original scope but ended up living in
`../orchestrator/` instead (`human_transfer.py`, `pre_transfer_summary.py`)
— executing a transfer needs direct LiveKit room/SIP admin access, which
only the orchestrator has; see `../orchestrator/README.md`'s "Human
transfer" section. This directory's `sms_dispatch.py` is still what sends
the pre-transfer SMS itself, just called from there instead of a tool
router tool.

## Credentials

Calendar credentials come from `tenant_settings.encrypted_calendar_credentials`
(`../admin-api/main.py`'s `PUT /admin/tenants/{id}/calendar-credentials`,
PROP-407 — encrypted via `../admin-api/crypto.py`, a Fernet key from
`ENCRYPTION_KEY`). This module only ever *reads* that credential; it's
never stored a second time here.

```bash
# Set once per tenant, via the admin API:
curl -X PUT localhost:8001/admin/tenants/default/calendar-credentials \
  -d '{"provider": "google", "credentials": {"refresh_token": "...", "client_id": "...", "client_secret": "..."}}'
```

Twilio account credentials remain service-level configuration
(`TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`). The SMS and WhatsApp sender
numbers can be configured per tenant in `tenant_settings`; the
environment sender numbers are local-development fallbacks. The
orchestrator, booking tools, and follow-up scan pass the resolved sender
to `sms_dispatch.py` explicitly. Successfully sent booking, transfer,
and follow-up SMS messages are recorded in the tenant-scoped
`usage_events` ledger; failed sends are not counted.

Operational settings are managed through
`PUT /admin/tenants/{tenant_id}/settings` (see
`../admin-api/README.md`). Calendar booking uses each tenant's time zone
and business hours when interpreting and searching appointment slots.

## What makes a slot offerable

`find_open_slots` subtracts three things from the raw calendar, not one.
Each is a per-tenant setting with a default, and each exists because
freebusy alone offers slots a real agent cannot honour:

| Setting | Default | What it does |
|---|---|---|
| `booking_hours` (migration 018) | falls back to `business_hours_start_hour`/`_end_hour` | Per-weekday bookable window. A day set to `null` is closed — before this, one flat pair offered Sunday 9am to anyone who asked. |
| `booking_buffer_minutes` (019) | 30 | Travel time. A slot may not touch either side of a real commitment: freebusy calls 12:00 free when an event ends at 12:00, but the agent is still across town. The freebusy query window is widened by the same amount, because an event ending shortly *before* the search range still eats the first slot. |
| `booking_min_notice_minutes` (019) | 120 | How far ahead the agent may offer. Nothing before `now + notice` is generated at all, and the floor is rounded up onto the slot grid — "now + 2h" is 10:48:33, which is not an offer a caller can act on. |

## Answering a caller who named a time

`find_open_slots` answers "what have you got?". A caller who says
"Thursday at 2" is asking something else, and `check_calendar_slots`
routes that to two methods built for it:

- `evaluate_slot` returns a verdict on that exact time, with a reason
  when the answer is no: `already_booked`, `outside_hours`,
  `closed_that_day`, `too_soon` or `in_the_past`. The reason is the
  point — those are five different sentences to say to a caller, and an
  agent that only knows "no" says the wrong one. The policy reasons are
  decided locally and short-circuit before any Google call.
- `find_alternatives` ranks what to offer instead: up to two nearest
  times the same day, then one at the same clock time on a later day,
  then the soonest remaining with at most one per day. Three offers
  should be three *choices* — three near-2pm-Thursday times bury the
  caller whose Thursday is the problem, and 9:00 plus 9:30 on one day is
  one option read out twice. One freebusy query covers the whole
  horizon and the ranking is local; probing each candidate day would be
  a round trip per day inside a live conversation (§8's latency note).

The buffer is a fact about real availability, so it applies everywhere.
The notice floor is a policy about what to *offer*, so
`book_site_visit`'s re-check-under-lock passes `min_notice_minutes=0`
explicitly: re-applying it there would reject a slot that was
legitimately offered moments earlier and merely drifted inside the
window while the caller was still talking.

## Double-booking prevention (Sprint 4 risk register)

`redis_lock.py`'s `SlotLock` holds a per-slot Redis key
(`slot_lock:<tenant>:<calendar>:<start-iso>`) for the duration of a
booking attempt — `book_site_visit` re-checks the slot is still actually
open *after* acquiring the lock (a concurrent booking could have taken it
between the caller's `check_calendar_slots` call and this one), then
books it, then releases. This is a single-Redis-instance lock (SET NX PX
+ a token-checked release), not textbook multi-node Redlock — see the
module docstring for why that's a deliberate simplification, not a missed
requirement, given this MVP runs one Redis instance.

## Not live-verified

Twilio has no funded account here. **Google Calendar now does** — a real
account was connected via OAuth on 2026-12-07 (procedure in the root
`CLAUDE.md` §33), and `freebusy.query` has been exercised against it for
real, and so has `events().insert()`: a verification script booked a
clearly-labelled test event, read it back through freebusy, confirmed
the buffer withheld the slots either side of it (10:30 and 12:00 around
an 11:00-12:00 event, with 10:00 and 12:30 still offered), then deleted
it. The per-weekday schedule, travel buffer and notice floor are all
read from `tenant_settings` and applied live, the floor confirmed
binding at 300 and 480 minutes and landing on clean slot boundaries.

**That run found a bug nothing else could have.** Google returns busy
times as a trailing `Z` (`2026-12-18T17:00:00Z`), which
`datetime.fromisoformat` only accepts from Python 3.11 — on 3.10 it
raises `Invalid isoformat string`. An empty busy list never reaches the
parser, so a connected calendar with no events looked perfectly healthy
right up until the first real booking, at which point every availability
check would have raised. Fixed in `_parse_google_datetime`, with a
regression test; the mocked tests had always used offset-qualified
strings Google does not actually send.

**Still unverified live**: booking through the full `book_site_visit`
tool path (Redis lock + `appointments` row + SMS), as opposed to
`book_event` alone — the Twilio account is unfunded.

Tested against mocks otherwise:
- `tests/test_calendar_client.py` — mocks `googleapiclient`, verifies
  the business-hours/overlap slot computation and the booking request
  shape. 4/4 passing.
- `tests/test_sms_dispatch.py` — mocks Twilio's `Client`, verifies
  routing (SMS vs WhatsApp number prefixing) and the confirmation
  message body. 6/6 passing.
- `tests/test_redis_lock.py` — **real** Redis (not mocked — the point is
  actual SET NX/TTL/token-release behavior). 5/5 passing, including a
  lock-expires-and-gets-reacquired-by-someone-else race.
- `../tool-router/tests/test_booking.py` — the full tool path (real
  Postgres + real Redis, mocked Google/Twilio): slot listing, booking
  creates both the calendar event and the `appointments` row, SMS
  confirmation dispatch, and — the actual double-booking scenario — a
  slot the mocked calendar reports as busy gets rejected by the
  re-check-under-lock. 5/5 passing.

## Outbound SMS policy (PV-CONS-01, 2026-12-11) -- NEEDS LEGAL REVIEW

`sms_policy.py` decides whether an SMS may be sent. It covers a quiet-hours
window (08:00-21:00 local, using the tenant's time zone for the recipient's),
`marketing_sms_allowed` (latest marketing consent row must be
`granted=true`) and `transactional_sms_allowed` (blocked only when the
latest marketing row is `granted=false`). Used by
`../follow-up-manager/followup_scan.py` and
`../tool-router/tools/book_site_visit.py`. Covered by
`../follow-up-manager/tests/test_sms_consent_gate.py` against real Postgres.
`sms_dispatch.py` itself is unchanged. Verification-code texts are sent
in-call and are not gated.

## Testing

```bash
cd services/scheduling
pip install -r requirements.txt
redis-server &   # or: brew services start redis
python -m pytest tests/ -v
```

**Verified passing** 2026-09-04: 15/15 across all three modules (see above).

## Definition of Done (from Sprint Plan)

- [x] Google Calendar API integration for slot reading and booking (PROP-403).
- [x] SMS/WhatsApp dispatch service via Twilio messaging API (PROP-404).
- [x] Redis distributed locking on calendar slot keys during booking
      (Sprint 4 risk mitigation) — simplified to a single-instance lock,
      see above.
- [x] Live-verified against a real Google Calendar — `freebusy.query`,
      `events().insert()`, the travel buffer against a real busy block,
      and the notice floor all confirmed against a real connected
      account 2026-12-08. Booking via the full `book_site_visit` tool
      path (Redis + SMS) is still mock-only; see "Not live-verified".
- [ ] Live-verified against a real Twilio account — no funded account
      available in this environment.
- [ ] E2E API testing for appointment booking and lead capture (PROP-406)
      — tracked in `../../tests/integration/`.
- [x] PROP-503 (SIP call transfer) / PROP-504 (pre-transfer webhook) —
      this line was stale: both are actually built, in `../orchestrator/`
      (`human_transfer.py`, `pre_transfer_summary.py`), per the "PROP-503
      / PROP-504" note above. Corrected 2026-10-18.
