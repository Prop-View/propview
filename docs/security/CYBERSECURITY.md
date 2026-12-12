# Propview — Cybersecurity & AI Governance Program

**This is the single record of all security and AI-governance work on Propview.** Each phase
appends to it: what was done, what was found, what was decided, and where the evidence lives.
Detailed artifacts are linked rather than repeated here.

| | |
|---|---|
| System | Propview: multi-tenant, inbound AI voice agent for US real-estate agencies |
| Code baseline | `test/dev` @ `0570462` (2026-12-08) |
| Program started | 2026-12-10 |
| Engagement brief | Bring the codebase to industry-standard security and AI governance for US deployment, in 5 phases with an approval checkpoint after each |
| Current phase | **Phases 3, 4 and 5 complete (2026-12-11), uncommitted.** Deployment checklist and launch blockers: [`03-residual-risk.md`](03-residual-risk.md). Leadership view: [`04-executive-summary.md`](04-executive-summary.md). |
| Legal position | Technical controls only. Every regulatory item is marked **NEEDS LEGAL REVIEW**; nothing here is legal sign-off. State-law items are marked *verify current status*. |

---

## 1. Phase status

| Phase | Scope | Status | Output |
|---|---|---|---|
| 1. Discovery | Architecture, data flows, trust boundaries, data classification, AI-BOM/SBOM inputs, gap scan | ✅ Done 2026-12-10 | [`00-architecture.md`](00-architecture.md) |
| 2. Threat model + control matrix | STRIDE + MITRE ATLAS; matrix against OWASP, NIST, ISO, SOC 2, US law | ✅ Done 2026-12-10 | [`01-threat-model.md`](01-threat-model.md), [`02-control-matrix.csv`](02-control-matrix.csv) |
| 3. Implementation | P0 → P1 → P2 controls, one PR-sized change set each, with tests | ✅ Done 2026-12-11 (approved 2026-12-10; phases 3–5 approved together 2026-12-11). P0: 14 implemented, 4 pending deploy, 2 partial | §11 below |
| 4. Governance docs | `docs/governance/*` (AI use policy, model/system card, AI-BOM, risk register, IR plan, vendor register, …), `SECURITY.md`, kill switch | ✅ Done 2026-12-11 | [`docs/governance/`](../governance/README.md), [`SECURITY.md`](../../SECURITY.md); kill switch = PV-DISC-04 (§11.4) |
| 5. Verification | Full tests + scanners + red-team; evidence links in the matrix; residual-risk report; executive summary | ✅ Done 2026-12-11 (local scope; scanners wired, not yet run in CI; nothing live-call verified) | [`03-residual-risk.md`](03-residual-risk.md), [`04-executive-summary.md`](04-executive-summary.md) |

## 2. Rules this program operates under

1. Work in phases; stop at each checkpoint for approval. No code is edited before Phase 3 is approved.
2. Discover the architecture from the code, not from assumptions. Where READMEs claim more than
   the code does, the code is what we record.
3. Every control maps to at least one requirement ID in the control matrix.
4. Never weaken functionality silently. Behavior changes (latency, call flow, features) are flagged up front.
5. Never commit secrets, real PII, or real phone numbers. Synthetic test data only.
6. Legal and regulatory items get technical controls plus a NEEDS LEGAL REVIEW flag.
7. Prefer maintained libraries over hand-rolled crypto, auth, or sanitization.

Repo-specific rules from `CLAUDE.md` that security work must also respect: `DATABASE_URL` must use the
`propview_app` role, never a superuser (or the RLS tests pass vacuously); every query goes through
`tenant_connection()`; a new table needs a new RLS policy; `ENCRYPTION_KEY` and
`INTERNAL_SERVICE_TOKEN` must match across services; the `CALL_TOKEN_*` Ed25519 pair is split
(private → orchestrator only, public → tool-router only); tests hit real Postgres/Redis, not mocks.

---

## 3. Activity log

| Date | Activity | Result |
|---|---|---|
| 2026-12-10 | Pulled `origin/test/dev` (39 commits, fast-forward to `0570462`); applied migrations 016–020 (incl. `016_compliance_events`); reinstalled admin-api, compliance, orchestrator, vap-sidecar deps | New sequences checked: `propview_app` already has USAGE (no grant needed). Spot tests: admin-api booking-hours 17/17, tool-router appointment changes 11/11. |
| 2026-12-10 | **Phase 1 discovery.** Four parallel read-only passes (voice path; APIs/auth; data at rest; deploy/supply chain), then hand verification of the high-severity findings against source | `00-architecture.md`: CONTEXT filled from code, 18 components, Mermaid data flow with 7 trust boundaries, data classification, AI-BOM, SBOM inputs, 22 gaps |
| 2026-12-10 | **Phase 2 threat model and control matrix** | `01-threat-model.md`: STRIDE per component and boundary, ATLAS mapping, voice-threat dispositions, 21 scored risks, top 15. `02-control-matrix.csv`: 234 rows, 16 framework groups, 61 controls |
| 2026-12-10 | Phase 2 approved. **Phase 3 change set 1: PV-AUTH-04** (Tool Router per-call signed token) | Implemented and verified; see §11.1. Tool Router 75/75, orchestrator 140/140 (non-live), ruff clean, live check against a real uvicorn Tool Router. Matrix regenerated (2 implemented, 30 not started). |
| 2026-12-10 | **Phase 3 change set 2: PV-CALLER-01** (caller step-up verification) | Implemented and verified; see §11.2. Tool Router 100/100 (repeatable), orchestrator 140/140, prompts 27/27, ruff clean. Matrix: 3 implemented, 29 not started. |
| 2026-12-11 | User approved running Phases 3 (remaining), 4 and 5 together. Remaining Phase 3 work split into four parallel change sets with disjoint file ownership: call path, Admin API + DB, infra + supply chain, Tool Router + prompts + SMS | All four completed (interrupted once by a usage limit and resumed). See §11.3–11.6 |
| 2026-12-11 | Integration follow-ups by the lead: guardrail Prometheus metric + 2 alerts, Google ID token for Tool Router IAM invoker, `startup_guard.py` (refuse dev secrets / non-TLS DSNs in production) + `ENVIRONMENT=production` in Terraform | §11.7. Orchestrator 234/234, security 106/106, Terraform valid |
| 2026-12-11 | **Phase 4 governance pack** (13 documents + `SECURITY.md`) | `docs/governance/` |
| 2026-12-11 | **Phase 5 verification**: every suite re-run by the lead with a clean env against real Postgres/Redis; ruff; terraform validate; secret scan; matrix regenerated | 1,135 passed, 0 failed. Matrix: 31 implemented, 11 pending deploy, 17 partial, 1 not started, 1 risk acceptance. Report: `03-residual-risk.md` |

---

## 4. What the system is (from Phase 1)

| Field | Answer |
|---|---|
| Call direction | **Inbound only.** No outbound call code. Outbound *SMS*: booking confirmation, pre-transfer broker summary, no-show and nurture follow-ups. |
| Telephony | Twilio Elastic SIP Trunk → LiveKit SIP → LiveKit room (WebRTC) |
| AI | Gemini Live speech-to-speech (`gemini-3.8-live`). Fallback: Deepgram `nova-2` → OpenAI `gpt-4o-mini` → Cartesia `sonic-2`. Embeddings: `gemini-embedding-001`. Local: Silero VAD, spaCy + Presidio. |
| Data | Consumer PII (name, phone, email), budget range, appointments, transcripts. **No PHI, no card data by design, no children's data, no voiceprints.** |
| Agent tools | search properties / details / knowledge base, update lead, check calendar, book, reschedule, cancel, transfer to human. No payments. |
| Recording | No audio recorded. Transcripts: raw in Redis (4h), masked in Postgres. |
| Deployment | GCP via Terraform: Cloud Run, a GCE worker group, Cloud SQL, Memorystore, Secret Manager. **No Kubernetes.** |

**Security controls that already existed before this program** (Phase 1 corrected the brief's
assumption of "no controls"): Postgres FORCE RLS tenant isolation as a `NOBYPASSRLS` role, fail-closed;
constant-time shared-secret auth on Tool Router; per-tenant API keys (SHA-256); argon2id user
accounts with owner/agent roles and single-use reset; Presidio PII masking on Postgres writes;
MultiFernet encryption plus a rotation script for calendar credentials and webhook secrets;
HMAC-verified Razorpay webhooks; SSRF-checked, signed outbound webhooks; Fair Housing filter;
GCP Secret Manager in Terraform; hash-pinned Python lockfiles; `pip-audit` in CI; draft privacy
policy, DPA, and terms.

---

## 5. Key findings

All of these were verified against source; citations are in `00-architecture.md` §6.

**Critical**
1. **Caller ID alone authorizes appointment changes.** Anyone spoofing a caller's number can
   cancel or move their viewings and hear the details (`cancel_appointment.py`, `_appointment_context.py`).
2. **The SIP trunk accepts calls from any source** (`allowed_addresses: []`, no credentials), and
   the PSTN leg is unencrypted (SIP over TCP, no SRTP).
3. **Tool Router trusts `tenant_id` from the request body**, defaulting to `"default"`. One
   leaked shared token exposes every tenant.
4. **No call-recording/transcription disclosure and no consent record.** The AI disclosure is
   only a prompt instruction, and the fallback path skips it.
5. **Raw PII in logs and Redis** (tool arguments, Fair Housing utterances; Redis has no AUTH/TLS).

**High:** no prompt-injection hardening (tenant text in system instructions); no call
duration/turn/cost limits; no kill switch and no guaranteed path to a human; unauthenticated
worker `POST /drain`; app DB role can reroute DIDs via SECURITY DEFINER functions; Fair Housing
filter in shadow mode by default; SMS follow-ups without consent/STOP handling; no admin MFA;
retention job unscheduled; no per-subject DSAR; mutable audit log.

**Medium:** root containers, CI without SAST/secret/image/IaC scanning or SBOM, no TLS to
Postgres/Redis inside the VPC, alerts never delivered, local compose defaults.

**README claims corrected by the code:** Fair Housing enforcement is shadow mode by default,
not active; Tool Router auth is one global secret, not "per-tenant"; "persisted with PII
masking" is true only for Postgres; "already encrypted (DTLS-SRTP)" is true only for the WebRTC leg.

---

## 6. Top 15 risks (from Phase 2, Likelihood × Impact)

| # | Risk | Score |
|---|---|---|
| 1 | No recording/transcription disclosure or consent record; AI disclosure unverified, skipped on fallback | 20 |
| 2 | Spoofed caller ID cancels/moves/learns another person's appointments | 16 |
| 3 | Unauthenticated SIP ingress (cost + capacity abuse) | 16 |
| 4 | Denial of wallet: no call duration/turn/idle limits | 16 |
| 5 | Fair Housing steering by the agent; filter in shadow mode, no output check | 15 |
| 6 | Caller PII in logs, unauthenticated Redis, broker SMS | 12 |
| 7 | SMS follow-ups without consent ledger/STOP handling (TCPA) | 12 |
| 8 | Agency account takeover (no MFA, weak throttling, no headers) | 12 |
| 9 | AI provider retention/training on caller audio (free-tier terms) | 12 |
| 10 | No kill switch or guaranteed path to a human | 12 |
| 11 | Hallucinated commitments / prohibited advice | 12 |
| 12 | Spoken prompt injection → prompt leak / off-policy speech | 12 |
| 13 | Tool Router trusts body `tenant_id` → cross-tenant compromise if the token leaks | 10 |
| 14 | App role can reroute DIDs / suspend tenants via SECURITY DEFINER functions | 10 |
| 15 | Retention not enforced; no per-subject DSAR; deleted data in backups | 9 |

## 7. Control coverage (from Phase 2)

61 internal controls (`PV-*`) mapped onto 234 framework requirements. Status counts at the
end of Phase 2: **1 implemented, 28 partial, 1 risk acceptance proposed, 31 not started.**
After Phase 3 change set 2: 3 implemented, 28 partial, 1 proposed, 29 not started.
**Now (2026-12-11, end of Phase 5): 31 implemented, 11 implemented-pending-deploy, 17 partial,
1 risk acceptance proposed, 1 not started (PV-TEL-05).** P0: 14 implemented, 4 pending deploy
(SEC-01, TEL-01, TEL-02, TEL-03), 2 partial (AUTH-01: MFA has no dashboard UI; AI-02: no
upload-time KB screening). The status "Implemented - pending deploy" means the code or config is
done and tested locally but only takes effect after cloud/vendor steps (`03-residual-risk.md` §3).
Per-row detail is in `02-control-matrix.csv`; residual scores in `docs/governance/risk-register.md`.

| Priority | Controls | Examples |
|---|---|---|
| P0 critical (20) | secrets, SIP trunk auth + TLS/SRTP, Tool Router per-call token, caller step-up verification, prompt/data separation, tool gating, log redaction, Redis minimization, PCI containment, mandatory call-opening disclosure + consent log, admin MFA, DB least privilege, `/drain` lockdown | `PV-CALLER-01`, `PV-AUTH-04`, `PV-DISC-01` |
| P1 high (28) | output guardrail, grounding, Fair Housing enforcement, fallback parity, guaranteed human escalation, kill switch, call cost limits, toll-fraud destination rules, TLS in VPC, CMEK, retention + DSAR, SMS consent/STOP/quiet hours, audit log, alerting, container + IAM hardening, security headers | `PV-COST-01`, `PV-DISC-04`, `PV-CONS-01` |
| P2 governance (13) | CI security gates + SBOM, model artifact integrity, LLM red-team suite, governance docs, IR plan, vendor register, oversight, change management, `SECURITY.md` | `PV-SC-01`, `PV-AI-09` |

**Proposed risk acceptances** (need an owner's sign-off):
- The speech-to-speech provider necessarily receives raw caller audio. Mitigation: paid tier/Vertex, DPA, no training.
- A card number spoken aloud reaches Gemini before any filter can act. There is no card use case; containment for downstream copies.
- Inaudible/adversarial audio resistance depends on the model; the PSTN codec limits the attack.

## 8. Behavior changes Phase 3 introduced (Rule 4)

| Control | What callers or users will notice |
|---|---|
| Call-opening disclosure | ~14 s fixed notice (interim macOS-voice render) before the agent speaks; the model doesn't hear the caller during it. Live scripts pass `opening_disclosure=False` |
| Caller step-up + confirmation | Cancel/reschedule needs a texted code **and** `confirmed=true` after a spoken read-back |
| Tool gating | Unknown/out-of-range tool args → 422 (were ignored / 500); per-call budgets return `tool_budget_exceeded`; `search_knowledge_base` result is now an object, not a bare list |
| Call limits | Hard stop at 20 min (warning ~60 s before) → transfer or goodbye; ~80 s mutual silence ends the call |
| Fair Housing enforcement | `FAIR_HOUSING_ENFORCE` defaults to true; false positives replace an answer with the redirect clip |
| Deterministic escalation | Saying "agent/human/representative…" or pressing 0 transfers immediately when a broker number exists |
| Kill switch | Calls get a notice then transfer/goodbye while it is on |
| Output guardrail | Denial of AI status gets a spoken correction; other findings are logged + alerted |
| Broker SMS | No transcript excerpt any more; number + reason + lead fields |
| SMS consent gate | **Nurture SMS goes to nobody** until marketing consent is captured; transactional SMS stops after STOP; follow-ups only 08:00–21:00 tenant time |
| Admin accounts | 30-min idle sessions; lockout after 10 failures; common passwords rejected; re-auth for privacy/webhook/MFA/kill-switch actions; MFA optional (`MFA_REQUIRED_FOR_OWNERS` off) until the dashboard supports it |
| Admin API | Operator endpoints need `PLATFORM_DATABASE_URL` (503 without); duplicate signup slug returns 200 + email; 1 MiB body limit; 422s no longer echo input; instruction-like agency name/greeting and premium/international broker numbers rejected |
| Data | Audit log survives tenant deletion; lead notes and transcript uploads masked (503 if Presidio missing) |
| Ops | Worker metrics on 127.0.0.1 (compose sets `METRICS_BIND_HOST=0.0.0.0`); `/drain` loopback/token only; SSH via OS Login; containers non-root; services refuse dev secrets / non-TLS DSNs when `ENVIRONMENT=production`; Redis instance replaced on apply; new required tfvar `telephony_media_cidrs` |
| Per-call tool token | Orchestrator and Tool Router must deploy together |

## 9. Legal review queue (summary)

All flagged **NEEDS LEGAL REVIEW**: TCPA/DNC for SMS (state mini-TCPAs: verify current status);
all-party call-recording/interception consent for live AI transcription (CIPA); AI disclosure
(CA BOT Act, Utah AI Policy Act, FTC s.5; verify current status); CCPA/CPRA and other state privacy
laws (service-provider role); Colorado AI Act applicability to lead scoring (verify current status
and effective date); Fair Housing Act; human-escalation duty; state breach notification; PCI DSS
out-of-scope statement; confirmation that BIPA/CUBI, HIPAA, GLBA, COPPA, and the TCPA AI-voice
outbound ruling do not apply today. The full grouped checklist is
[`docs/governance/compliance-checklist.md`](../governance/compliance-checklist.md).

## 10. Artifact index

| File | Contents |
|---|---|
| `docs/security/CYBERSECURITY.md` | This file: program record |
| `docs/security/00-architecture.md` | Phase 1: architecture, data flow, data inventory, AI-BOM, gaps |
| `docs/security/01-threat-model.md` | Phase 2: STRIDE/ATLAS, voice threats, risk register, matrix summary |
| `docs/security/02-control-matrix.csv` | Phase 2: control matrix (13 columns, 234 rows). **Generated; don't hand-edit** |
| `docs/security/tools/gen_control_matrix.py` | Single source for the matrix: control catalog + framework mappings. Run `python3 docs/security/tools/gen_control_matrix.py docs/security/02-control-matrix.csv` |
| `docs/security/03-residual-risk.md` | Phase 5: test evidence, scanner status, 12-step deployment checklist, launch blockers, risk acceptances, open work |
| `docs/security/04-executive-summary.md` | Phase 5: leadership summary |
| `docs/governance/*` | Phase 4: 13 governance documents (index in its README) |
| `SECURITY.md` | Phase 4: vulnerability disclosure policy (placeholder contact) |
| `tests/redteam/`, `tests/security/`, `infra/livekit/tests/` | Phase 3: red-team, secret/supply-chain and SIP config tests |
| Pre-existing, related | `infra/observability/SECURITY_AUDIT.md` (2026-09, partly stale), `services/compliance/COMPLIANCE_AND_ESCALATION.md`, `docs/legal/*_DRAFT.md` |

---

## 11. Phase 3 change log

Each change set is PR-sized, has positive and negative tests, and updates the matrix through the
generator. Nothing is committed until you ask. Changes sit in the working tree on `test/dev`.

### 11.1 PV-AUTH-04: Tool Router per-call signed context token (P0) ✅ 2026-12-10

**Risk closed:** R5 (top-15 #13). Before this, `/tools/call` trusted `tenant_id`,
`caller_phone_number` and `lead_id` from the JSON body behind one shared bearer token, with
`tenant_id` defaulting to `"default"`. Anyone with that token, or any bug that let
model-influenced data reach the body, could act as any tenant and any caller.

**What changed**
- The orchestrator signs a 60-second **Ed25519 JWT** per tool request (PyJWT `EdDSA`, already
  hash-pinned in both lockfiles, so no new dependency). It binds `tenant_id`, `call_id` (LiveKit
  room), `caller_phone_number` and `lead_id`, and travels in `X-Propview-Call-Token`.
- The Tool Router verifies it with the algorithm pinned, issuer/audience checked, required claims,
  and 5s leeway, and takes those four values **only** from the token.
- The request body is `{name, args}` with `extra="forbid"`, so old-style clients fail loudly (422).
- The `"default"` tenant fallback is removed from the router, the client, and all 8 tool handlers
  (`tenant_id` is now a required keyword argument).
- **Asymmetric keys on purpose:** the router holds only the public key, so leaking its environment
  can't mint tokens. The shared `INTERNAL_SERVICE_TOKEN` stays as a second layer.
- **Fails closed:** an unset or malformed key gives 500 at the router. The orchestrator raises
  before sending anything unsigned.

**Files:** `services/tool-router/{call_token.py, main.py, tools/*.py, README.md, .env.example}`,
`services/orchestrator/{call_token.py, tool_client.py, call_session.py, .env.example}`,
`scripts/generate_call_token_keypair.py`, `scripts/setup_dev_env.sh`, `infra/gcp/variables.tf`
(private key → worker secret map only; public key → Tool Router map only), `docker-compose.yml`,
callers in `tests/e2e-voice/harness.py`, `tests/integration/latency_benchmark.py`,
`services/orchestrator/tests/test_lead_qualification_live.py`; docs in root `README.md` and `CLAUDE.md` §3.

**Evidence**
- `services/tool-router/tests/test_call_token_binding.py`: 25 cases. Valid token; clock skew;
  missing, garbage, wrong-key, and expired tokens; wrong aud/iss; missing/empty/non-string tenant;
  boolean lead_id; `alg=none`; HS256 alg-confusion with the public key; each context field in the
  body → 422; internal token still required; unset/malformed key → 500.
- `services/orchestrator/tests/test_call_token.py`: 7 cases, including a round trip against the
  router's *real* verifier (catches claim-name drift between services) and "nothing unsigned leaves
  the process" when the key is missing.
- Full suites: Tool Router **75/75**; orchestrator **140/140** (non-live; run twice).
  `ruff@0.17.6` clean.
- Live: a real `uvicorn` Tool Router plus the real `ToolRouterClient`. Schema fetch OK, signed call
  OK, old-style body → 401, forged `alg=none` token → 401.

**Operational notes / behavior change**
- **Deploy orchestrator and Tool Router together.** An old orchestrator against a new router (or
  the reverse) fails every tool call.
- **New secrets to provision before deploying:** Secret Manager `call-token-private-key` and
  `call-token-public-key`. Generate with `scripts/generate_call_token_keypair.py`. Your local
  `services/orchestrator/.env` and `services/tool-router/.env` were given a fresh pair (gitignored).
- **Known local-test quirk (pre-existing, not caused by this change):** sourcing
  `services/tool-router/.env` before pytest exports an empty `TWILIO_ACCOUNT_SID=`, which overrides
  the tests' own defaults and fails 2 `test_booking.py` SMS tests. Run tests with a clean env plus
  `DATABASE_URL`/`REDIS_URL` only. `test_session_store.py::test_touch_refreshes_ttl` failed once
  and passed on re-run, so it is timing-flaky.

**Residual (tracked, not hidden)**
- The Cloud Run invoker for the Tool Router is still `allUsers` (internal ingress only). Restricting
  it to the worker service account needs Google ID tokens in `tool_client.py` → **PV-INFRA-02**.
- A key-rotation runbook for the call-token pair → Phase 4 change-management doc.
- A compromised orchestrator/worker can still sign for any tenant. That is inherent: it is the
  component that resolves the tenant. The worker hardening controls (PV-INFRA-01/02, PV-AUTH-07)
  address it.

### 11.2 PV-CALLER-01: caller step-up verification (P0) ✅ 2026-12-10

**Risk closed:** R1 (top-15 #2). Someone spoofing a caller's number could cancel or move their
viewing and hear its time and property read back. Caller ID was the only identity signal.

**What changed**
- `cancel_appointment` and `reschedule_appointment` return `verification_required` until the
  caller is verified **on this call** (call_id from the signed token, change set 1) **for this
  number**. The check runs before any lookup, and the response is identical whether or not a booking
  exists, so it is not an existence oracle.
- **New tool `send_verification_code`** takes no arguments. It texts a 6-digit code to the number
  in the signed token, never to a number the caller or model names. A spoofer never receives it.
- **New tool `confirm_verification_code`** takes `code` (pattern `^[0-9]{6}$`).
- **Code handling:** codes come from `secrets`, are stored as a salted SHA-256 in Redis, expire in
  10 min, are single use, and are burned after 5 wrong attempts. The code is never returned to the model.
- **Limits:** 3 sends per call, 5 per number per hour (anti SMS-bombing). Withheld numbers can't verify.
- **System prompt:** a new "Verify first" rule covers how to explain the check, never confirming a
  booking exists beforehand, and offering a human when verification isn't possible.

**Files:** `services/tool-router/tools/{_caller_verification.py, verify_caller.py,
cancel_appointment.py, reschedule_appointment.py}`, `services/tool-router/main.py`,
`services/prompts/system_prompt.py`, `services/tool-router/README.md`; tests below.

**Evidence**
- `services/tool-router/tests/test_caller_verification.py`: 25 cases. Spoofed caller ID can't cancel
  or reschedule; identical response with or without a booking; the code goes to the claimed number
  and the spoofer's guesses fail; a verified caller gets through; scoped to the call; bound to the
  number; code never in the response; 5-attempt burn-down; single use; a new code replaces the old;
  confirm without a send; malformed codes → 422; SMS redirect attempt → 422; per-call and per-number
  limits; withheld/invalid numbers; SMS provider down reported honestly.
- `test_appointment_changes.py`: every test now verifies through the real send/confirm flow before
  exercising cancel/reschedule logic.
- `services/prompts/tests/test_system_prompt.py::test_prompt_requires_caller_verification_before_booking_changes`.
- Tool Router **100/100**, stable across repeated runs. Orchestrator **140/140**, prompts **27/27**,
  `ruff@0.17.6` clean.
- Found while testing: the first version of one test reused a fixed call ID, and after 3 runs the
  real per-call send cap refused it. That was the control working; the test was fixed. Running the
  file many times inside 10 seconds also trips the existing per-tenant limit (120/10s), so the
  verification tests now use a fresh tenant per run.

**Behavior change (flagged per Rule 4)**
- Cancelling or rescheduling now adds a step: the caller hears that a code is being texted, reads
  it back, and then the change goes through. Callers on another phone, on a landline, or with a
  withheld number are offered a person.
- **Without working Twilio SMS, cancel/reschedule can't complete.** This applies to local dev and to
  the current Twilio account, which per `infra/telephony/provisioning/README.md` is unfunded. The
  agent offers a transfer instead.
- Each verification SMS is metered to the tenant (`usage_events`, purpose `caller_verification`).

**Residual (tracked)**
- SMS OTP is NIST 800-63B RESTRICTED (SIM swap/porting). Accepted for low-value booking changes;
  recorded under VOICE-02.
- `book_site_visit` and `update_lead_qualification` still key on caller ID. They disclose no
  existing data, but a spoofer could book a visit under someone's number (they'd get a confirmation
  text) or overwrite the stored name. Low impact; candidate for PV-AI-05 per-call limits.
- **Not yet live-verified against a real Gemini call.** Whether the model follows the verify flow
  naturally needs a real-key run (Tier 5); added to the Phase 5 red-team list.

### 11.3 Call path: orchestrator, compliance, fallback ✅ 2026-12-11

Controls: PV-DISC-01, PV-PRIV-01, PV-PRIV-03, PV-PRIV-05, PV-AI-03, PV-AI-07 (enforce default),
PV-AUTH-07, PV-DISC-04 (call side), PV-COST-01, PV-PRIV-09, PV-DISC-03, PV-AI-10, PV-AI-04.

- **Opening + consent:**
  - Twelve fixed announcement clips (`system_clips.py`, `system_audio/`, `OPENING_SCRIPT_VERSION`).
  - The opening plays before any model audio on both paths. It says "transcribed", not "recorded",
    because no audio egress exists. Two `consent_records` rows are written per call.
  - The clips are interim macOS `say` renders. Gemini returned 404 for the configured Live models
    with the dev key, so the production-voice render is pending.
- **New modules:**
  - `services/compliance/guardrails.py`: Luhn PAN detection, including spoken digits; injection
    patterns; escalation and objection phrases; agent-output checks; verbatim prompt-leak detection.
  - `log_redaction.py`: a logging filter that hashes phone numbers with `LOG_HASH_KEY`.
  - `kill_switch.py`.
- **Redis:** lines are masked before every write, and the call key is deleted at call end.
- **Calls:** `/drain` is loopback- or token-only. Call limits, deterministic escalation (including
  DTMF 0) and a minimal broker SMS are in place.
- **Bug found and fixed:** infinite recursion when a correction clip cut a model turn.
- **Tests:** orchestrator 140 → 228, compliance 69 → 161, fallback 19 unchanged.

### 11.4 Admin API, database, data retention ✅ 2026-12-11

Controls: PV-AUTH-06, PV-AUTH-01, PV-AUTH-02, PV-TEL-03, PV-CONS-01 (inbound side), PV-AI-01
(write-time validation), PV-TEL-04, PV-DISC-04 (operator/owner API), PV-APPSEC-01/02/03,
PV-PRIV-07, PV-PRIV-06, PV-PRIV-02 (admin side), PV-AUTH-05 (PKCE), PV-LOG-01 (append-only).

- **Migrations:**
  - `021_db_least_privilege.sql`: platform roles and an append-only audit log.
  - `022_account_mfa_and_sessions.sql`.
  - Both applied locally.
- **New modules:** `mfa.py`, `password_policy.py`, `twilio_webhooks.py`, `prompt_inputs.py`,
  `transfer_destination.py`, `kill_switch.py`, `http_hardening.py`, `dsar.py`, `pii.py`.
- **Dependencies:** admin-api gained twilio and presidio; the lock was regenerated with hashes.
- **Bugs found and fixed:**
  - The retention scan raised `TypeError` on every run.
  - The admin `db.py` never registered the pgvector codec, so knowledge uploads failed at insert.
- **Dashboard changes needed** (the user's frontend; not edited):
  - MFA, re-auth and enrollment screens;
  - reading the `#token=` fragment;
  - `credentials:'include'` for the OAuth browser binding.
- **Tests:** admin API 71 → 165, migrations 4 → 16, data retention 0 → 5.

### 11.5 Infrastructure and supply chain ✅ 2026-12-11 (pending deploy)

Controls: PV-TEL-01, PV-TEL-02, PV-AUTH-07 (firewall), PV-SEC-01, PV-INFRA-01, PV-INFRA-02,
PV-CRYPTO-01, PV-APPSEC-01 (nginx), PV-LOG-02, PV-PRIV-06 (scheduler/backups), PV-SC-01, PV-SC-02,
PV-GOV-07.

- **SIP:**
  - Twilio signaling /30s allowlist (verify current list) and TLS-only origination.
  - Secure media required, and TLS listener on 5061.
  - Legacy `provision_vm.sh` now fails closed.
  - Twilio origination can't do digest auth (vendor limit), so the IP allowlist + TLS is the control.
  - LiveKit Cloud must enable allowlist enforcement on its side.
- **Terraform:**
  - New secrets; secret files on tmpfs instead of `docker --env`.
  - 9090 deny rule; Cloud SQL `ENCRYPTED_ONLY`; Memorystore TLS + AUTH.
  - Shielded VM and OS Login.
  - Optional IAM-only Tool Router invoker.
  - Bounded backups; daily retention and follow-up Cloud Scheduler jobs.
- **Images:** all 7 digest-pinned and non-root, with HEALTHCHECKs (not built here). spaCy model
  pinned by hash.
- **Dashboard nginx:** CSP, HSTS and the other headers.
- **Alerts:** a `propview-security` alert group.
- **CI:** SHA-pinned actions plus a `security.yml` (gitleaks, Semgrep, Trivy, Checkov report-only,
  Syft SBOM) and Dependabot. Previously skipped suites now run.
- **Tests:** `infra/livekit/tests` + `tests/security`: 88 (now 106 with §11.7).

### 11.6 Tool Router, prompts, SMS sending, red team ✅ 2026-12-11

Controls: PV-AI-01 (prompt side), PV-AI-06, PV-DISC-02, PV-PRIV-05 (prompt side), PV-AI-02,
PV-AI-05, PV-PRIV-02 (tool side), PV-CONS-01 (sending side), PV-AI-09, PV-BIAS-01.

- **Prompt:**
  - A delimited `<tenant_profile>` data block; no `str.format` of tenant text.
  - Rules: no school ratings, never deny being an AI, refuse card numbers, prices only from tools.
- **Tools:**
  - Untrusted-content envelope plus injection screening at retrieval.
  - `extra=forbid` and bounds on every argument; per-call budgets.
  - `confirmed=true` for cancel/reschedule.
  - Gemini declarations are built from `/tools/schema`, so the orchestrator needed no change.
- **SMS:**
  - Consent gate: nurture SMS only with a granted marketing consent, so **currently none are sent**.
  - Transactional SMS is blocked only after STOP.
  - Quiet hours 08:00–21:00, in the tenant's time zone.
- **Red team:** `tests/redteam/` (81 deterministic tests plus a 19-scenario voice catalog);
  e2e-voice scenarios 16–21. These need a key; not run live.
- **Bug found and fixed (red team):** `update_lead_qualification` and `book_site_visit` accepted
  another tenant's `property_id`, because the FK check bypasses RLS. That cross-tenant link is now
  rejected with 422.
- **Tests:** Tool Router 100 → 163, prompts 27 → 74, follow-up 11 → 28, scheduling 62, e2e checker
  3 → 12.

### 11.7 Integration follow-ups (lead) ✅ 2026-12-11

- **Guardrail metric (PV-LOG-02):** `propview_guardrail_events_total{tenant_id,event_type,enforced}`,
  counted before the DB write. New alerts `PropviewGuardrailEventSpike` and
  `PropviewAgentOutputViolation`. Test:
  `test_caller_guardrails.py::test_guardrail_event_increments_prometheus_counter`.
- **Tool Router IAM invoker (PV-INFRA-02):**
  - `tool_client.py` sends a Google ID token in `X-Serverless-Authorization`, using google-auth
    `fetch_id_token_credentials`, cached, refreshed 5 min before expiry, and fail-closed.
  - It does this when `TOOL_ROUTER_ID_TOKEN_AUDIENCE` is set. Terraform sets that env var whenever
    `tool_router_require_iam_invoker=true`.
  - Test: `tests/test_tool_client_iam.py`, 5 cases.
- **Startup guard (PV-SEC-01, PV-CRYPTO-01):**
  - What it is: `startup_guard.py`, byte-identical in tool-router, admin-api and orchestrator; a
    test enforces that the copies stay identical.
  - Where it runs: at startup in tool-router and admin-api, and in `worker.py __main__`.
  - When it applies: only if `ENVIRONMENT=production`.
  - What it refuses (error messages name variables, never values):
    - known dev/CI secrets and tokens shorter than 32 characters;
    - superuser or dev-password DSNs;
    - DSNs without `sslmode=require` or `verify-*`;
    - non-`rediss://` Redis URLs.
  - Terraform now sets `ENVIRONMENT=production` on the admin API, Tool Router and workers.
  - Test: `tests/security/test_startup_guard.py`, 18 cases.
- **No code change needed for TLS:** every Redis client uses `from_url`, so `rediss://` with
  `ssl_ca_certs` and `ssl_cert_reqs` switches to TLS. asyncpg reads `sslmode`/`sslrootcert` from the
  DSN.
- **Verification:**
  - `terraform fmt -check` + `validate` pass (1.9.8, on a scratch copy).
  - Ruff clean.
  - Secret scan clean.
