# 01 — Threat model (Phase 2)

**Baseline:** `test/dev` @ `0570462`. Builds on [`00-architecture.md`](00-architecture.md) (component IDs C1–C18
and trust boundaries TB0–TB6 are defined there). Controls referenced as `PV-*` are defined in
[`02-control-matrix.csv`](02-control-matrix.csv).
**Method:** STRIDE per component and per trust boundary, with MITRE ATLAS techniques for the AI
components. Risks are scored **Likelihood (1–5) × Impact (1–5)**:

| Score | Likelihood | Impact |
|---|---|---|
| 1 | needs insider + several failures | negligible |
| 2 | needs a leaked secret or internal foothold | one caller inconvenienced |
| 3 | skilled external attacker, no foothold | one caller harmed, or limited regulatory exposure |
| 4 | low-skill / tooling widely available | many callers or one tenant harmed; class-action exposure |
| 5 | happens without an attacker (normal use) | cross-tenant breach, or platform-wide legal/regulatory event |

**Assumptions:** GCP, Twilio, LiveKit, and Google Gemini are trusted to operate their own services
correctly. Agency users (tenants) are *semi-trusted*: trusted with their own data, never with
another tenant's data or the platform. Callers are **untrusted**, and so is everything they say.

**On precision of framework references:** OWASP ASVS 5.0 items are mapped at the chapter level
(V1–V17). The exact requirement IDs (e.g. `V6.x.y`) get pinned in each Phase 3 change set,
because the matrix would otherwise pretend to a precision we haven't verified line by line.
MITRE ATLAS technique IDs reflect the ATLAS matrix as known at writing; re-check them against the
current release before an audit. Every state-law item is marked *verify current status*.

---

## 1. STRIDE by component

S = Spoofing, T = Tampering, R = Repudiation, I = Information disclosure, D = Denial of service,
E = Elevation of privilege. Each line: threat → current state → control.

### C1/C2 Telephony ingress (Twilio SIP → LiveKit SIP)
- **S** Caller ID spoofing. Caller ID is used as identity → **R1**. → PV-CALLER-01, PV-TEL-05
- **S/E** Direct SIP INVITE to the LiveKit SIP endpoint, bypassing Twilio (trunk accepts any
  source) → **R3**. → PV-TEL-01
- **I** Eavesdropping on SIP/RTP between Twilio and LiveKit (TCP, no SRTP) → R16. → PV-TEL-02
- **D** SIP flood / call pumping drives up Gemini cost and exhausts workers → **R3**. → PV-TEL-01, PV-COST-01
- **T** Forged telephony webhooks: none exist today. → PV-TEL-03 (applies when STOP handling is added)

### C3 Orchestrator / call worker
- **I** Raw PII in stdout logs (tool args, Fair Housing utterances, SIP attributes) → **R6**. → PV-PRIV-01
- **I** Raw transcript in Redis, 4h TTL, Redis without AUTH/TLS → **R6**. → PV-PRIV-03
- **D** Unauthenticated `POST /drain` on `:9090` with host networking → R11. → PV-AUTH-07
- **D/$** No max duration, turns, or idle timeout → **R4**. → PV-COST-01
- **R** No record that the AI/recording disclosure was given → **R2**. → PV-DISC-01, PV-LOG-01
- **E** Fallback path drops the disclosure and all tools, including transfer → R10. → PV-AI-10

### C4/C5 Gemini Live and the fallback models (ATLAS)
- **AML.T0051.000** Spoken prompt injection ("ignore your instructions…") → **R8**. → PV-AI-03, PV-AI-04, PV-AI-09
- **AML.T0051.001** Indirect injection via KB documents and tenant `agency_name`/`greeting` → R13. → PV-AI-01, PV-AI-02
- **AML.T0054** Jailbreak into off-policy speech (legal/financial advice, steering) → **R7**, **R9**. → PV-AI-04, PV-AI-06, PV-AI-07
- **AML.T0056** System-prompt extraction over voice → R8. → PV-AI-04
- **AML.T0034 / T0029** Cost harvesting / denial of ML service → **R4**. → PV-COST-01
- **I (provider)** Raw caller audio (all spoken PII) goes to Google; a free-tier key was used in
  dev, and Gemini's unpaid-tier terms permit use for product improvement (verify the current
  terms) → **R12**. → PV-PRIV-04 (paid tier/Vertex + DPA; residual risk accepted)
- **Inaudible/adversarial audio** (ultrasonic or hidden commands): defences live inside the model
  and the telephony codec (8 kHz G.711 strips most ultrasonic content). → Residual risk accepted after PV-AI-03/04; covered by red-team PV-AI-09.

### C7 System prompt builder
- **T/E** Tenant-controlled text interpolated into system instructions (`agency_name` unbounded) → R13. → PV-AI-01
- **Integrity** Self-contradiction on school ratings (`system_prompt.py:115` vs `:263-265`) → R7. → PV-AI-06

### C8 Compliance (Fair Housing, PII masking)
- **Policy** Fair Housing filter in shadow mode by default; caller-side only; never checks agent output → **R9**. → PV-AI-07
- **I** Masking misses addresses (by design), `leads.notes`, KB uploads → R6. → PV-PRIV-02

### C9 Tool Router
- **S/E** `tenant_id`, `caller_phone_number`, `lead_id` taken from the request body behind a single
  shared token; omitted `tenant_id` → `"default"` → **R5**. → PV-AUTH-04
- **E (business logic)** Cancel/reschedule/disclosure authorized by caller ID alone → **R1**. → PV-CALLER-01, PV-AI-05
- **D/$** Per-tenant limit only (120/10s); `book_site_visit` sends an SMS to any caller-ID number → R4. → PV-AI-05, PV-COST-01
- **T** `ensure_contact_and_lead` accepts any `lead_id` in the tenant without checking the contact → low. → PV-AI-05

### C10 Postgres / C11 Redis
- **E** App role can EXECUTE SECURITY DEFINER registry functions: reroute any DID, suspend any tenant → R14. → PV-AUTH-06
- **R/T** `audit_log` mutable by the app role and wiped on tenant delete → R18. → PV-LOG-01
- **I** No TLS to Cloud SQL / Memorystore inside the VPC; no Redis AUTH → R6. → PV-CRYPTO-01, PV-PRIV-03
- **I** Deleted data persists in PITR backups; purge job unscheduled → R15. → PV-PRIV-06

### C12 Admin API / C13 Dashboard
- **S** Credential stuffing: no MFA, no breached-password check, per-IP limiter likely one shared
  bucket behind the Cloud Run proxy → **R11**. → PV-AUTH-01
- **I** No CSP/HSTS/XFO; bearer token in sessionStorage (stolen by any XSS); reset tokens in URLs → R11. → PV-APPSEC-01, PV-AUTH-02
- **S** OAuth state not bound to the browser, no PKCE → low. → PV-AUTH-05
- **I** SSRF via tenant webhook URL (DNS rebinding window) → low. → PV-APPSEC-03
- **D/E** PDF parsing in-process, no timeout → low. → PV-APPSEC-04
- **I** No per-data-subject export/deletion → R15. → PV-PRIV-07

### C14 Follow-up manager / SMS
- **Legal** Nurture and no-show SMS with no consent record, no STOP handling of our own, no
  quiet hours → **R10**. → PV-CONS-01
- **I** Broker pre-transfer SMS carries the caller number and the last 3 raw caller lines → R6. → PV-PRIV-09

### C17 Observability / C18 CI
- **D** Alerts defined but never delivered → R17. → PV-LOG-02
- **T (supply chain)** No SAST, secret scanning, image scanning, SBOM, or SHA-pinned actions;
  root containers; unhashed spaCy model download → R17. → PV-SC-01, PV-SC-02, PV-INFRA-01

## 2. STRIDE by trust boundary

| Boundary | S | T | R | I | D | E |
|---|---|---|---|---|---|---|
| TB0→TB1 caller→Twilio | caller ID spoof (R1) | — | no disclosure record (R2) | — | call pumping (R3) | — |
| TB1 Twilio→LiveKit SIP | unauthenticated trunk (R3) | RTP injection (no SRTP) | — | cleartext SIP/RTP (R16) | SIP flood (R3) | — |
| TB2→TB3 worker→model providers | — | indirect injection via prompt (R13) | — | raw audio to provider (R12) | quota exhaustion (R4) | jailbreak → off-policy actions (R7/R8) |
| TB2→TB4 worker→Tool Router | any token holder picks any tenant (R5) | tool args from model output | tool_invocations kept (good) | — | per-tenant limit only | caller-ID-only authz (R1) |
| TB0→TB4 internet→Admin API | credential stuffing (R11) | — | mutable audit log (R18) | missing headers, XSS token theft | per-IP limiter collapse | — |
| TB4/TB2→TB5 services→data | — | — | audit wipe on delete (R18) | no TLS/AUTH in VPC (R6) | — | SECURITY DEFINER misuse (R14) |
| TB4→TB6 services→business third parties | OAuth state not browser-bound | — | — | SMS content to broker (R6) | — | SSRF (low) |

## 3. Voice-agent threats: disposition

Every engagement-scope voice threat has either a control or an explicit (proposed) risk acceptance.

| ID | Threat | Disposition | Controls | Residual / acceptance |
|---|---|---|---|---|
| VOICE-01 | Spoken / audio-borne / transcript- or tool-borne prompt injection | Control | PV-AI-01, AI-02, AI-03, AI-04, AI-09 | **Accept (proposed):** Gemini consumes raw audio, so inaudible-command resistance depends on the model; the G.711 PSTN codec limits it. |
| VOICE-02 | Impersonation / voice deepfakes | Control | PV-CALLER-01: voice and caller ID never authenticate; step-up code to the number on file | SIM-swap on the victim's number (NIST 800-63B RESTRICTED); acceptable for low-value actions (viewing changes). |
| VOICE-03 | Caller ID spoofing; STIR/SHAKEN | Control (inbound) / N/A (outbound) | PV-CALLER-01, PV-TEL-05 | No outbound calls exist, so outbound attestation doesn't apply. |
| VOICE-04 | Social engineering for other customers' data/actions | Control | PV-CALLER-01, AI-05, AI-04 | — |
| VOICE-05 | Toll fraud, call pumping, denial of wallet | Control | PV-COST-01, TEL-01, TEL-04 | Inbound toll costs land on the tenant's DID; Twilio usage triggers recommended. |
| VOICE-06 | Media/signaling security; webhook signatures | Control | PV-TEL-02, TEL-01, TEL-03 | — |
| VOICE-07 | PII leakage into transcripts/logs/LLM/analytics | Control | PV-PRIV-01, 02, 03, 04, 09 | **Accept (proposed):** the speech-to-speech provider necessarily receives raw audio (mitigated by paid tier + DPA). |
| VOICE-08 | DTMF card capture / PCI scope | Control (containment) | PV-PRIV-05 | **Accept (proposed):** if a caller volunteers a card number aloud, it reaches Gemini before any filter can act. No card use case exists. |
| VOICE-09 | System prompt leakage via speech | Control | PV-AI-04, AI-01 | No secrets in the prompt (verified); exposure is IP/reputational. |
| VOICE-10 | Hallucinated commitments (price, policy, legal/medical) | Control | PV-AI-06, AI-04 | Detection is post-hoc on output transcripts; audio already spoken can only be corrected, not unsaid. |

**A structural limit on all output guardrails (behavior change, flagged per Rule 4):** Gemini Live
streams audio. A guardrail can only act on the output *transcript*, which lags the audio slightly.
So PV-AI-04 can cut the rest of a reply and issue a correction. It cannot prevent the first words.
Holding audio until the transcript is checked would add latency on every turn, on top of the
already-over-target p50 ≈ 1.7s. We don't recommend that.

## 4. Risk register (all identified risks)

| ID | Risk | L | I | Score | Primary controls |
|---|---|---|---|---|---|
| R1 | Spoofed caller ID cancels/moves another person's viewing and learns its details | 4 | 4 | 16 | PV-CALLER-01, PV-AI-05 |
| R2 | No recording/transcription disclosure or consent record → all-party-consent / CIPA claims; AI disclosure unverified and skipped on fallback | 4 | 5 | 20 | PV-DISC-01, PV-DISC-02, PV-AI-10 |
| R3 | Unauthenticated SIP ingress: forged/flooded calls bypass Twilio, cost + capacity abuse | 4 | 4 | 16 | PV-TEL-01, PV-COST-01 |
| R4 | Denial of wallet via long/looping calls (no duration/turn/idle limits) | 4 | 4 | 16 | PV-COST-01 |
| R5 | Tool Router trusts body `tenant_id`: a leaked token or worker compromise → cross-tenant read/write | 2 | 5 | 10 | PV-AUTH-04, PV-INFRA-02 |
| R6 | PII in logs, Redis (no AUTH/TLS), and broker SMS → breach of caller PII | 3 | 4 | 12 | PV-PRIV-01, PV-PRIV-03, PV-PRIV-09, PV-CRYPTO-01 |
| R7 | Hallucinated commitments or advice (price, availability, legal/financial, school ratings) | 4 | 3 | 12 | PV-AI-06, PV-AI-04 |
| R8 | Spoken prompt injection → system-prompt leak or off-policy behavior | 4 | 3 | 12 | PV-AI-03, PV-AI-04, PV-AI-09 |
| R9 | Fair Housing violation by the agent (steering), with the filter in shadow mode and no output check | 3 | 5 | 15 | PV-AI-07, PV-BIAS-01, PV-AI-04 |
| R10 | Marketing/nurture SMS without consent or STOP handling → TCPA/state statutory damages | 3 | 4 | 12 | PV-CONS-01 |
| R11 | Agency account takeover (no MFA, weak throttling, no headers) → tenant data, KB/prompt tampering | 3 | 4 | 12 | PV-AUTH-01, PV-AUTH-02, PV-APPSEC-01 |
| R12 | Caller audio/PII retained or used for training by the AI provider (free-tier terms) | 3 | 4 | 12 | PV-PRIV-04, PV-GOV-04 |
| R13 | Indirect prompt injection via tenant prompt fields or KB documents | 2 | 4 | 8 | PV-AI-01, PV-AI-02 |
| R14 | App DB role abuses SECURITY DEFINER registry functions → DID hijack / tenant suspension | 2 | 5 | 10 | PV-AUTH-06 |
| R15 | Retention not enforced; no per-subject DSAR; deleted data in backups → CCPA exposure | 3 | 3 | 9 | PV-PRIV-06, PV-PRIV-07 |
| R16 | Interception of SIP/RTP on the PSTN leg | 2 | 3 | 6 | PV-TEL-02 |
| R17 | Supply-chain or container compromise undetected (no scanning, root, no alert delivery) | 2 | 4 | 8 | PV-SC-01, PV-INFRA-01, PV-LOG-02 |
| R18 | Repudiation: audit log mutable and wiped on tenant deletion | 2 | 3 | 6 | PV-LOG-01 |
| R19 | No kill switch / guaranteed human path during an incident or model failure | 3 | 4 | 12 | PV-DISC-04, PV-DISC-03 |
| R20 | Card data volunteered aloud reaches provider, Redis, logs | 2 | 3 | 6 | PV-PRIV-05 |
| R11b | Worker taken out of service via unauthenticated `/drain` | 2 | 3 | 6 | PV-AUTH-07 |

## 5. Top 15 risks (L × I, ties broken by impact)

| Rank | ID | Score | Risk |
|---|---|---|---|
| 1 | R2 | 20 | No recording/transcription disclosure or consent record; AI disclosure unverified, skipped on fallback |
| 2 | R1 | 16 | Spoofed caller ID can cancel/move/learn another person's appointments |
| 3 | R3 | 16 | Unauthenticated SIP ingress (cost + capacity abuse) |
| 4 | R4 | 16 | Denial of wallet: no call duration/turn/idle limits |
| 5 | R9 | 15 | Fair Housing steering by the agent; filter in shadow mode, no output check |
| 6 | R6 | 12 | Caller PII in logs, unauthenticated Redis, broker SMS |
| 7 | R10 | 12 | SMS follow-ups without consent ledger/STOP handling (TCPA) |
| 8 | R11 | 12 | Agency account takeover (no MFA, weak throttling, no headers) |
| 9 | R12 | 12 | AI provider retention/training on caller audio (free-tier terms) |
| 10 | R19 | 12 | No kill switch or guaranteed path to a human |
| 11 | R7 | 12 | Hallucinated commitments / prohibited advice |
| 12 | R8 | 12 | Spoken prompt injection → prompt leak / off-policy speech |
| 13 | R5 | 10 | Tool Router trusts body `tenant_id` → cross-tenant compromise if token leaks |
| 14 | R14 | 10 | App role can reroute DIDs / suspend tenants via SECURITY DEFINER functions |
| 15 | R15 | 9 | Retention not enforced; no per-subject DSAR; deleted data in backups |

## 6. Control matrix summary

234 requirement rows across 16 framework groups, mapped to **61 internal controls**
(`PV-*`: 20 P0, 28 P1, 13 P2). A row's status is the *weakest* status among the controls it maps
to, so a requirement only counts as met when every control behind it is.

| Framework | Rows | N/A | Implemented | Partial | Risk-accept (proposed) | Not started |
|---|---|---|---|---|---|---|
| OWASP ASVS 5.0 (L2) | 20 | 2 | 0 | 8 | 0 | 10 |
| OWASP Top 10:2025 | 10 | 0 | 0 | 2 | 0 | 8 |
| OWASP API Security Top 10 (2023) | 10 | 0 | 0 | 3 | 0 | 7 |
| OWASP Top 10 for LLM Apps 2025 | 10 | 0 | 0 | 0 | 0 | 10 |
| OWASP Agentic AI T&M (T1–T15) | 15 | 5 | 0 | 2 | 0 | 8 |
| MITRE ATLAS | 14 | 2 | 0 | 2 | 0 | 10 |
| Voice-agent threats (engagement) | 10 | 0 | 0 | 1 | 0 | 9 |
| NIST AI RMF 1.0 | 19 | 0 | 0 | 2 | 0 | 17 |
| NIST AI 600-1 | 12 | 2 | 0 | 2 | 0 | 8 |
| NIST CSF 2.0 | 22 | 0 | 0 | 4 | 0 | 18 |
| NIST SP 800-53 r5 (Moderate) | 20 | 3 | 0 | 5 | 0 | 12 |
| NIST SP 800-63B | 7 | 0 | 0 | 6 | 0 | 1 |
| ISO/IEC 42001 Annex A | 9 | 0 | 0 | 1 | 0 | 8 |
| ISO/IEC 27001:2022 Annex A | 25 | 1 | 1 | 6 | 0 | 17 |
| SOC 2 TSC | 17 | 0 | 0 | 5 | 0 | 12 |
| US legal/regulatory | 14 | 5 | 0 | 3 | 0 | 6 |
| **Total** | **234** | **20** | **1** | **52** | **0** | **161** |

**Control-level view** (more informative than row roll-ups, because one weak control drags down
every row it touches): of the 61 controls, **1 implemented** (PV-AUTH-03 RBAC + RLS tenant
isolation), **28 partial** (existing code to build on), **1 risk acceptance proposed** (PV-PRIV-04:
the provider receives raw audio), and **31 not started**.

**Legal review:** 15 rows are flagged `legal_review_needed = Y`, all in "US legal/regulatory" plus
NIST 600-1 2.10 (IP). None of them is a legal conclusion.

## 7. What changes behavior (Rule 4 flags for Phase 3)

| Control | Behavior change |
|---|---|
| PV-DISC-01 | Every call starts with a fixed ~8–12s recorded disclosure before the agent speaks. This lengthens time-to-first-answer. |
| PV-CALLER-01 | Cancel/reschedule needs a code SMSed to the caller's number. Callers on a different phone, or a landline, must go to a human. |
| PV-COST-01 | Calls are hard-capped (proposed 20 min, warning at 18). Long legitimate calls get cut and offered a callback. |
| PV-AI-07 | Fair Housing enforcement on by default. False positives interrupt real callers (recall/precision is measured in tests). |
| PV-AI-04 | Output guardrail may cut the agent mid-sentence and correct itself. |
| PV-CONS-01 | Nurture/no-show SMS stops for anyone without a recorded consent. Fewer follow-ups go out. |
| PV-AUTH-01 | Owners must enroll MFA. |
| PV-AUTH-04 | Tool Router stops accepting calls without a per-call token. The orchestrator and router must deploy together. |
