# PROP-303 / PROP-304 / PROP-307 / PROP-402 / PROP-403 / PROP-404: Tool Router

FastAPI service dispatching S2S function-call payloads (tool name + args,
matching Gemini's tool-calling protocol) to real database-backed handlers.

## Setup

```bash
cd services/tool-router
pip install -r requirements.txt
cp .env.example .env   # DATABASE_URL (propview_app role, not superuser), GEMINI_API_KEY for search_knowledge_base, and INTERNAL_SERVICE_TOKEN (see "Auth" below)
uvicorn main:app --reload
```

Requires `db/migrations/` applied first (see its README).

## Row-Level Security (PROP-601)

Every query runs inside `db.tenant_connection()`, which sets
`app.tenant_id` for the transaction before the handler touches the
database — required because `db/migrations/004_row_level_security.sql`'s
RLS policies are fail-closed. **`DATABASE_URL` must point at the
`propview_app` role** (`db/migrations/000_create_app_role.sql`), not a
superuser — Postgres always bypasses RLS for superusers, so connecting as
one would make this isolation silently do nothing (found by testing it,
not assumed — see `db/migrations/README.md`).

## Tenant operational settings and usage metering

Booking tools read the tenant's time zone, business hours, agency name,
and SMS/WhatsApp sender numbers from `tenant_settings` while inside the
same tenant-scoped connection. `BUSINESS_TIME_ZONE`,
`BUSINESS_HOURS_START_HOUR`, `BUSINESS_HOURS_END_HOUR`, sender numbers,
and `AGENCY_NAME` in `.env` are local-development fallbacks only.
Successful booking-confirmation SMS sends create an idempotent
`usage_events` row; failed sends are not counted. Monthly usage is
available to the tenant through the Admin API's monthly-usage endpoint.

## Auth

Closes `infra/observability/SECURITY_AUDIT.md` section 3's "no
service-to-service authentication" finding for this service. Every route
except `/health` requires `Authorization: Bearer <INTERNAL_SERVICE_TOKEN>`
(`auth.py`) — a single shared secret, not per-tenant keys like admin-api
(`../admin-api/README.md`'s "Auth" section): this service has exactly one
legitimate caller class (the orchestrator), not one caller per tenant.
`../orchestrator/tool_client.py`'s `ToolRouterClient` sends this
automatically from `INTERNAL_SERVICE_TOKEN` in its own environment — no
call-site changes needed anywhere that already constructs it, just the
right `.env`.

## Rate limiting

Closes `infra/observability/SECURITY_AUDIT.md` section 4's "no rate
limiting anywhere" finding for this service. `rate_limit.py`: 120
requests / 10s per `tenant_id` on `/tools/call` (a Redis fixed-window
counter), configurable via `RATE_LIMIT_TOOL_CALLS_PER_WINDOW`/
`RATE_LIMIT_WINDOW_SECONDS`. Protects shared Postgres/Redis from one
tenant's calls (legitimately authenticated, but buggy or abusive)
monopolizing it — not a defense against unauthenticated traffic, which
`auth.py` above already rejects before this ever runs.

## API

```
POST /tools/call
  {"name": "search_properties", "args": {"city": "Austin", "min_beds": 3, "max_price": 550000}, "tenant_id": "default"}
  -> {"name": "search_properties", "result": [...]}

POST /tools/call
  {"name": "get_property_details", "args": {"property_id": 42}}
  -> {"name": "get_property_details", "result": {...} | null}

POST /tools/call
  {"name": "search_knowledge_base", "args": {"query": "how much are the HOA dues?"}}
  -> {"name": "search_knowledge_base", "result": [{"content": "...", "source_type": "faq", "source_name": "..."}]}
  -- semantic search over db/ingestion's (PROP-302) pgvector-embedded
  -- FAQs/brochures/policies. Embeds the query with the same model +
  -- dimensionality ingestion uses; a mismatch there would silently
  -- degrade to poor/random matches, not an error (see the module docstring).

POST /tools/call
  {"name": "update_lead_qualification", "args": {"intent": "buy", "budget_min": 500000, "timeline": "immediate"},
   "tenant_id": "default", "caller_phone_number": "+15125550100", "lead_id": null}
  -> {"name": "update_lead_qualification",
      "result": {"lead_id": 7, "contact_id": 3, "priority": "high", "captured": {...full leads row...}}}
  -- PROP-402/405: upserts the caller's contacts row (by phone number) and
  -- their leads row (by lead_id if given, else creates one -- see below),
  -- re-scoring priority (../../lead-engine/lead_scoring.py) every call.
  -- caller_phone_number/lead_id are call-scoped context the orchestrator
  -- supplies directly (like tenant_id) -- not part of Gemini's function
  -- schema, see tools/update_lead_qualification.py's docstring.

POST /tools/call
  {"name": "check_calendar_slots", "args": {"earliest": "2026-09-08T09:00:00", "search_days": 7}, "tenant_id": "default"}
  -> {"name": "check_calendar_slots", "result": {"available_slots": [{"start": "...", "end": "..."}, ...]}}

  # When the caller names a time, pass it as preferred_start instead of
  # earliest: the result then says whether that exact time is free and
  # why not, and offers ranked alternatives rather than just the next
  # thing after it.
  {"name": "check_calendar_slots", "args": {"preferred_start": "2026-12-17T14:00:00"}, "tenant_id": "default"}
  -> {"result": {"requested": {"start": "...", "end": "...", "available": false, "reason": "already_booked"},
                 "available_slots": [{"start": "...", "end": "..."}, ...]}}

  # reason is one of: already_booked, outside_hours, closed_that_day,
  # too_soon, in_the_past. They are different sentences to say to a
  # caller, and an agent that only knows "no" says the wrong one.
  -- PROP-403: up to 3 open slots (business hours minus Google Calendar
  -- freebusy) via ../scheduling/calendar_client.py.

POST /tools/call
  {"name": "book_site_visit", "args": {"property_id": 42, "slot_start": "...", "slot_end": "..."},
   "tenant_id": "default", "caller_phone_number": "+15125550100", "lead_id": 7}
  -> {"name": "book_site_visit",
      "result": {"appointment_id": 3, "calendar_event_id": "...", "scheduled_at": "...", "confirmation_sms_sent": true}}
  -- PROP-403/404: books the calendar event (guarded by a Redis slot lock
  -- against double-booking), writes an `appointments` row, dispatches an
  -- SMS confirmation (best-effort -- booking still succeeds if SMS
  -- fails). caller_phone_number/lead_id are call-scoped context, same
  -- treatment as update_lead_qualification.

GET /tools/schema   -- JSON schema per tool, the source for the Gemini
                        FunctionDeclarations services/orchestrator/tool_client.py
                        builds (no hand-duplicated schemas)
GET /health
```

## BANT extraction (PROP-402) & lead scoring (PROP-405)

`update_lead_qualification` **is** PROP-402's "state extraction parser" —
not a separate NLP pass over the transcript. Gemini calls it directly as
it learns BANT facts during natural conversation (the same mechanism
`search_properties` already uses), per the field-by-field triggers in
`../prompts/bant_conversation_design.md` and the instructions in
`../prompts/system_prompt.py`. A standalone post-hoc parser would
duplicate extraction Gemini is already doing to decide what to say next.

Every call re-scores the lead via `../lead-engine/lead_scoring.py`
(PROP-405) — a small ordered rules table over `intent`/`budget`/`timeline`
(High: urgent timeline + budget + real intent; Low: browsing/exploring or
nothing captured yet; Medium in between) — so `leads.priority` always
reflects the fullest picture captured so far, not a one-time snapshot.

Repeated calls within the same phone call reuse the same `leads` row via
`lead_id` (threaded by the orchestrator, see its README) rather than
creating a new lead per field learned; calls without a `lead_id` (a fresh
call, or a repeat caller with no active `lead_id` yet) create a new lead
for that contact.

## SQL injection prevention (PROP-307)

Every user-supplied value goes through asyncpg's `$n` positional
parameters — true wire-protocol parameterization, not string escaping or
sanitization. Column names and query structure are fixed strings this
code controls and are never derived from request input. Enum-like fields
(`property_type`, `status`) are additionally constrained by Pydantic
`Literal` types, rejecting invalid values with a 422 before a query is
ever built.

**Verified** with a real attempted injection payload
(`city: "Austin'; DROP TABLE properties; --"`) — see
`tests/test_tool_router.py::test_search_properties_sql_injection_attempt_is_inert`.
It's treated as a literal (non-matching) string; the table survives.

## Testing

```bash
DATABASE_URL=postgresql://propview_app:devpassword@localhost/propview_dev python -m pytest tests/ -v
```

**Verified passing** 2026-09-03: all 13 cases against a real local
Postgres, connected as `propview_app` (not the superuser, so RLS is
genuinely enforced, not silently bypassed) — correct filtering, tenant
isolation at both the app-query and RLS layers, JSONB/Decimal correctly
normalized to JSON-safe types (`amenities` as a list, `price` as a
number), invalid enum rejected with 422, the SQL injection attempt, and
`search_knowledge_base` returning a real semantic match for a query with
no words in common with the source chunk.

**Verified passing** 2026-09-04: 5 more cases for `update_lead_qualification`
against the same real Postgres — missing `caller_phone_number` rejected
with 422, a fresh call creates both a `contacts` and `leads` row with the
correct rules-engine priority, a second call with the same phone number
reuses the `contacts` row, passing `lead_id` back updates the same `leads`
row instead of creating a new one (re-scoring as more fields arrive), and
omitted fields never overwrite already-captured ones (`COALESCE`, not a
blind overwrite).

**Verified passing** 2026-09-04: 5 more cases for `check_calendar_slots`/
`book_site_visit` (`tests/test_booking.py`) against real Postgres + real
Redis, with Google Calendar and Twilio mocked (no real credentials
available — see `../scheduling/README.md`) — slot listing, a booking
creating both the mocked calendar event and the `appointments` row plus a
real SMS dispatch call, missing `caller_phone_number` rejected, a tenant
with no calendar configured rejected, and — the actual double-booking
scenario the Redis lock exists for — a slot the mocked calendar reports
busy gets rejected by the re-check-under-lock rather than silently
double-booked.

**Verified passing** 2026-09-10: 4 more cases for the new
`INTERNAL_SERVICE_TOKEN` auth (`auth.py`) — `/tools/call` and
`/tools/schema` both reject a missing or wrong token with 401, `/health`
stays open without one. Also live-verified end to end against a real
running instance: an unauthenticated `curl` correctly gets 401, and the
real `INTERNAL_SERVICE_TOKEN` correctly reaches real Postgres data
through `search_properties`. `test_tool_router.py` is now 22/22;
combined with `test_booking.py`'s 5/5 (unaffected in count, just given
the token so its existing requests still authenticate), the suite was
27/27.

**Verified passing** 2026-09-10: 4 more cases (`test_rate_limit.py`) for
the new per-tenant rate limiting — under-limit allowed, over-limit
rejected with 429, independent tenants have independent budgets, and the
budget correctly resets in a new window. Also live-verified against a
real running instance: 125 real `search_properties` calls in a tight
loop against the configured 120/10s limit returned exactly 120×200 then
5×429 — the limit fires at precisely the configured threshold. Full
suite total is now 31/31.

**2026-10-18**: `update_lead_qualification.py` had its own separate copy
of the contact/lead creation logic instead of calling
`tools/_lead_context.py`'s `ensure_contact_and_lead` — that helper's own
docstring claimed both tools already shared it, but only `book_site_visit.py`
actually did. Consolidated onto the shared helper (also removing a
defensive fallback branch that `ensure_contact_and_lead`'s own tenant
validation makes unreachable). Behavior-preserving: all 5 existing
`update_lead_qualification` tests still pass unchanged, full suite still
31/31 (was missing `pytest-asyncio` from `requirements.txt` — every other
service with async tests already lists it; added, since without it
`test_rate_limit.py` fails to even collect).

## Definition of Done (from Sprint Plan)

- [x] FastAPI Tool Router service handling function-call payloads (PROP-303).
- [x] `search_properties` tool schema & SQL execution logic (PROP-304).
- [x] SQL injection prevention & schema parameter validation (PROP-307).
- [x] Tenant isolation enforced by Postgres RLS, not just app-level
      filtering, verified with a real cross-tenant test (PROP-601).
- [x] Registered as an actual Gemini tool in the orchestrator —
      `services/orchestrator/tool_client.py` builds `FunctionDeclaration`s
      straight from `/tools/schema` (single source of truth) and dispatches
      calls to `/tools/call`. **Live-verified** 2026-09-03: a real Gemini
      session correctly called `search_properties` from a natural-language
      query and spoke a response using the real result.
- [x] PROP-306's "context injection" half is now verifiable and passing —
      the live test above confirms tool results actually land in Gemini's
      conversation context (the spoken response correctly referenced the
      returned listings' price and address). The "latency" half of
      PROP-306 is now measured too (see below).
- [x] Latency budget (plan: <900ms including DB query, or filler speech
      within 300ms) — now measured live, see
      `../../tests/integration/README.md` (`latency_benchmark.py`). The
      Tool Router itself is well within budget (p95=45ms round trip,
      against a 350ms DB-timeout mitigation target); the full
      question-to-spoken-answer turn through real Gemini exceeds the raw
      900ms target at p95 (5363ms) — that gap is Gemini's own
      tool-calling latency, not this service, and is the reason
      PROP-305's filler speech exists as the plan's own mitigation for
      it.
- [x] BANT qualification state extraction (PROP-402) as a Gemini tool call
      — see dedicated section above. Verified against real Postgres; not
      yet live-verified against a real Gemini call (unlike
      `search_properties`) — `../orchestrator/README.md` tracks this.
- [x] Lead scoring rules engine, High/Medium/Low (PROP-405) — see
      `../lead-engine/lead_scoring.py`, 9/9 unit tests passing.
- [x] Google Calendar API integration for slot reading/booking (PROP-403)
      and SMS/WhatsApp confirmation dispatch (PROP-404) — see
      `../scheduling/README.md` for the underlying clients and their
      (mocked-credentials) test coverage.
- [x] Redis distributed locking on calendar slot keys to prevent
      double-booking (Sprint 4 risk mitigation) — verified with a real
      concurrent-booking-rejected test case.
