# Tenant Admin API

Multi-tenant account, product, and admin endpoints, built on the
Row-Level Security schema. The API serves machine integrations
(per-tenant API keys) and browser users (owner/agent accounts).

## Setup

```bash
cd services/admin-api
pip install -r requirements.txt
cp .env.example .env
# generate ENCRYPTION_KEY: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
uvicorn main:app --reload --port 8001
```

The local dashboard runs at `http://localhost:5173` and the Admin API at
`http://localhost:8001`. `CORS_ORIGINS` in `.env.example` matches the
Vite default; update it if the dashboard is served from another origin.

### Bootstrapping an owner account for local dev

Every owner-gated route (dashboard session login, Calendar OAuth connect,
the localities endpoints) is unreachable on a fresh database: `POST
/auth/signup` emails a verification link, `email_provider.py` has no dev
transport and 503s without a real `SMTP_HOST`/`SMTP_FROM`, and even past
that the verification token is stored only hashed -- there's no way to
recover it locally either way.

```bash
cd services/admin-api
python bootstrap_owner.py --tenant-id default --email you@example.com
```

Writes the same `account_users` row signup would have, pre-verified,
through `tenant_connection()`. Prints a generated password if
`--password` is omitted. Dev only -- a real deployment still onboards
through signup plus a real SMTP transport.

## Auth

Closes `infra/observability/SECURITY_AUDIT.md` section 3's "no
service-to-service authentication" finding for this service. Per-tenant
API keys (`auth.py`), not a shared secret -- admin-api is tenant-facing
(one real caller per tenant), so a shared secret would let any tenant's
caller act as any other tenant.

```
POST /admin/tenants/{tenant_id}/provision
  Authorization: Bearer <PLATFORM_OPERATOR_TOKEN>
  -> {"tenant_id": "...", "admin_api_key": "<plaintext, shown once>"}
  -- Stage 1 of docs/AGENCY_ONBOARDING.md's onboarding flow. Every other
  -- route below requires the tenant's own key from this response, not
  -- the platform token.
```

Only the key's SHA-256 hash is ever stored
(`tenant_settings.admin_api_key_hash`) -- a fast hash is correct here
since these are high-entropy random tokens, not low-entropy human
passwords (no bcrypt/scrypt/argon2 needed). Re-provisioning a tenant
invalidates its previous key immediately.

## Agency accounts

The browser account API uses Argon2 password hashes and opaque,
short-lived session tokens. Only SHA-256 token hashes are stored. New
owners must verify their email before login; password-reset tokens are
single-use and reset revokes existing sessions. Owners can invite and
deactivate agent accounts. Owner-only operations include team management,
webhooks, OAuth connect, agency settings, listing writes, and document
uploads. Agents can use tenant-scoped read routes and edit leads and
appointments. Machine API keys remain supported for service integrations.

```
POST /auth/signup
POST /auth/{tenant_id}/verify-email
POST /auth/{tenant_id}/verification/resend
POST /auth/login
POST /auth/password-reset/request
POST /auth/password-reset/confirm
POST /auth/{tenant_id}/logout
GET  /auth/{tenant_id}/me
GET  /admin/tenants/{tenant_id}/team              -- owner session
POST /admin/tenants/{tenant_id}/team/invitations  -- owner session
POST /auth/{tenant_id}/team/accept
DELETE /admin/tenants/{tenant_id}/team/{user_id}  -- owner session
```

Email verification, password reset, and invitations use the provider-
agnostic email adapter (`email_provider.py`), with SMTP as the default.
Set `SMTP_HOST` and `SMTP_FROM`; configure the remaining SMTP variables
for the provider. `DASHBOARD_BASE_URL` controls the links in account
emails. These flows are tested with outbound mail replaced at the
provider boundary; delivery through a real SMTP account has not been
verified.

## Rate limiting

Closes `infra/observability/SECURITY_AUDIT.md` section 4's "no rate
limiting anywhere" finding for this service. `rate_limit.py`: 30
requests / 60s per `tenant_id` for normal tenant-scoped operations, plus a
separate dashboard-read bucket defaulting to 300 requests / 60s per
tenant, and a 5 requests / 60s limit for `/provision`
(mints/rotates a tenant's credential — a materially more sensitive
action than a listing upload). Dashboard reads do not consume the normal
write/API budget. Limits are configurable via
`RATE_LIMIT_ADMIN_REQUESTS_PER_WINDOW`,
`RATE_LIMIT_DASHBOARD_REQUESTS_PER_WINDOW`,
`RATE_LIMIT_PROVISION_REQUESTS_PER_WINDOW`, and
`RATE_LIMIT_WINDOW_SECONDS`.

## Platform tenant registry

These operator-only routes require
`Authorization: Bearer <PLATFORM_OPERATOR_TOKEN>`, not a tenant API key.
The backing `tenants` and `tenant_phone_numbers` tables have no direct
grants to `propview_app`; the API uses restricted registry functions from
`db/migrations/011_tenant_registry_settings_usage.sql`.

```
GET /admin/platform/tenants
POST /admin/platform/tenants
  {"slug": "austin-realty", "name": "Austin Realty", "status": "active", "plan": "starter"}
GET /admin/platform/phone-numbers
PUT /admin/platform/phone-numbers
  {"tenant_id": "austin-realty", "phone_number": "+15125550123"}
DELETE /admin/platform/phone-numbers
  {"phone_number": "+15125550123"}
```

Tenant provisioning also ensures a registry row exists. A production
worker resolves inbound calls by the dialed E.164 number; no mapping,
missing number, or inactive tenant ends the call instead of using a
default tenant. The registry lookup uses the LiveKit
`sip.trunkPhoneNumber` attribute; real SIP-call verification is still
pending.

## Product write APIs

These tenant-scoped routes use `tenant_connection()` and Postgres RLS.
Owner sessions or machine API keys may manage listings, settings, and
documents; owner and agent sessions may update leads and appointments.

```
POST /admin/tenants/{tenant_id}/listings/upload-csv
  multipart/form-data: file=<CSV with the ListingUpload core fields>
  -> {"inserted": 1, "ids": [42], "errors": []}

PATCH /admin/tenants/{tenant_id}/leads/{lead_id}
  {"status": "qualified", "notes": "Requested a showing"}

PATCH /admin/tenants/{tenant_id}/appointments/{appointment_id}
  {"scheduled_at": "2026-11-15T17:00:00+00:00"}
  -- or {"status": "cancelled"}

PATCH /admin/tenants/{tenant_id}/properties/{property_id}
DELETE /admin/tenants/{tenant_id}/properties/{property_id}
POST /admin/tenants/{tenant_id}/knowledge-base/documents
  multipart/form-data: file=<.pdf, .txt, or .md>, source_type=<type>
  -- wraps db/ingestion helpers and Gemini embeddings. A real Gemini
     embedding request through this route has not been verified.
```

## Calendar OAuth

```
GET /admin/tenants/{tenant_id}/calendar/google/status
GET /admin/tenants/{tenant_id}/calendar/google/connect  -- owner session
GET /auth/calendar/google/callback
```

The flow signs tenant-bound, expiring state, consumes it once, exchanges
the authorization code, and stores credentials encrypted at rest. The
callback's provider exchange is tested with a fake HTTP client.

**Live-verified against a real Google account, 2026-12-07** (tenant
`default`): the full connect -> consent -> callback -> encrypted storage
path, confirmed directly in the database (`calendar_provider=
'google_calendar'`, credentials non-null) and via the `audit_log`
`calendar.oauth_connected` entry. `_CALENDAR_SCOPE` was fixed before this
run -- it previously requested `calendar.events` only, which authorizes
`events().insert` but not `freebusy().query` (Google's reference accepts
`calendar.readonly`/`calendar`/`calendar.events.freebusy` for that call),
a gap that would have let a tenant connect successfully and then 403 on
every single availability check. Full procedure, including two real
PowerShell/Swagger gotchas hit along the way, is in CLAUDE.md section 33.

**Still unverified**: a live `find_open_slots()` call actually succeeding
against this connection -- i.e. that the `calendar.events.freebusy` grant
works end-to-end in practice, not just that Google's consent screen
accepted the request for it. See `services/scheduling/calendar_client.py`.

Requires `GOOGLE_OAUTH_CLIENT_ID`/`_CLIENT_SECRET`/`_REDIRECT_URI`/
`_STATE_SECRET` in `.env` (none in `.env.example` by design -- never
commit real values, section 7). Also requires an owner account to call
`/connect` -- see "Bootstrapping an owner account" above.

## Webhooks and notifications

```
GET    /admin/tenants/{tenant_id}/webhooks
POST   /admin/tenants/{tenant_id}/webhooks
PATCH  /admin/tenants/{tenant_id}/webhooks/{webhook_id}
DELETE /admin/tenants/{tenant_id}/webhooks/{webhook_id}
POST   /admin/tenants/{tenant_id}/webhooks/{webhook_id}/rotate-secret
GET    /admin/tenants/{tenant_id}/webhooks/{webhook_id}/deliveries
```

Only owners manage webhooks. Signing secrets are encrypted and returned
only on creation or rotation. HTTPS targets are checked against private
and reserved addresses. Events are `lead.created`, `lead.qualified`,
`appointment.booked`, and `call.completed`; delivery is at-least-once.
Hot-lead and appointment emails are queued in a tenant-scoped outbox.

Run `python event_dispatcher.py` from this service to drain webhook and
email outboxes. It is a one-shot entrypoint intended for periodic
scheduler invocation; no production scheduler or real webhook receiver
is configured in this repository.

FastAPI publishes interactive API documentation at `/docs` and the
OpenAPI schema at `/openapi.json`.

## Billing (Phase 5)

```
GET  /admin/tenants/{tenant_id}/billing
POST /admin/tenants/{tenant_id}/billing/subscription
  {"plan_slug": "agency"}
POST /webhooks/razorpay
  X-Razorpay-Signature: <HMAC-SHA256 of the exact raw body>
  X-Razorpay-Event-Id: <provider event ID, when supplied>
```

The global `billing_plans` catalog is read-only to `propview_app`;
platform operators configure its prices, monthly quotas, and Razorpay
test-plan IDs during deployment. The tenant subscription and webhook
idempotency ledger use forced RLS. Checkout refuses to run unless
`RAZORPAY_KEY_ID` has the `rzp_test_` prefix, the key secret exists, and
the selected catalog plan has a price and test-plan ID. Subscription
creation is through a provider interface and makes a call only to
Razorpay's documented `/v1/subscriptions` API.

The webhook endpoint validates `X-Razorpay-Signature` against the exact
unmodified request bytes with HMAC-SHA256 before reading event data.
Repeated event IDs are accepted idempotently; status updates are tenant
scoped. Webhook processing also requires configured Razorpay test-mode
credentials and rejects live-mode keys. No live credentials, Razorpay
account, payment, or real provider webhook has been verified.

Current-month `usage_events` are compared with the current plan's call,
SMS, and WhatsApp quotas. The API returns advisory warnings at 80% and at
the limit; there is deliberately no blocking path into call handling or
message delivery. No production prices or quotas are seeded. A test-mode
checkout remains unavailable until the operator configures catalog rows
and Razorpay test plan IDs. See the [Razorpay subscription API](https://razorpay.com/docs/api/payments/subscriptions/create-subscription/)
and [subscription webhook events](https://razorpay.com/docs/webhooks/subscriptions/)
plus the [webhook signature validation guide](https://razorpay.com/docs/webhooks/validate-test/).

## Tenant API

All routes below require `Authorization: Bearer <tenant's admin_api_key>`
(from `/provision` above) except `/health`.

```
POST /admin/tenants/{tenant_id}/listings
  {"listings": [{"address": "...", "city": "...", "state": "...", "property_type": "house", "price": 500000, "amenities": ["pool"]}]}
  -> {"inserted": 1, "ids": [42]}

PUT /admin/tenants/{tenant_id}/calendar-credentials
  {"provider": "google_calendar", "credentials": {"access_token": "...", "refresh_token": "..."}}
  -> {"status": "ok"}
  -- encrypted at rest (Fernet, services/admin-api/crypto.py) before storage.
  -- retained for machine integrations; browser users connect through the
     Calendar OAuth flow above.

GET /admin/tenants/{tenant_id}/calendar-credentials
  -> {"provider": "google_calendar", "credentials": {...}}
  -- machine API key only; never expose this response to a browser client.

PUT /admin/tenants/{tenant_id}/branding
  {"agency_name": "Austin Realty"}
  -> {"status": "ok"}
  -- docs/AGENCY_ONBOARDING.md Stage 2b. Looked up per call by
  -- services/orchestrator/tenant_branding.py, replacing the old
  -- process-level AGENCY_NAME env var for any tenant that's set this.

GET /admin/tenants/{tenant_id}/branding
  -> {"agency_name": "Austin Realty"}

PUT /admin/tenants/{tenant_id}/settings
  {"broker_transfer_number": "+15125550124", "sms_sender_number": "+15125550125",
   "whatsapp_sender_number": "+15125550126", "time_zone": "America/Chicago",
   "business_hours_start_hour": 9, "business_hours_end_hour": 17,
   "voice_name": "Kore", "greeting": "Thanks for calling Austin Realty."}
GET /admin/tenants/{tenant_id}/settings
  -> the configured operational settings; unset values are null.
  -- Business hours must be set or cleared as a valid start/end pair.

GET /admin/tenants/{tenant_id}/usage/monthly
  -> {"items": [{"month": "...", "event_type": "call", "event_count": 1, "units": 1}]}
  -- tenant-scoped monthly aggregation from the RLS-protected usage ledger.

GET /admin/tenants/{tenant_id}/properties
GET /admin/tenants/{tenant_id}/leads
GET /admin/tenants/{tenant_id}/appointments
GET /admin/tenants/{tenant_id}/calls
GET /admin/tenants/{tenant_id}/calls/{call_id}
GET /admin/tenants/{tenant_id}/stats
  -- dashboard read endpoints; all data access uses tenant_connection()
     and is isolated by Postgres RLS.

GET /health
  -- checks the Admin API process, a real Postgres query, and Redis PING;
     dependency failures are reported in the JSON response.
```

## Testing

```bash
DATABASE_URL=postgresql://propview_app:devpassword@localhost/propview_dev \
ENCRYPTION_KEY=<a fernet key> python -m pytest tests/ -v
```

**Verified passing** 2026-09-03: 9/9 against real Postgres — listing
upload with correct row counts, invalid enum rejected with 422, tenant
isolation confirmed by directly querying as a different tenant context
(not just trusting the app-level filter), and the calendar-credentials
roundtrip confirmed genuinely encrypted at rest (asserted the plaintext
token literally does not appear in the stored bytes, not just that the
API "works"). **Extended 2026-09-10**, now 17/17: 6 auth cases (provisioning,
wrong/missing platform token rejected, a tenant route rejected without a
token, one tenant's own valid key confirmed rejected against a
*different* tenant's routes -- the actual point of per-tenant keys, not
just "auth exists" -- and re-provisioning confirmed to invalidate the old
key) plus 3 for the new branding endpoint (roundtrip, upsert overwrites,
missing returns null). Also live-verified end to end outside pytest:
`curl` through provision → upload a listing and set branding with the
returned key → query both back, plus confirming `search_properties`
reaches the same data via a real running Tool Router using its own
shared secret, and that a wrong/missing credential gets a real 401 from
each service, not a local mock.

**Verified passing** 2026-09-10: 5 more cases (`test_rate_limit.py`) for
the new per-tenant rate limiting — under-limit allowed, over-limit
rejected with 429, independent tenants have independent budgets, and a
lower-limit route sharing a budget with an already-incremented
higher-limit route correctly rejects sooner. Also live-verified against
real running instances: 35 real calls in a tight loop against the
then-configured shared 30/60s limit returned exactly 29×200 then 6×429 —
the limit fired at precisely the configured threshold. Full suite at that
time was 21/21.

The dashboard read routes have focused integration coverage in
`tests/test_dashboard_reads.py`, using the real Postgres and Redis
services. It exercises all six routes and verifies a call belonging to
another tenant is not readable. The independent dashboard bucket has a
separate Redis-backed limit test in `tests/test_rate_limit.py`.
**Verified passing 2026-11-13**: the focused dashboard-read, rate-limit,
and Admin API regression selection passed 27/27 tests against real
Postgres and Redis.

**Verified 2026-11-15**: all 40 Admin API tests passed against real
Postgres and Redis. The account/product integration coverage includes
signup/verification/login/reset, sessions and owner/agent permissions,
CSV and CRM writes, OAuth state/replay and encrypted credential storage,
webhook event generation/signatures/retry, email outbox creation, and the
live Postgres/Redis health checks. SMTP and Google's token endpoint are
stubbed only at their outbound API boundaries; no external account is
claimed as live-verified.

## Security controls (2026-12-11)

Controls from `docs/security/tools/gen_control_matrix.py`, implemented in
this service and in migrations 021/022. New settings are listed at the end
of `.env.example`.

- **PV-AUTH-06 -- DB least privilege (migration 021).** `propview_app` can
  no longer EXECUTE the registry writers (`platform_ensure_tenant`,
  `platform_upsert_tenant`, `platform_set/remove_tenant_phone_number`).
  They belong to the NOLOGIN role `propview_platform`, reached only by the
  login role `propview_platform_admin` through `PLATFORM_DATABASE_URL`
  (`db.platform_connection()`), used by the operator endpoints alone; unset
  -> those endpoints answer 503, never fall back to the app role, and a
  superuser/BYPASSRLS URL is refused. `platform_register_tenant` /
  `platform_activate_tenant` now refuse any slug other than the RLS-scoped
  `app.tenant_id`. Tenant self-deletion uses the new
  `platform_suspend_current_tenant()`. The call path (resolve/list
  functions) is unchanged. `audit_log` is INSERT/SELECT-only for
  `propview_app`, its actor FK is dropped (deleting a user no longer
  rewrites audit rows), tenant deletion no longer deletes it, and only the
  platform-only `platform_purge_audit_log()` can remove rows.
  `propview_platform_admin` has no password in the migration: set it from
  the secret manager wherever password auth is enforced.
- **PV-AUTH-01 -- admin auth.** TOTP MFA (`mfa.py`; enroll -> confirm ->
  `mfa_code`/`recovery_code` required at login), secrets MultiFernet-
  encrypted, 10 SHA-256-hashed one-time recovery codes, replay of an
  accepted step refused. `MFA_REQUIRED_FOR_OWNERS` (default **false**, so
  existing owners are not locked out): when true, an owner without MFA can
  reach only `/auth/{tenant}/mfa*`, `/me`, `/logout`, `/reauthenticate`
  (403 `mfa_enrollment_required`). Bundled common-password screen
  (`password_policy.py`, `data/`) on signup, reset and invite accept -- no
  network call; a breached password not in the list is accepted. Per-account
  lockout (10 failures / 15 min, Redis, identical for unknown accounts) on
  top of the per-IP budget. Forwarded client IPs are trusted only from
  `TRUSTED_PROXY_IPS` (uvicorn's `ProxyHeadersMiddleware`); run uvicorn
  with a matching `--forwarded-allow-ips`. Duplicate-slug signup returns
  the same 200 as success and emails the requester instead of a 409.
- **PV-AUTH-02 -- sessions.** 30-minute idle timeout
  (`SESSION_IDLE_MINUTES`) on top of the 8 h absolute TTL. Re-auth within
  10 min (`POST /auth/{tenant}/reauthenticate`: password, or TOTP/recovery
  code once MFA is on; login counts) is required for privacy export/delete,
  subject export/delete, webhook create/rotate (both reveal a secret), MFA
  enroll/disable/recovery-code regeneration and tenant kill-switch changes;
  otherwise 403 `reauth_required`. Machine API keys are exempt (cannot
  re-auth interactively). Account-link tokens are only accepted in POST
  bodies; `ACCOUNT_LINK_TOKEN_IN_FRAGMENT=true` moves them to `#token=` in
  emails once the dashboard reads the fragment.
- **PV-TEL-03 / PV-CONS-01 -- `POST /webhooks/twilio/sms`**
  (`twilio_webhooks.py`): `X-Twilio-Signature` checked with twilio's
  `RequestValidator` against `PUBLIC_BASE_URL` + path; unset token/URL ->
  500, bad/missing signature -> 403. STOP-family keywords append a
  `consent_records` row (marketing, granted=false); START/UNSTOP
  granted=true; HELP replies with TwiML help text. Contract: a contact's
  latest `purpose='marketing'` row decides; granted=false = no marketing
  or nurture SMS.
- **PV-AI-01 (admin side)** -- `agency_name` (<= 80) and `greeting`
  (<= 500) are validated at write time (`prompt_inputs.py`): single line,
  printable, no markup/template characters, no instruction-like wording.
- **PV-TEL-04** -- `broker_transfer_number` must be NANP, non-premium
  (900, 976 exchange, 500/52x/533/544/566/577/588 PCS, 700, N11 refused),
  US only unless `TRANSFER_ALLOWED_COUNTRIES` / `..._INTERNATIONAL_PREFIXES`
  allow more (Caribbean NANP and Canada count as international).
- **PV-DISC-04** -- kill-switch API (`kill_switch.py`): Redis keys
  `propview:killswitch:global` / `propview:killswitch:tenant:{id}`, value
  `{"reason","set_by","set_at"}`; operator sets/clears both, owners their
  own tenant (not one the platform set); every change audited.
- **PV-APPSEC-01/02** -- `http_hardening.py`: nosniff, `Referrer-Policy:
  no-referrer`, `X-Frame-Options: DENY`, `Cache-Control: no-store`, API CSP
  `default-src 'none'; frame-ancestors 'none'` (not on `/docs`), HSTS when
  `HSTS_ENABLED`; 1 MiB body limit (5/6/11 MiB on listing JSON, CSV and
  document uploads); 422 bodies carry only `type`/`loc`/`msg`.
- **PV-PRIV-07** -- `POST /admin/tenants/{id}/privacy/subjects/{export,delete}`
  (`dsar.py`) by phone or email, owner + recent re-auth, audited by id.
  Keeps billing `usage_events` and an SMS-opt-out suppression stub; Google
  Calendar events are reported, not deleted. NEEDS LEGAL REVIEW.
- **PV-PRIV-02 (admin part)** -- `source_type=transcript` knowledge uploads
  and `leads.notes` are masked with `../compliance/pii_masking.py` before
  embedding/storage (`pii.py`); without Presidio + `en_core_web_sm` those
  writes fail closed with 503.
- **PV-AUTH-05** -- PKCE S256 on the Google flow (verifier encrypted,
  single use); opt-in browser binding cookie (`GOOGLE_OAUTH_BROWSER_BINDING`).
- **PV-APPSEC-03** -- deliveries add `X-Propview-Webhook-Signature:
  t=<unix>,v1=<hmac_sha256(secret, "<t>." + body)>` and
  `X-Propview-Timestamp` (receivers: reject |now - t| > 300 s); the old
  `X-Propview-Signature: sha256=...` is still sent, deprecated. The
  connection is pinned to the validated IP (Host header + TLS SNI keep the
  hostname, so certificate verification is unchanged).

Also fixed in passing: `db.py`'s pool never registered the pgvector codec,
so every real knowledge-document upload failed with `DataError` at insert
(found by the PV-PRIV-02 test); the phase-3 broker-number test generated
random NXX codes that could start with 0/1.

**Verified 2026-12-11**: full suite 165/165 against real Postgres + Redis
as `propview_app` (baseline before these changes 71/71), plus
`db/migrations/tests` 16/16 (12 new privilege tests run as the real
`propview_app` / `propview_platform_admin` roles) and
`services/data-retention/tests` 5/5. New files: test_mfa.py 15,
test_session_idle_timeout.py 5, test_twilio_webhook_signature.py 11
(signed with twilio's own `compute_signature`), test_prompt_input_validation.py
21, test_transfer_destination_validation.py 21, test_kill_switch_api.py 4,
test_error_no_echo.py 4, test_dsar_subject.py 4, test_pii_masking_admin.py 3
(real Presidio/spaCy; embedding call faked at the provider boundary),
test_oauth_pkce.py 2 (Google token endpoint faked), test_webhook_signature_v1.py
4 (one real pinned HTTPS request to example.com). Not verified: a real
Twilio-originated webhook, a real Google PKCE exchange, Docker image
(needs the compliance module + spaCy model, see the gap below).

## Definition of Done (from Sprint Plan)

- [x] Tenant Admin API endpoints for uploading listings and calendar keys.
- [x] Calendar credentials encrypted at rest.
- [x] Authentication/authorization on the admin endpoints — per-tenant API
      keys, see "Auth" above. Closes the gap
      `infra/observability/SECURITY_AUDIT.md` flagged as the platform's
      single biggest security finding.
- [x] Tenant-scoped dashboard read endpoints and a separate read-rate
      budget. See the API and Testing sections above.
- [x] Platform tenant/phone-number registry routes, operational settings,
      and tenant-scoped monthly usage reporting.
- [x] Argon2 owner/agent accounts, email verification, password reset,
      short-lived sessions, team invitations, and tenant-scoped audit log.
- [x] Lead and appointment updates, listing update/delete and CSV upload,
      plus a tenant-scoped knowledge-document upload wrapper.
- [x] Google Calendar OAuth state flow and encrypted credential storage;
      **live-verified against a real Google account 2026-12-07** (connect
      through encrypted storage). A real `find_open_slots()` freebusy
      call against the connection is still unverified.
- [x] Per-tenant webhook configuration, encrypted signing secrets,
      delivery log, retries, and email notification outbox.
- [x] SMTP-default email adapter and published OpenAPI documentation.
- [x] Browser dashboard uses the owner/agent session API; machine API
      keys are not stored in browser local storage.
- [x] Google Calendar live-verified against a real provider account
      (see above) -- [ ] the freebusy call itself is the remaining piece.
- [ ] Configure and live-verify SMTP with a real provider account --
      signup is currently unusable without it (503 on every attempt, no
      dev transport); run the dispatcher from a production scheduler.
- [x] Phase 5 billing foundation: test-mode subscription creation, signed
      idempotent webhooks, and non-enforcing monthly usage warnings.
      Real Razorpay payments and webhook delivery remain unverified.

**Verified 2026-11-15**: the focused Admin API regression set, including
billing, passed 31/31 against real Postgres and Redis using the
`propview_app` role (`NOSUPERUSER NOBYPASSRLS`). Razorpay API calls were
checked with a fake HTTP boundary; no external payment or webhook was
claimed as verified.

Security gaps recorded 2026-12-11 (see "Security controls" above):

- [x] Admin API Docker image can mask PII: it now includes
      `pii_masking.py`, the pinned spaCy model and the `db/ingestion`
      helpers. **Verified 2026-12-17** by masking a phone number inside the
      built image (`scripts/smoke_test_images.sh`, also run in CI).
- [x] Dashboard: MFA sign-in, enrollment and recovery codes, the re-auth
      prompt, fragment tokens, and `credentials: 'include'` on calendar
      connect. **Verified 2026-12-17** in a browser against the built
      images with `MFA_REQUIRED_FOR_OWNERS=true`. The calendar binding
      cookie was not exercised against real Google. The three opt-in flags
      still default to off; turn them on per deployment.
- [ ] Audit log is append-only but not hash-chained (PV-LOG-01 target).
- [ ] Inbound Twilio webhook not yet exercised by real Twilio traffic.
