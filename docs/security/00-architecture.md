# 00 — Architecture, data inventory, and gap scan (Phase 1: Discovery)

**Status:** Phase 1 output. No code changed in this phase.
**Code baseline:** `test/dev` @ `0570462` (2026-12-08). Discovery run 2026-12-10.
**Method:** read-only code inspection across four parallel passes (voice path; APIs/auth;
data at rest; deploy/supply chain). The highest-impact findings were then re-checked by hand
against the source and are marked **[verified]**. Every claim cites `path:line` at the baseline
commit. Where a README claims more than the code does, the code is what's recorded here.

---

## 0. Engagement CONTEXT, filled in from the code

| CONTEXT field | Answer (from code) | Evidence |
|---|---|---|
| Call direction | **Inbound only.** No outbound call code (no `CreateSIPParticipant`, no Twilio `calls.create`). The only outbound telephony action is a blind SIP *transfer* to the agency's broker. Outbound **messaging** exists: booking-confirmation SMS to the caller, pre-transfer SMS to the broker, and follow-up/nurture SMS (no-show re-contact, didn't-book nurture). | `services/orchestrator/human_transfer.py:29-35`, `services/tool-router/tools/book_site_visit.py:123`, `services/follow-up-manager/followup_scan.py:114,166`, `services/scheduling/sms_dispatch.py:37` |
| Telephony stack | **Twilio Elastic SIP Trunk → LiveKit SIP → LiveKit room (WebRTC)**. LiveKit Cloud on the current test deployment; self-host config also present. One Twilio DID provisioned. | `infra/telephony/provisioning/provision_sip_trunk.py:53-75`, `infra/livekit/inbound-trunk.json`, `infra/livekit/docker-compose.yml` |
| STT / LLM / TTS | **Primary:** Google **Gemini Live** speech-to-speech (`gemini-3.8-live` default, `GEMINI_LIVE_MODEL` overrides). No separate STT/TTS; Gemini does input/output transcription. **Fallback (cascaded, only if all keys set):** Deepgram `nova-2` STT → OpenAI `gpt-4o-mini` → Cartesia `sonic-2` TTS. **Embeddings:** `gemini-embedding-001` (768-d). **Local:** Silero VAD (ONNX), spaCy `en_core_web_sm` + Presidio for PII masking. | `services/gemini-client/gemini_live_client.py:30,153`, `services/orchestrator/call_session.py:82-85,100`, `services/fallback-pipeline/llm_fallback.py:26-27`, `db/ingestion/ingest_listings.py:30` |
| Industry / data handled | **General consumer real-estate (US).** Lead PII (name, phone, email), BANT qualification incl. **budget range** (financial-adjacent, not GLBA account data), appointment times, call transcripts. **No PHI, no card data collected by design, no children's data.** Billing is Razorpay (agency subscriptions; no card data touches this system). | `db/migrations/003_crm_schema.sql`, `services/prompts/bant_conversation_design.md:17`, `db/migrations/014_billing.sql` |
| Agent tool actions | `search_properties`, `get_property_details`, `search_knowledge_base`, `update_lead_qualification` (CRM write), `check_calendar_slots`, `book_site_visit` (DB + Google Calendar write + **SMS to caller**), `reschedule_appointment`, `cancel_appointment`, `transfer_to_human_agent` (SIP transfer + SMS to broker). **No payments.** | `services/tool-router/main.py:44-53`, `services/orchestrator/orchestrator.py:79-91` |
| Recording / transcripts | **No audio recording or LiveKit egress anywhere.** Transcripts are stored in four places: (1) Redis `call_context:{call}`, raw, 4h TTL; (2) Postgres `interactions.transcript`; (3) `conversation_turns`; (4) `tool_invocations`/`compliance_events`. Postgres copies are Presidio-masked. Retention is per tenant (`tenant_data_retention.retention_days`), but **the purge job is not scheduled anywhere**. | `services/orchestrator/conversation_context.py:32-76`, `services/orchestrator/transcript_store.py:31`, `services/data-retention/retention_scan.py:27-68` |
| Deployment | **GCP via Terraform** (`infra/gcp/*.tf`). Cloud Run (admin-api, dashboard, tool-router), a GCE managed instance group running the call worker container, Cloud SQL Postgres 16 (private IP, PITR), Memorystore Redis (BASIC), Secret Manager. **No Kubernetes/Helm.** Local dev uses `docker-compose.yml`. A legacy single-VM script (`infra/gcp/provision_vm.sh`) is also present. | `infra/gcp/main.tf`, `infra/gcp/versions.tf:7` |
| Voice biometrics | **None.** No voiceprint, speaker ID, or diarization. Silero VAD only detects speech activity. BIPA/CUBI therefore don't apply today. | `services/vap-sidecar/vap_processor.py:28,78` |

### Where the engagement prompt conflicts with the code (Rule 2)

1. **"It currently has no security controls and no governance rules" is not accurate.** The
   code already has: Postgres **FORCE RLS** tenant isolation as a non-superuser `NOBYPASSRLS`
   role, fail-closed; constant-time shared-secret auth on Tool Router; per-tenant API keys
   (SHA-256) plus argon2id user accounts with owner/agent roles; Presidio PII masking on
   Postgres writes; MultiFernet encryption + a rotation script for calendar credentials and
   webhook secrets; HMAC-verified Razorpay webhooks; SSRF-checked outbound webhooks; a
   Fair Housing filter; GCP Secret Manager in Terraform; hash-pinned Python lockfiles;
   `pip-audit` in CI; draft legal docs. Phase 2 will score these as *partial/existing*
   rather than rebuild them. The real gaps are listed in §6.
2. **Kubernetes/Helm hardening (Phase 3 P1) has no target.** Deployment is Cloud Run + GCE
   containers. The equivalent controls (non-root, read-only FS, least-privilege service
   accounts, network restriction) will be mapped onto Cloud Run/GCE/Dockerfiles instead.
3. **"Telephony webhook signature verification" has nothing to verify today.** There are no
   Twilio or LiveKit webhook receivers at all; Twilio TwiML for the test SIP domain is served by
   twimlets.com. The control becomes "*if* a webhook receiver is added (e.g. SMS STOP handling),
   it must validate `X-Twilio-Signature`", plus trunk-level authentication, which *is* missing.
4. **Outbound-only items (TCPA consent ledger, DNC, calling hours, STIR/SHAKEN for outbound)
   apply to the outbound SMS/WhatsApp follow-ups**, not to calls. TCPA covers SMS. Follow-up
   SMS to a caller who never gave written consent is the live TCPA exposure; outbound AI
   *calling* does not exist.
5. **DTMF/PCI:** there is no DTMF handling and no card capture. PCI scope reduction becomes
   "prevent card data from being solicited, and contain it if a caller volunteers it".

---

## 1. Component map

| # | Component | Code | Runs as | Talks to |
|---|---|---|---|---|
| C1 | **PSTN / Twilio Elastic SIP Trunk** | `infra/telephony/provisioning/` | Twilio (3rd party) | C2 via SIP over **TCP (not TLS)**, RTP (not SRTP) |
| C2 | **LiveKit SIP gateway + LiveKit server** | `infra/livekit/` | LiveKit Cloud (test) / self-host GCE with Caddy TLS | C3 via WebRTC (DTLS-SRTP) |
| C3 | **Call worker / orchestrator** (`worker.py` → `call_session.py` → `orchestrator.py`) | `services/orchestrator/` | GCE MIG container, `--network=host`, root | C4, C5, C6, C9, C10, Twilio SMS, LiveKit API (transfer) |
| C4 | **Gemini Live session** (primary voice AI) | `services/gemini-client/` | in C3 process → Google | Google Gemini API (raw caller audio) |
| C5 | **Fallback cascade** (Deepgram → OpenAI → Cartesia) | `services/fallback-pipeline/` | in C3 process | Deepgram (raw audio), OpenAI (text), Cartesia (text) |
| C6 | **VAD / barge-in sidecar** (Silero) | `services/vap-sidecar/` | in C3 process | local only |
| C7 | **System prompt builder** | `services/prompts/system_prompt.py` | in C3 process | tenant settings (C10) |
| C8 | **Compliance**: Fair Housing filter, PII masking | `services/compliance/` | in C3 / admin-api | local only (Presidio/spaCy) |
| C9 | **Tool Router** (FastAPI) | `services/tool-router/`, `services/scheduling/` | Cloud Run, internal ingress | C10 Postgres, C11 Redis, Google Calendar, Gemini embeddings, Twilio SMS |
| C10 | **Postgres 16 + pgvector** (RLS) | `db/migrations/000-020` | Cloud SQL, private IP, no TLS enforced | — |
| C11 | **Redis** (call context, rate limits, slot locks) | various `redis_client.py` | Memorystore BASIC, no AUTH/TLS | — |
| C12 | **Admin API** (FastAPI; accounts, product, billing, OAuth, webhooks, privacy) | `services/admin-api/` | Cloud Run, public ingress, `allUsers` invoker | C10, C11, Razorpay, Google OAuth, SMTP, tenant webhook URLs |
| C13 | **Dashboard + landing site** (React/Vite, nginx) | `dashboard/` | Cloud Run, public | C12 (bearer token in sessionStorage); Google Fonts |
| C14 | **Follow-up manager** (one-shot job) | `services/follow-up-manager/` | container, no scheduler deployed | C10, Twilio SMS |
| C15 | **Data-retention job** (one-shot) | `services/data-retention/` | container, **no scheduler deployed** | C10 |
| C16 | **KB ingestion** | `db/ingestion/`, `services/admin-api/knowledge_upload.py` | admin-api process / script | Gemini embeddings, C10 |
| C17 | **Observability** (Prometheus, Grafana, OTel, Cloud Monitoring) | `infra/observability/`, `services/orchestrator/metrics.py`, `telemetry.py` | compose / GCE | worker `:9090` metrics, **unauthenticated `POST /drain`** |
| C18 | **CI** (GitHub Actions) | `.github/workflows/ci.yml` | GitHub | lint, tests, docker build, pip-audit, terraform validate |
| — | `services/audio-pipeline` | present but **not wired in** (`orchestrator.py:11-17`) | — | — |

## 2. Data flow and trust boundaries

```mermaid
flowchart LR
  subgraph TB0["TB0 · Untrusted public"]
    Caller(["Caller (PSTN)<br/>voice + spoofable caller ID"])
    Browser(["Agency user browser"])
    Attacker(["Internet"])
  end

  subgraph TB1["TB1 · Telephony providers (3rd party)"]
    Twilio["Twilio SIP trunk + SMS/WhatsApp"]
    LKSIP["LiveKit SIP + server"]
  end

  subgraph TB2["TB2 · Propview call plane (GCE worker, host network)"]
    Orch["Orchestrator / call_session<br/>prompt builder · FH filter · VAD"]
    Metrics[":9090 metrics/healthz<br/>POST /drain (no auth)"]
  end

  subgraph TB3["TB3 · AI model providers (3rd party)"]
    Gemini["Gemini Live<br/>gemini-3.8-live"]
    Emb["gemini-embedding-001"]
    FB["Deepgram · OpenAI · Cartesia<br/>(fallback)"]
  end

  subgraph TB4["TB4 · Propview service plane (Cloud Run)"]
    TR["Tool Router<br/>internal ingress · shared token"]
    Admin["Admin API<br/>public · API key / session"]
    Dash["Dashboard (nginx)"]
  end

  subgraph TB5["TB5 · Data plane (private VPC)"]
    PG[("Cloud SQL Postgres<br/>RLS · no TLS enforced")]
    RD[("Memorystore Redis<br/>no AUTH/TLS")]
  end

  subgraph TB6["TB6 · Business 3rd parties"]
    GCal["Google Calendar"]
    Razor["Razorpay"]
    SMTP["SMTP"]
    Hooks["Tenant webhook URLs"]
  end

  Caller -- "SIP/TCP + RTP (unencrypted)<br/>no trunk auth / IP allowlist" --> Twilio
  Twilio -- "SIP/TCP + RTP" --> LKSIP
  LKSIP -- "WebRTC DTLS-SRTP<br/>sip.phoneNumber attr" --> Orch
  Orch -- "raw caller PCM audio<br/>+ system prompt w/ tenant text" --> Gemini
  Gemini -- "audio, transcripts, tool calls" --> Orch
  Orch -. "fallback: raw audio / text" .-> FB
  Orch -- "Bearer INTERNAL_SERVICE_TOKEN<br/>body: tenant_id, caller_phone, args" --> TR
  Orch -- "raw transcript (4h TTL)" --> RD
  Orch -- "masked turns / tool I/O" --> PG
  Orch -- "transfer + broker SMS (unmasked)" --> LKSIP
  TR --> PG
  TR --> RD
  TR --> GCal
  TR -- "booking SMS to caller ID" --> Twilio
  TR --> Emb
  Browser -- "HTTPS (Cloud Run TLS)<br/>bearer in sessionStorage" --> Dash
  Browser --> Admin
  Attacker -- "public" --> Admin
  Admin --> PG
  Admin --> RD
  Admin --> Razor
  Razor -- "HMAC webhook" --> Admin
  Admin --> SMTP
  Admin -- "signed POST (SSRF-checked)" --> Hooks
  Admin -- "OAuth (state, no PKCE)" --> GCal
  Admin -- "KB docs" --> Emb
```

**Trust boundaries that matter most**

| Boundary | What crosses it | Current control | Weakness |
|---|---|---|---|
| TB0→TB1 (caller → Twilio) | voice, caller ID | none of ours | **Caller ID is spoofable; it is the only identity signal used.** |
| TB1→TB1 (Twilio → LiveKit SIP) | SIP signaling + RTP media | DID number match only | **No SIP TLS, no SRTP, no trunk credentials, `allowed_addresses: []`** [verified] |
| TB2→TB3 (worker → Gemini/Deepgram) | raw caller audio, system prompt, tool results | TLS to provider APIs | All caller PII reaches the LLM provider unredacted (inherent to speech-to-speech). Tenant-controlled text sits in system instructions. |
| TB2→TB4 (worker → Tool Router) | tool calls | shared bearer token, `hmac.compare_digest`, fail-closed | **`tenant_id` and `caller_phone_number` are trusted from the request body; `tenant_id` defaults to `"default"`** [verified `services/tool-router/main.py:80-86`] |
| TB0→TB4 (internet → Admin API) | auth, tenant data | per-IP rate limit, argon2id, sessions, RBAC, RLS | No MFA; per-IP limiter likely collapses behind the Cloud Run proxy (no `--proxy-headers`) [verified Dockerfile:12]; no security headers. |
| TB4/TB2→TB5 (services → data) | all data | RLS as `propview_app`; private IP | No Postgres TLS, no Redis AUTH/TLS. App role can call SECURITY DEFINER registry functions that reassign any number to any tenant [verified `011:83-102`]. |

## 3. Data inventory and classification

Classes: **PII**, **Sensitive PII** (combinations that enable fraud/impersonation, or free text
that may hold anything), **Financial-adj.** (budget ranges; not GLBA account data),
**Credentials**, **Voice audio**, **Voiceprint**, **PHI**, **PCI**.

| Data element | Where it lives | Class | Current protection |
|---|---|---|---|
| Caller voice audio | streamed to Gemini (and Deepgram on fallback); **never stored** | Voice audio (PII) | TLS in transit to provider; **unencrypted on the SIP/RTP leg** |
| Caller phone number (caller ID) | `contacts.phone_number`; Redis `call_session`; logs (SIP identity, attribute dump `worker.py:115-119`); SMS to broker | PII | RLS; plaintext; Redis unauthenticated |
| Caller name, email | `contacts`; tool args in **stdout logs** (`orchestrator.py:1107,1166-1168`) [verified] | PII | RLS in DB; **raw in logs** |
| Budget min/max, timeline, intent, decision-maker | `leads` | Financial-adj. PII | RLS; plaintext |
| Agency free-text notes | `leads.notes` | Sensitive PII (unbounded) | RLS; not masked |
| Live transcript | Redis `call_context:{call}` (≤200 lines, 4h TTL, never cleared at call end) | PII / possibly PCI if spoken | **raw; no Redis AUTH/TLS** |
| Stored transcript / turns / tool I/O | `interactions`, `conversation_turns`, `tool_invocations` | PII | RLS; Presidio-masked (PERSON, PHONE, EMAIL, CREDIT_CARD, US_SSN, US_BANK_NUMBER; **not addresses**) |
| Fair Housing matches | `compliance_events.matched_text`; **stdout logs** (`orchestrator.py:848-853`) [verified] | Sensitive PII (protected-class statements) | DB masked; **logs raw** |
| Pre-transfer summary | SMS to broker (caller number + last 3 caller lines) | PII | **unmasked** (`pre_transfer_summary.py:24-45`) |
| Appointment details | `appointments`, Google Calendar | PII | RLS; read back to anyone presenting the caller ID |
| Knowledge-base documents + embeddings | `knowledge_base_chunks`; sent to Gemini embeddings | Possibly PII (tenant upload, `source_type="transcript"` allowed) | RLS; not masked |
| Agency user email, display name | `account_users`, `email_outbox` | PII | RLS |
| Passwords | `account_users.password_hash` | Credentials | argon2id (library defaults) |
| Session / API-key / reset / invite tokens | `account_sessions`, `account_tokens`, `tenant_settings.admin_api_key_hash` | Credentials | SHA-256 hashes; reset/invite tokens travel in URL query strings |
| Google Calendar OAuth tokens (+ app client_secret) | `tenant_settings.encrypted_calendar_credentials` | Credentials | MultiFernet; rotation script exists |
| Webhook signing secrets | `tenant_webhooks.encrypted_signing_secret` | Credentials | MultiFernet |
| Service secrets (Gemini, Twilio, LiveKit, Razorpay, SMTP, internal tokens, ENCRYPTION_KEY) | env vars; GCP Secret Manager (partial: Twilio/Razorpay/SMTP/OAuth not in Terraform secret maps) | Credentials | Secret Manager where wired; visible via `docker inspect` on workers |
| Consent records | `consent_records` (table exists) | PII | **never written by any code** |
| Audit trail | `audit_log` | PII (actor) | RLS; **mutable by app role; wiped by tenant delete** |
| Billing identifiers | `billing_subscriptions`, `billing_webhook_events` | Financial metadata | RLS; no card data |
| Agency's own DIDs | `tenants`, `tenant_phone_numbers` | Business data | no RLS by design; SECURITY DEFINER access only |
| **PHI** | — | — | none collected |
| **PCI (card data)** | not solicited; *could* be volunteered by voice → Gemini, Redis, logs raw; Postgres masked | PCI | no DTMF; no voice-side containment |
| **Voiceprints** | — | — | none |

**Real values found in tracked files:** one real-looking DID in `infra/livekit/inbound-trunk.json:4`
(the project's own Twilio number; masked as `+1737234XXXX` in this doc, not a caller's number).
No API keys or credentials are committed. A test-only Fernet key appears literally in `ci.yml:72`.
`dump.rdb` files exist locally but are gitignored.

## 4. Initial AI-BOM

| Item | Provider | Version / ID | Use | Data sent | Config |
|---|---|---|---|---|---|
| Gemini Live | Google | `gemini-3.8-live` (default; `gemini-3.1-flash-live-preview` historical) | speech-to-speech agent + tool calling + transcription | raw caller audio, system prompt (incl. tenant text), tool results | `GEMINI_LIVE_MODEL`, `GEMINI_VOICE_NAME` (default `Kore`) |
| Gemini embeddings | Google | `gemini-embedding-001`, 768-d | listing/KB retrieval | listings, KB docs, caller queries | `GEMINI_API_KEY` |
| Deepgram | Deepgram | `nova-2` | fallback STT | raw caller audio | `DEEPGRAM_API_KEY` |
| OpenAI | OpenAI | `gpt-4o-mini`, max 150 tokens, **no tools** | fallback LLM | transcript text, system prompt | `OPENAI_API_KEY` |
| Cartesia | Cartesia | `sonic-2` | fallback TTS | agent reply text | `CARTESIA_API_KEY`, `CARTESIA_VOICE_ID` |
| Silero VAD | local (ONNX) | silero-vad 6.2.3 | barge-in / turn detection | none (local) | — |
| spaCy + Presidio | local | `en_core_web_sm` (**downloaded unpinned/unhashed** in orchestrator Dockerfile:14), presidio-analyzer 2.2.36x | PII masking | none (local) | — |
| System prompt | in-repo | `services/prompts/system_prompt.py` (agent persona "Natasha") | agent behavior | — | tenant `agency_name` (no length limit), `greeting` (≤500 chars) interpolated via `str.format` |
| Fair Housing phrase list | in-repo | `services/compliance/fair_housing_filter.py` | input filter (caller side only) | — | `FAIR_HOUSING_ENFORCE` (**default false = shadow mode**) |
| Seeded corpus | in-repo | `db/ingestion` listings + KB | grounding | — | — |

## 5. SBOM inputs

- **Python:** `requirements.txt` (`>=` floors) plus **hash-pinned `requirements.lock`** for 14
  directories: `db/ingestion`, `db/migrations`, `tests/load`, and `services/{admin-api, audio-pipeline,
  compliance, data-retention, fallback-pipeline, follow-up-manager, gemini-client, orchestrator,
  scheduling, tool-router, vap-sidecar}`. `infra/telephony/provisioning/requirements.txt` has **no lock**.
  Key pins: fastapi 0.163.1, uvicorn 0.54.0, asyncpg 0.32.0, psycopg 3.3.9, redis 8.1.0,
  cryptography 50.0.2, argon2-cffi 25.1.0, twilio 9.13.0, livekit 1.2.1/1.3.0 and livekit-api
  1.2.3/2.0.0 (**drift between services**), livekit-agents 1.8.12, google-genai 3.4.0/3.6.1,
  torch 2.15.0, onnxruntime 1.32.0, silero-vad 6.2.3, presidio 2.2.36x, spacy 3.8.18, openai 3.52.0,
  deepgram-sdk 7.19.0, cartesia 5.0.0, pypdf 7.1.0, python-multipart 0.0.34, opentelemetry-sdk 1.45.2.
- **Node:** `dashboard/package.json` (caret ranges) + `package-lock.json` (integrity hashes): react 19,
  react-router-dom 7, recharts 3, gsap 3, vite 8, vitest 5, playwright 1.52, tailwind 4. The root
  `package-lock.json` is empty.
- **Containers:** 7 Dockerfiles; bases `python:3.13.13-slim-bookworm`, `node:22.14.0-alpine3.21`,
  `nginx:1.27.4-alpine`, **tag-pinned, not digest-pinned**. Terraform *does* require digest-pinned
  deploy images.
- **IaC:** Terraform `google = 6.0.0`, no remote state backend declared.
- **CI actions:** tag-pinned (`@v4`/`@v5`), not SHA-pinned.
- **External services (non-AI):** Twilio (SIP, SMS, WhatsApp), LiveKit (Cloud/self-host), Google
  Calendar OAuth, Razorpay, SMTP (STARTTLS optional), GCP (Cloud Run, Cloud SQL, Memorystore,
  Secret Manager, Cloud Monitoring), optional OTLP endpoint, Google Fonts (dashboard).

## 6. Gaps at a glance

Ordered roughly by severity. "Exists" items are partial controls to build on, not gaps.

**Critical**
1. **Caller ID is the only authorization for appointment changes.** `cancel_appointment` and
   `reschedule_appointment` act on any upcoming appointment for the contact matched by
   `sip.phoneNumber`, and the disambiguation path reads back all of them (time, property). No
   OTP or step-up. With a spoofed caller ID, anyone can cancel or move another person's viewing
   and learn its details. [verified `services/tool-router/tools/cancel_appointment.py:40-83`,
   `_appointment_context.py:61-107`]
2. **Unauthenticated, unencrypted SIP ingress.** Trunk `allowed_addresses: []`, no SIP
   credentials, SIP over TCP, no SRTP. The README acknowledges "accepts SIP for this number from
   any source". [verified `infra/livekit/inbound-trunk.json`]
3. **Tool Router trusts `tenant_id`/`caller_phone_number` from the body** behind one shared
   token, with a `"default"` tenant fallback. A leaked token means every tenant can be read and
   written. [verified]
4. **No call-recording disclosure and no consent capture.** The AI disclosure is only a prompt
   instruction (unverified it was spoken) and is **skipped on the fallback path**.
   `consent_records` is never written.
5. **Raw PII in logs and Redis.** Tool args (name, phone, email, budget), Fair Housing
   utterances, and SIP attribute dumps go to stdout. The Redis transcript is raw, kept 4h, and
   Redis has no AUTH/TLS. [verified log lines]

**High**
6. **No prompt-injection hardening.** Tenant `agency_name` (unbounded) and `greeting` are
   `str.format`-ed into system instructions. KB chunks (tenant uploads) return verbatim as tool
   results. No untrusted-content delimiting, no output guardrail, no system-prompt-leak check.
   The prompt also contradicts itself on school ratings (`system_prompt.py:115` vs `:263-265`).
7. **No denial-of-wallet controls on calls:** no max call duration, max turns, idle timeout, or
   per-caller rate limit. Context compression + session resumption let a call run indefinitely.
   The only limit is per-tenant tool calls (120/10s).
8. **No kill switch** that routes to a human/voicemail. Reaching a human depends on the model
   choosing to call `transfer_to_human_agent`; that is impossible on the fallback path (no tools)
   and disabled when no broker number is set. There is no DTMF/keyword override.
9. **Unauthenticated `POST /drain`** on the worker's `:9090`, bound to all interfaces, on hosts
   with `--network=host`. Anyone on the VPC can take workers out of service. [verified]
10. **App DB role can call the SECURITY DEFINER registry functions** (`platform_set_tenant_phone_number`,
    `platform_upsert_tenant`, `platform_activate_tenant`) with no authorization, so a SQL injection
    or a compromised service could reroute any DID to any tenant or suspend tenants. [verified `011:83-102`]
11. **Fair Housing filter defaults to shadow mode** (`FAIR_HOUSING_ENFORCE=false`), checks caller
    input only (never agent output), and fires after the utterance ends.
12. **Follow-up SMS without a TCPA consent record or STOP handling.** There is no Twilio inbound
    webhook, so opt-outs depend entirely on Twilio's default STOP behavior. There is no consent
    ledger and no quiet-hours check by recipient time zone.
13. **Admin auth:** no MFA, no breached-password check, no per-account lockout, and the per-IP
    limiter likely collapses behind the Cloud Run proxy. No security headers on nginx or the APIs
    (CSP, HSTS, XFO, Referrer-Policy). Reset/invite tokens travel in URLs. OAuth has no PKCE and
    the state isn't bound to the browser.
14. **Retention not enforced:** the purge job exists but **is not scheduled**. It covers only 3
    tables (not contacts/leads/appointments/compliance_events/audit_log/KB/email_outbox) and only
    active tenants. Cloud SQL PITR backups keep deleted data (the DPA purge period is blank).
    **No per-data-subject DSAR** (only whole-tenant export/delete).
15. **Audit log is not tamper-evident:** the app role has UPDATE/DELETE on it, tenant deletion
    wipes it, and exports and consent events are not audited.

**Medium**
16. All 7 containers run as **root**; no digest-pinned bases; no HEALTHCHECK; worker VM SA has
    `cloud-platform` scope; secrets passed as `docker --env` (visible to `docker inspect`).
17. **CI has no SAST, secret scanning, npm audit, container/IaC scanning, SBOM, Dependabot, or
    SHA-pinned actions.** Five services' tests (fallback-pipeline, gemini-client, data-retention,
    db/ingestion, audio-pipeline) aren't run in CI.
18. **No transport encryption inside the VPC:** Postgres has no `sslmode`/`require_ssl`;
    Memorystore has no AUTH or transit encryption.
19. **Alerting not delivered:** alert rules exist, but no Alertmanager receiver. Tool Router and
    Admin API expose no metrics. No security-event alerts (guardrail hits, auth failures, toll
    anomalies).
20. **Local compose** publishes Postgres/Redis/LiveKit/Prometheus (lifecycle API on)/Grafana on
    0.0.0.0 with default credentials. This is dev-only but easy to carry over by accident. The
    legacy `provision_vm.sh` opens LiveKit ports to 0.0.0.0/0.
21. **Minor:** a `lead_id` passed to `ensure_contact_and_lead` isn't checked against the contact;
    the KB upload type check is extension-only, and PDF parsing is unsandboxed; outbound webhook
    signatures have no timestamp (replayable) and a DNS-rebinding window; validation errors echo
    input; possible slug takeover on signup for tenants with data but no registry row (unverified).

**Governance**
22. No `SECURITY.md`, threat model, AI use policy, model card, risk register, incident-response
    plan, or vendor register. `infra/observability/SECURITY_AUDIT.md` (2026-09) is stale.
    `docs/legal/*` are drafts with blank subprocessor lists and backup-purge period.
    `services/compliance/COMPLIANCE_AND_ESCALATION.md` exists and is a reasonable base.

**README claims the code doesn't support (to fix in Phase 3/4)**
- `services/compliance/README.md:19-28` describes Fair Housing enforcement as active. It is
  shadow mode by default.
- Root `README.md:95-98` says service-to-service auth is "per-tenant". For Tool Router it is one
  global secret plus a body-supplied `tenant_id`.
- Root `README.md:104-105` says data is "persisted with PII masking". That is true for Postgres
  only, not for Redis, logs, the broker SMS, or the LLM provider.
- The Caddyfile's "already encrypted (DTLS-SRTP)" is true only for the WebRTC leg, not
  Twilio↔LiveKit SIP.
