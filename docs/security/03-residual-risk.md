# 03: Verification and residual-risk report (Phase 5)

Date: 2026-12-11. Code: `test/dev` @ `0570462` plus uncommitted Phase 3 changes. Scope: the 61
controls in [`02-control-matrix.csv`](02-control-matrix.csv). Risk scores:
[`docs/governance/risk-register.md`](../governance/risk-register.md).

**Bottom line:** every P0 control is implemented in code or configuration and tested locally, except
two that are partial (AUTH-01 MFA has no dashboard UI; AI-02 lacks upload-time screening). Four P0
controls only take effect after deployment steps that need cloud or vendor access, which this
environment doesn't have. **Nothing has been verified on a real phone call, with a real Gemini
session, or in GCP.** Those checks are listed in §4 and are launch blockers.

> **Update 2026-12-17:** V6 and V8 are closed, V7 is closed for the pages tested, and V1's cause is
> fixed. CI's first scanner runs (2026-12-12) were triaged. Details are in the rows below. The sections
> otherwise describe 2026-12-11.

## 1. What was run (2026-12-11, local, real Postgres 16 + Redis 7, `propview_app` role)

| Suite | Result | Before this program |
|---|---|---|
| Tool Router | 163 passed | 75 |
| Orchestrator (non-live) | 234 passed | 140 |
| Admin API | 165 passed | 71 |
| Compliance | 161 passed | 69 |
| Prompts | 74 passed | 27 |
| Follow-up manager | 28 passed | 11 |
| Scheduling | 62 passed | 62 |
| Data retention | 5 passed | 0 (the job crashed on every run) |
| Fallback pipeline | 19 passed | 19 |
| Lead engine | 9 passed | 9 |
| DB migrations (privilege tests run as the real roles) | 16 passed | 4 |
| Red-team (deterministic) | 81 passed | — |
| Security + config lint (`tests/security`, `infra/livekit/tests`) | 106 passed | — |
| e2e-voice checker unit tests | 12 passed | 3 |
| **Total** | **1,135 passed, 0 failed** | |
| `ruff@0.17.6 check services tests db infra` | clean | |
| `terraform fmt -check` + `validate` (1.9.8, google 6.0.0) | valid | |
| Secret scan (DID, cloud keys, private keys in tracked files) | clean: the project DID appears only in `infra/livekit/inbound-trunk.json`, as before | |

Notes on the runs:

- `db/migrations` tests connect with their own superuser default for setup and then as the real roles.
  Run them **without** overriding `DATABASE_URL`. With the app URL they fail on setup, not on a real
  defect: one run failed that way, then 3/3 clean runs.
- `test_session_store::test_touch_refreshes_ttl` is timing-sensitive (seen once in Phase 3; clean in
  every run today).
- The Tool Router KB semantic test calls real Gemini embeddings (a key from `.env`), as before this
  program.

## 2. Scanners

| Scanner | Status |
|---|---|
| gitleaks, Semgrep, Trivy, Checkov, Syft SBOM, npm audit, pip-audit | **Wired into CI (`.github/workflows/security.yml`, `ci.yml`) but not executed.** No GitHub run has happened. The binaries weren't installed here, and auto-mode refused to run downloaded binaries. Expect the first run to surface findings that already exist; Checkov is report-only until baselined. |
| promtool (alert rules), hadolint | Not run. `alerts.yml` parses as YAML |
| Docker image builds | Not run (no Docker daemon). Non-root users and file permissions in the 7 images are **unverified at runtime** |

## 3. Deployment checklist (the controls pending deploy only take effect after these)

Do these in staging first; several changes break if applied piecemeal (risk R22).

1. **Secrets** (PV-SEC-01): create a `latest` version for every new Secret Manager ID (Twilio,
   SMTP, Razorpay, OAuth, `worker-drain-token`, `platform-database-url`, SIP digest, `call-token-*`).
   Cloud Run won't start, and workers fail closed, without them.
2. **DSNs and Redis** (PV-CRYPTO-01): add `sslmode=require` (or `verify-ca` + `sslrootcert`) to
   `database-url` and `platform-database-url`. Change `REDIS_URL` to
   `rediss://:<AUTH>@<host>:6378/0?ssl_ca_certs=<mounted CA>&ssl_cert_reqs=required`. Mount the
   `redis_server_ca_certs` output. **Applying the transit-encryption change replaces the Memorystore
   instance**, so in-flight Redis state (rate limits, verification codes, kill-switch flags) is lost.
   `startup_guard.py` refuses non-TLS URLs once `ENVIRONMENT=production`.
3. **Platform DB role** (PV-AUTH-06): set a password for `propview_platform_admin` from a secret.
4. **Terraform**: add `telephony_media_cidrs` to tfvars (new required variable); apply.
5. **SIP** (PV-TEL-01/02): ask LiveKit support to enable `allowed_addresses` enforcement; update the
   existing inbound trunk in place (re-running the setup script would create a second trunk). In the
   same window, run `provision_sip_trunk.py --harden-trunk TK…` (Twilio TLS + secure media). Verify a
   call over TLS with SAVP in the SDP, and that an INVITE from a non-allowlisted IP is rejected.
6. **Twilio** (PV-TEL-03, PV-CONS-01, PV-TEL-04): set the messaging webhook to
   `<PUBLIC_BASE_URL>/webhooks/twilio/sms`; set `TWILIO_AUTH_TOKEN` and `PUBLIC_BASE_URL` on the admin
   API; disable Twilio's own HELP auto-reply (it would answer twice); lock Geo Permissions to US.
7. **Tool Router IAM** (PV-INFRA-02): after one verified tool call in staging, set
   `tool_router_require_iam_invoker=true`. That sets `TOOL_ROUTER_ID_TOKEN_AUDIENCE`, and the
   orchestrator then sends a Google ID token.
8. **Proxy and HSTS**: set `TRUSTED_PROXY_IPS` to match the uvicorn forwarded-allow-ips setting, and
   `HSTS_ENABLED=true`.
9. **Admin API image**: it must include `services/compliance` plus the pinned spaCy model, or lead
   notes and transcript uploads return 503 (fail-closed masking). It already lacked `db/ingestion`
   for document uploads (a gap from before this program).
10. **Alerting**: configure an Alertmanager or Cloud Monitoring receiver; run promtool.
11. **Scheduler**: set `retention_job_image` / `followup_job_image`; confirm `DEFAULT_RETENTION_DAYS`
    or per-tenant policies exist (the retention job stops rather than deleting without a policy).
12. **CI**: push, triage the first security-scan results, then make Checkov blocking.

## 4. Not verified: launch blockers

| # | Item | Why it matters | How to close |
|---|---|---|---|
| V1 | **Cause found and fixed 2026-12-15:** google-genai 3.x defaults to API v1, where Live 404s; the client now pins `v1alpha`. Still needs a check of `gemini-3.8-live` specifically. Original finding: **Gemini Live returned HTTP 404** for `gemini-3.8-live` and `gemini-3.1-flash-live-preview` with the dev key (R21) | Every call may fall back to the tool-less cascade | Confirm the model ID and key tier; one live test call |
| V2 | Opening disclosure on a real call; production voice render (`generate_system_clips.py --voice Kore`) | R2, legal disclosure | Render the clips with a working key; listen; place a SIP test call |
| V3 | e2e-voice battery + new scenarios 16–21 and the red-team voice catalog against the real model | AI-identity, steering, card-number, prompt-extraction behavior is only prompt-level today | Run with a paid key; record the results in the model card |
| V4 | Fair Housing filter, escalation keywords and DTMF 0 against real caller audio over SIP | Guardrails act on transcripts whose live quality is unmeasured | SIP test calls with scripted utterances |
| V5 | Gemini accepting the stricter tool schemas (`additionalProperties:false`, `maxLength`) | A schema Gemini rejects would break every tool | One live session that fetches `/tools/schema` |
| V6 | **Closed 2026-12-17** (all 7 build, import their entrypoints as non-root, and have no fixable CRITICAL CVEs; this found tool-router and follow-up images that could not start, and a worker image without the fallback SDKs). Docker images build and run as non-root | Permission errors at startup | `docker build` + smoke run per image; Trivy |
| V7 | **Login, dashboard and settings checked 2026-12-17** behind nginx with no CSP errors; other pages not checked. Dashboard CSP doesn't break the app | Blank page if CSP blocks something | Load the dashboard behind nginx; check the console |
| V8 | **Closed 2026-12-17.** Dashboard support for MFA, re-auth and fragment tokens | MFA and re-auth flows are API-only, so owners can't use them | Dashboard changes (listed in §6) |

## 5. Residual risks that need explicit acceptance (exec owner sign-off)

| Risk | Why it remains | Proposed decision |
|---|---|---|
| Raw caller audio processed by Google (and Deepgram on fallback) (R12, PV-PRIV-04) | Inherent to speech-to-speech AI | Accept, conditional on a paid tier or Vertex (no training) + DPAs |
| Card number spoken aloud reaches the model before detection (R20, VOICE-08) | Streaming audio | Accept; the agent stops the caller and stored copies are masked |
| Audio/inaudible prompt injection depends on model robustness (VOICE-01) | No audio-level filter exists | Accept; tool gating limits the blast radius |
| First words of a bad agent reply are spoken before the output check (threat model §3) | Holding audio would add latency to every turn | Accept; detect, correct and alert |
| SMS OTP is NIST 800-63B "restricted" (SIM swap) | Only channel tied to the caller's number | Accept for low-value booking changes |
| Pattern-based guardrails miss paraphrases (known-miss list in `tests/redteam`) | Heuristics, not a classifier | Accept for now; revisit with a model-based classifier (P2) |
| Kill switch fails open during a Redis outage (R25) | Availability choice | Accept; env override exists |

## 6. Open work (not done in this program)

- **P1 partial:**
  - AI-02: upload-time KB screening.
  - AI-10: fallback tools and voicemail.
  - DISC-03: voicemail/callback.
  - COST-01: concurrency caps and minute budgets.
  - CONS-01: DNC scrub and recipient time zone.
  - LOG-01: hash chaining.
  - AUTH-05: browser binding, pending the dashboard.
  - PRIV-08: published policy.
  - CRYPTO-02: CMEK.
  - APPSEC-04: subprocess parsing for uploads.
  - RES-01: RTO/RPO and a restore test.
- **P1 not started:** TEL-05 (STIR/SHAKEN attestation signal).
- **P2 partial:**
  - AI-09 and BIAS-01: live runs, audio injection, stored results.
  - GOV-04: DPAs.
  - GOV-06: CODEOWNERS and branch protection.
  - GOV-09: named owners and the training record.
- **Dashboard changes** (done 2026-12-17; the flags named here still default to off):
  - handle `mfa_required`, `mfa_enrollment_required` and `reauth_required`;
  - add an MFA enrollment page;
  - read `#token=` from the link, then enable `ACCOUNT_LINK_TOKEN_IN_FRAGMENT`;
  - send `credentials:'include'` on calendar connect, then enable `GOOGLE_OAUTH_BROWSER_BINDING`.
- **Tool Router PII masking** uses regex because its image lacks Presidio. Switch to the shared
  `mask_pii` when the Dockerfile and lockfile are updated.
- **Legal:** every item in [`compliance-checklist.md`](../governance/compliance-checklist.md).
