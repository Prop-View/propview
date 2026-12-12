# Executive summary: Propview security and AI governance program

2026-12-11 · For leadership and counsel · Detail: [`CYBERSECURITY.md`](CYBERSECURITY.md)

## Where we started

Propview answers real-estate inbound calls with a Gemini voice agent. A code-level review (Phase 1)
found a solid base: strong tenant isolation in the database, hashed credentials, encrypted calendar
tokens and PII masking in stored transcripts. It also found gaps that mattered for a US launch:

- **Callers were never told the call was transcribed by AI, and no consent was recorded** (highest
  risk, score 20/25; all-party-consent state laws).
- Anyone presenting a caller's phone number could cancel or learn that caller's appointments.
- The phone-line entry point accepted calls from anywhere, unencrypted.
- No limits on call length, no kill switch, no guaranteed path to a human.
- Caller PII in logs and in an unauthenticated cache; marketing texts with no opt-out handling.
- No MFA for agency accounts; the app's database role could reroute phone numbers.

## What was done

- **Threat model and control matrix (Phase 2):** 21 scored risks; 61 controls mapped to 234
  requirements across OWASP (web, API, LLM, agentic), MITRE ATLAS, NIST (AI RMF, 600-1, CSF 2.0,
  800-53, 800-63B), ISO 42001/27001, SOC 2 and US law.
- **Controls built (Phase 3):**
  - **Calls:**
    - a fixed AI and transcription disclosure plays before the AI speaks, and a consent record is
      written for each call;
    - callers can always reach a person by voice or by pressing 0;
    - a kill switch, global or per agency, works within seconds;
    - calls are capped at 20 minutes and end after long silence.
  - **Caller safety:**
    - booking changes need a texted code plus spoken confirmation;
    - card numbers are blocked and masked;
    - Fair Housing filtering is now on by default;
    - prompt-injection and output checks run on every utterance.
  - **Data:**
    - personal data is redacted from logs and the live cache, and the cache is deleted at call end;
    - per-person export and deletion;
    - a retention job covering all data (it had been broken);
    - SMS opt-out (STOP) handling, with marketing texts off until consent is captured.
  - **Accounts and platform:**
    - MFA, lockout, idle sessions and re-authentication for sensitive actions;
    - least-privilege database roles and an append-only audit log;
    - signed per-call tokens between services;
    - security headers;
    - non-root containers and TLS-only phone and data links;
    - secrets moved to Secret Manager;
    - security scanners, an SBOM and Dependabot in CI.
- **Governance (Phase 4):** 13 documents in `docs/governance/` and `SECURITY.md`: AI use policy,
  model and system cards, AI-BOM, data inventory and retention, risk register, incident response
  (with kill-switch and key-rotation runbooks), vendor register, human oversight, change management,
  legal checklist, roles and training.
- **Verification (Phase 5):** 1,135 automated tests pass against real Postgres/Redis (up from about
  490); lint and Terraform validation are clean. Three real defects were found and fixed along the
  way: a cross-tenant link between listings, a retention job that crashed on every run, and broken
  knowledge-document uploads.

## Status

| | Count |
|---|---|
| Controls implemented and tested | 31 |
| Implemented, take effect on deployment | 11 |
| Partial | 17 |
| Not started | 1 (caller-ID attestation signal, low value) |
| Risk acceptance proposed | 1 (AI provider processes raw audio) |

All 20 top-priority (P0) controls: 14 done, 4 pending deployment, 2 partial. The top risk (no
disclosure) went from 20 to 10; caller impersonation from 16 to 4.

## What leadership needs to decide or fund

1. **Legal review before launch** ([checklist](../governance/compliance-checklist.md)). In
   particular: whether the opening wording is enough for all-party-consent states; which texts count
   as transactional under the TCPA; DSAR and retention periods; Colorado AI Act applicability.
2. **Accept the residual risks** in [`03-residual-risk.md` §5](03-residual-risk.md), chiefly that the
   AI provider necessarily hears raw audio. This is conditional on a **paid Gemini tier or Vertex,
   plus DPAs** with Google, Twilio, Deepgram, OpenAI and Cartesia.
3. **Fund the deployment window** (12-step checklist). Several changes need cloud and vendor access
   and must be done together in staging.
4. **Close the launch blockers:**
   - the primary Gemini model returned "not found" with the dev key;
   - nothing has yet been tested on a real phone call or with the real model;
   - the dashboard needs MFA and re-authentication screens.
5. **Name owners** for the roles in [roles-and-training.md](../governance/roles-and-training.md).

**Business impact to note:** nurture (marketing) texts are switched off until a consent capture
step exists. The new disclosure adds about 14 seconds at the start of each call with the interim
recording; a shorter, counsel-approved script will reduce that.

*This is an engineering assessment, not legal advice.*
