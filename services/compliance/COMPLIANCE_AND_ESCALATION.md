# PROP-508: Compliance Rules & Escalation Workflows

Consolidates what's actually implemented for compliance (Fair Housing,
PII, disclosure) and escalation (human transfer, AI-engine fallback)
across `services/compliance/`, `services/prompts/`, and
`services/orchestrator/` — plus the multi-region regulatory surface the
architecture reference calls for and what of it is genuinely built vs.
still a gap. Status updated 2026-11-13.

## 1. Fair Housing / anti-steering (PROP-505)

Two layers, deliberately redundant:

1. **Deterministic pre-filter** — `fair_housing_filter.py`'s
   `check_fair_housing(text)`. Requires *both* a protected-class term
   (race, religion, national origin, familial status, disability, and
   locally-added classes like sexual orientation) *and* a
   demographic-question pattern in the same utterance, to avoid
   false-flagging ordinary questions ("is there a church nearby" must
   not trigger this). Returns a canned compliant redirect
   (`COMPLIANT_REDIRECT_RESPONSE`) or `None`.
2. **LLM instruction** — `system_prompt.py`'s "Fair Housing —
   non-negotiable" section, catching creatively-phrased steering
   questions the deterministic filter's keyword matching can't
   enumerate in advance.

**Live-wired in Phase 1**: `orchestrator.py` checks the accumulated
*caller's* transcript only when a caller `TranscriptChunk.finished` is
true. On a match, it clears the LiveKit playout queue, suppresses further
Gemini audio for that turn, and plays
`../orchestrator/fair_housing_audio/fair_housing_redirect.wav` (24 kHz,
mono, PCM16). The playback task is tracked and cancelled on barge-in or
shutdown. The canned response is also appended to the call transcript
after it plays successfully. The bundled audio was synthesized with the
local macOS `say` voice and does not match Gemini's selected voice.

**Remaining verification gap**: the check depends on Gemini marking a
caller transcript chunk `finished`. Text-driven runs previously observed
agent chunks never setting this flag; caller-side behavior has not yet
been verified with real microphone/SIP speech. This design does not add
latency to ordinary turns, but the live caller-transcription boundary
must be verified before claiming reliable enforcement. The filter also
requires both a protected-class term and a demographic-question pattern,
so novel phrasings still depend on the LLM instruction layer. The plan's
"100% of demographic/steering questions" target is not claimed.

## 1a. The community-data promise — closed by removing it (2026-12-06)

Both the deterministic redirect (`fair_housing_filter.COMPLIANT_REDIRECT_RESPONSE`)
and the system prompt's Fair Housing section used to offer the caller
"school ratings, crime statistics, or other public community data".

**None of that existed in this system.** No tool returned it and
`knowledge_base_chunks` held no such content. Observed live on three
separate calls (2026-12-03 and 2026-12-05): a caller took the offer up,
and the agent had to admit it could not access those resources and fall
back to an agent follow-up. **Failing a promise made one sentence
earlier is worse than never making it.**

**Resolved by taking the promise out**, since the wording and the
tooling have to move together and the tooling does not exist yet. The
redirect now offers only what this system can actually do — compare the
homes themselves on price, size and features. The system prompt repeats
the new sentence verbatim and additionally forbids offering community
data at all, and `test_redirect_promises_nothing_this_system_cannot_deliver`
fails if any of it comes back without the tool behind it.

The options below remain the way to make a *richer* offer truthful. Doing
any of them means re-widening the redirect and regenerating the clip
(`services/orchestrator/generate_fair_housing_clip.py`) in the same
change.

### The constraint that shapes every option

Steering — tailoring a recommendation to a protected characteristic — is
illegal. The 2026-12-03 caller's "I'm a bachelor, recommend on that
basis" is a direct request for it, and the right answer is still no. So
the goal is never "the agent suggests based on who you are". It is
**objective data, offered identically to every caller, which the caller
interprets for themselves.**

### Options, in the order worth doing them

1. **Close the existing promise.** A `get_area_data(city, zip)` tool
   returning school ratings (GreatSchools has an API) and crime rates
   (Austin and Dallas both publish open datasets) as plain figures. Low
   compliance risk precisely because the output is uniform and factual,
   and it is the only option that fixes a promise already being made.
2. **Act on stated needs, never stated demographics.** "Walkable", "near
   nightlife", "low maintenance", "short commute downtown" are all legal
   to act on, and happen to serve what the bachelor caller actually
   wanted. Walk Score has an API; commute time is a distance-matrix call.
   **The highest-value option**: genuinely useful recommendations with no
   compliance exposure, and mostly *prompt* work — redirect "I am X" into
   "what matters to you?".
3. **Amenity and POI proximity.** `properties.amenities` is already
   ingested; a places API would let the agent say "twelve restaurants
   within half a mile" — a fact, not a judgement.
4. **Explicitly off the table.** Anything inferring suitability from who
   the caller is, and demographic data from any source however neutral it
   looks. **Census tract data is a specific trap**: it is public, and
   using it to steer is still steering.

Status: brainstormed and accepted for a later stage, nothing built.

## 2. Mandatory AI disclosure (TCPA)

`system_prompt.py` requires Gemini to disclose it's an AI assistant
within its first turn, regardless of what the caller says first.
`tests/e2e-voice/scenarios.py` now includes a first-turn disclosure
scenario. It is an API-costing live test and has not yet been rerun with
a real Gemini key after this addition; the prompt requirement is not
proof that the model follows it on every call.

**2026-12-11 — deterministic opening (PV-DISC-01).** The prompt
requirement above is no longer the only disclosure. The orchestrator now
plays a committed recording before any agent audio, on the Gemini and
fallback paths alike: AI assistant, call transcribed ("transcribed", not
"recorded" — no audio is recorded anywhere), privacy notice available on
request, a person available on request. It writes two `consent_records`
rows (`recording`, `data_processing`, `verbal`, evidence including
`OPENING_SCRIPT_VERSION`). Full detail and the stated costs (~14s before
the greeting; caller not heard during it; interim non-production voice)
are in `../orchestrator/README.md` "Security controls".

**Consent objection — residual, deliberately signal-only.** "Caller
continuing = consent" is the consent model. `guardrails.detect_consent_objection`
recognises phrasings like "don't record this" / "I don't consent" and
writes a `consent_objection` compliance event, but nothing acts on it:
a heuristic is not reliable enough to end a call on, the caller has been
told a person is available, and a request for one is now honoured
deterministically (§5). Ending or transferring on objection needs a
product/legal decision first.

## 3. PII masking (PROP-506)

`pii_masking.py`'s `mask_pii()` — Presidio (regex+NER hybrid) over
`PERSON`/`PHONE_NUMBER`/`EMAIL_ADDRESS`/`CREDIT_CARD`/`US_SSN`/
`US_BANK_NUMBER`. Deliberately does not mask property addresses or
prices (core business data, not PII to hide from the CRM itself).

**Live-wired**: `orchestrator.py`
captures Gemini's speech transcription into a per-call buffer as the
call happens, and `transcript_store.py` masks it via this module and
persists it to `interactions.transcript` when the call ends, with the
RLS tenant context set inside the same transaction as the insert. See
`../orchestrator/README.md`'s transcript section for the real bug this
caught (a bare `set_config()` outside the insert's transaction silently
lost the tenant context).

## 4. Multi-region regulatory surface

The plan's Sprint Plan.md section 6 names three regions with distinct
requirements. **Only the US column has any real implementation** — the
other two are explicitly not built, not silently assumed-covered:

| Region | Framework | Requirement | Status |
|---|---|---|---|
| **US** | TCPA & Fair Housing Act | AI disclosure | Implemented (§2 above) |
| **US** | TCPA & Fair Housing Act | Anti-steering guardrails | Partially implemented (§1 — deterministic filter is live-wired; caller transcript finish behavior remains unverified) |
| **US** | TCPA | Prior express consent before automated *outbound* calling | **Not applicable yet** — this system only handles inbound calls; nothing here originates outbound calls to a consumer |
| **India** | DPDP Act 2023 & TRAI DND | Scrub against National DND registry before dialing | **Not built** — again, only relevant once outbound calling exists |
| **India** | DPDP Act 2023 | Consent manager, explicit opt-in capture | **Not built** — no consent-capture flow anywhere in this codebase |
| **India** | DPDP Act 2023 | Local data residency (store Indian citizen data in-region) | **Not built** — `db/migrations/` has no region-aware storage; one Postgres instance, wherever it's deployed |
| **UAE** | PDPL (Law 45/2021) | Explicit consent for recording/processing | **Partial** — a recorded notice plays in Arabic and English and is logged in `consent_records` (§4a). That is notice, with consent implied by staying on the line; whether it meets the "explicit" standard needs a UAE lawyer |
| **UAE** | TDRA | Licensed SIP trunking (e&/du) | **Not built** — `infra/telephony/` provisions Twilio only |
| **UAE** | PDPL | Cross-border data transfer restrictions | **Not built** |

See §4a for what Arabic/UAE support does and does not cover.

**Why the gap is real, not an oversight**: the Sprint Plan's own section
10 ("Critical Technical Clarification Questions") asks which geography
launches first — that question was never answered in this codebase's
history (no memory/decision record of a chosen launch region), so
building India/UAE-specific compliance machinery would be guessing at
requirements for a market that may not be the pilot target. The US-only
scope built so far (Fair Housing, TCPA disclosure, PII masking) matches
what the plan's own demo scenarios and DoD criteria actually specify in
detail; India/UAE are named but never worked through to the same level
of concreteness in the plan text itself.

## 3a. Deterministic call guardrails — `guardrails.py` (2026-12-11)

Pattern lists in the same spirit (and with the same honest limit) as
`fair_housing_filter.py`, run by the orchestrator on finished
utterances; every match is a row in `compliance_events` (016) with
masked text. `event_type` values added: `pci_card_number`,
`prompt_injection`, `consent_objection`, `output_ai_identity_denial`,
`output_prompt_leak`, `output_prohibited_claim`.

- **PV-PRIV-05 card numbers**: Luhn-valid 13-19 digit runs, digits or
  spoken words; masked in every transcript copy, recorded, one spoken
  warning per call. Residual: audio already reached the speech model.
- **PV-AI-03 prompt injection**: recorded every hit; 3rd hit transfers
  (or plays a fixed steering clip). One known false-positive shape
  ("you are now ...") is pinned in the test.
- **PV-AI-07**: Fair Housing now **enforces by default**
  (`FAIR_HOUSING_ENFORCE=false` restores shadow mode). The caller-side
  real-audio verification from §1 is still outstanding — enforcing
  before that is a deliberate risk trade: a false positive now replaces
  a legitimate answer, where before a true positive went unenforced.
- **PV-AI-04 output (light)**: agent denial of AI status (spoken
  correction, max 2/call), prompt-leak phrases or an 8-word verbatim run
  of the system prompt, prohibited claims (guaranteed appreciation,
  school quality, neighbourhood steering, legal/tax advice). Detection
  happens after the audio was heard: it records and corrects, it does
  not prevent. No canary token (would need a prompt change).

**Verified 2026-12-11**: compliance suite 161/161 (69 before:
`test_pan_detection.py` 16, `test_injection_guardrail.py` 51,
`test_output_guardrail.py` 25 new); orchestrator wiring
`tests/test_caller_guardrails.py` 9/9 against real Postgres.

## 4a. Arabic and the UAE (2026-12-17)

Two tenant settings (migration `023`): `call_language` (`en`, or `ar` for
Arabic plus English) and `market` (`US` or `AE`). Defaults keep every
existing tenant on English/US.

**Covered.** Guardrails run on Arabic as well as English: request for a
person, prompt injection, card numbers (Arabic-Indic digits and spoken
digit words), recording objections, denial of being an AI, prohibited
claims, and questions about who lives in an area. In the `AE` market the
refusal to those questions no longer cites US fair housing law. "Can
foreigners buy here?" and "are bachelors allowed?" are deliberately not
treated as steering: they are ordinary ownership and tenancy questions.
PII masking adds Emirates ID.

**Not covered, and not safe to assume:**
- The Arabic text (notice, announcements, SMS) and patterns were written by
  a developer. No native speaker or UAE lawyer has reviewed them.
- Arabic names are masked only where introduced ("my name is ...", "Mr
  ..."). spaCy has no Arabic model, and the English one tagged ordinary
  Arabic words as people, so its output on Arabic script is discarded.
- Regulation: TDRA-licensed trunking, PDPL cross-border transfer and data
  location are not built. Cabinet Resolution 56/2024 has recording-notice
  rules for telemarketing calls; whether it reaches inbound calls, and what
  RERA requires when advertising a listing by phone, were not established.
- UAE numbers: Twilio's guidelines describe UAE geographic numbers as
  inbound only, which may also block transfers to a broker. Untested.

**UAE launch research and build, 2026-12-20:** see
`docs/uae/UAE_LAUNCH.md`. It covers sourced answers to the 17 launch
questions, off-plan projects, the ORN on messages, WhatsApp templates,
one-way-safe UAE SMS wording, the 09:00-18:00 marketing window, and
spoken marketing consent. Recording consent is still notice-based; making
it affirmative is a decision for counsel (that document, B5).

## 5. Escalation workflows

Two distinct kinds of escalation, both engine-agnostic by design (see
each's own README for full detail):

- **Human escalation (PROP-503/504)** — `services/orchestrator/human_transfer.py`
  + `pre_transfer_summary.py`. Triggered by the caller explicitly asking
  for a person (`system_prompt.py`'s "Transferring to a human" section
  instructs Gemini to call `transfer_to_human_agent` immediately, no
  clarifying questions). **Since 2026-12-11 (PV-DISC-03) also
  deterministic**: a spoken request for a person or keypad 0 transfers
  without the model (orchestrator README, "Security controls"); this is
  also the only route to a person while on the tool-less fallback.
  Sends a context SMS to the broker (caller phone, redacted transfer
  reason, latest BANT snapshot — **no transcript text since PV-PRIV-09**) *before*
  hard-transferring the caller's SIP leg via LiveKit's
  `TransferSIPParticipant` API. Not live-verified (no real SIP deployment).
- **Engine escalation / fallback (PROP-501/502)** — `services/fallback-pipeline/`.
  Triggered automatically by `HealthMonitor` (response latency >1200ms or
  2 consecutive session errors), not by the caller. Swaps the active S2S
  engine from Gemini Live to the cascaded Deepgram→GPT-4o-mini→Cartesia
  pipeline mid-call. Each external client verified reaching its real API
  with a fake key; the swap mechanism is unit-tested; not yet exercised
  against a real live call.

Both share the same underlying property: the orchestrator's audio
pipeline (barge-in, transcript capture, PII masking, telemetry) doesn't
need to know which "mode" it's in — human transfer ends the call (caller
leaves the LiveKit room entirely), fallback keeps it going on a
different backend, and neither needs orchestrator-level special-casing
beyond the swap/transfer call itself.

## Definition of Done (from Sprint Plan)

- [x] Fair Housing filter implemented, tested, and live-wired to replace
      Gemini audio with a pre-recorded redirect; caller-side transcript
      completion behavior still needs real-audio verification (§1).
- [x] TCPA AI-disclosure requirement in the system prompt.
- [x] First-turn disclosure scenario added to the live E2E suite; real-key
      verification remains outstanding (§2).
- [x] PII masking implemented, tested, and live-wired into the transcript
      write path (PROP-506).
- [x] Human escalation workflow documented and implemented (PROP-503/504).
- [x] Engine-level fallback escalation documented and implemented
      (PROP-501/502).
- [x] Arabic guardrails, Arabic PII masking and the Arabic/English opening
      notice — unit-tested 2026-12-17 (§4a).
- [ ] Arabic wording and guardrail patterns reviewed by a native Gulf
      Arabic speaker, and the notice by a UAE lawyer (§4a).
- [ ] Arabic names masked when the speaker does not introduce them (§4a).
- [x] UAE follow-ups: marketing consent captured by voice, nurture only
      09:00-18:00 Dubai, no "reply" wording on one-way UAE SMS — tested
      2026-12-20 against real Postgres, Twilio mocked (docs/uae/UAE_LAUNCH.md).
- [ ] Affirmative (not notice-only) recording consent on UAE calls, and the
      DIFC Regulation 10 notice for DIFC brokerages (docs/uae/UAE_LAUNCH.md).
- [ ] India (DPDP/TRAI) and UAE (PDPL/TDRA) compliance — not built,
      pending a launch-region decision this codebase's history doesn't
      contain.
- [ ] Consent management / outbound-calling compliance (TCPA prior
      consent, DND scrubbing) — not applicable yet, this system is
      inbound-only.
- [x] Deterministic opening disclosure + consent_records (PV-DISC-01),
      card/injection/output guardrails and deterministic escalation —
      tested 2026-12-11 (§2, §3a, §5).
- [ ] Opening disclosure and guardrails heard on a real SIP call.
- [ ] Decision on what a detected consent objection should do (§2).
