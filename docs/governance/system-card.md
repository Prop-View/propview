# System card: Propview inbound voice agent

Version 1.0, 2026-12-11. Owner: AI Eng + Security. Controls: PV-GOV-01. Companion to
[model-card.md](model-card.md); architecture detail lives in
[`docs/security/00-architecture.md`](../security/00-architecture.md).

## 1. What happens on a call

1. **Ingress.** The caller dials the agency's number (Twilio DID). Twilio's Elastic SIP Trunk sends
   the call to the LiveKit SIP gateway. The trunk accepts only Twilio signaling ranges with digest
   auth, over TLS with SRTP media (PV-TEL-01/02; config-complete, needs cloud verification).
2. **Dispatch.** The LiveKit dispatch rule starts the `propview-agent` worker. The worker resolves
   the tenant from the dialed number. An unknown number or inactive tenant ends the call; there is
   no default tenant.
3. **Kill switch check** (PV-DISC-04). If the AI is disabled globally or for the tenant, the caller
   hears a short notice and is transferred to the agency, or the call ends politely.
4. **Deterministic opening** (PV-DISC-01). A fixed, versioned clip plays before any model audio, on
   the Gemini path and the fallback path. It says the caller is speaking with an automated AI
   assistant, that the call is transcribed, and that they can ask for a person at any time. Then
   `consent_records` rows are written (purposes `recording` and `data_processing`, method `verbal`,
   with the script version).
5. **Conversation.** Gemini Live handles speech-to-speech. The system prompt holds the core policy;
   tenant text sits only inside a delimited data block (PV-AI-01).
6. **Guardrails on every finished caller utterance:** Fair Housing filter (enforcing by default),
   prompt-injection heuristics, card-number (Luhn) detection, and spoken escalation keywords
   (PV-AI-03/07, PV-PRIV-05, PV-DISC-03). **On agent output:** AI-status denial, prompt leakage and
   prohibited claims (PV-AI-04).
7. **Tools.** Every tool call goes to the Tool Router with a 60-second Ed25519 token naming tenant,
   call and caller (PV-AUTH-04). Arguments are strictly validated, and per-call budgets apply
   (PV-AI-05). Cancel and reschedule need SMS step-up verification plus explicit confirmation
   (PV-CALLER-01). Tool results that carry free text are marked untrusted and screened (PV-AI-02).
8. **Limits.** A maximum call duration with a spoken wrap-up warning, and an idle timeout (PV-COST-01).
9. **End of call.** The masked transcript is persisted to Postgres. The Redis live context (also
   masked) is deleted (PV-PRIV-03). If transferring, the broker SMS carries the number and reason
   only (PV-PRIV-09).

## 2. Safeguards by risk

| Risk (see [risk-register.md](risk-register.md)) | Safeguards |
|---|---|
| Undisclosed AI / transcription | Deterministic opening + consent log; truthful identity rule + output check |
| Impersonation / caller-ID spoofing | Step-up SMS code; voice and caller ID never authenticate |
| Prompt injection (spoken, KB, tenant text) | Data/instruction separation; untrusted envelopes; input heuristics; tool gating; output checks |
| Fair Housing steering | Caller-side filter enforcing by default with redirect clip; prompt rules; output check; bias catalog |
| PII leakage | Log redaction; masked Redis and Postgres; minimal broker SMS; per-contact DSAR; retention job |
| Denial of wallet / toll fraud | SIP allowlist + auth; call duration/idle limits; per-tenant rate limit; per-call tool budgets; NANP-only, non-premium transfer numbers |
| Account takeover (agency staff) | argon2id, TOTP MFA, lockout, idle sessions, re-auth for sensitive actions, security headers |
| Incident / model failure | Kill switch, deterministic escalation, fallback cascade, IR plan |

## 3. Known failure modes and residual risk

See [`docs/security/03-residual-risk.md`](../security/03-residual-risk.md) for the complete list.
The main ones:

- The first words of a non-compliant agent reply can be spoken before the output check runs
  (structural to streamed audio).
- Raw caller audio goes to Google (and to Deepgram on fallback). This is mitigated by paid-tier or
  Vertex terms and DPAs (PV-PRIV-04, proposed risk acceptance).
- A card number spoken aloud reaches the model before detection.
- SMS one-time codes are vulnerable to SIM swap (NIST 800-63B RESTRICTED). Accepted for low-value
  viewing changes.
- Caller objection to transcription is not automatically detected. The caller can ask for a person
  at any time.

## 4. Operating requirements

- Production must use a paid-tier Gemini API key or Vertex AI (no training on data), never a free key.
- Secrets come from GCP Secret Manager. The `CALL_TOKEN_*` pair, `INTERNAL_SERVICE_TOKEN`,
  `ENCRYPTION_KEY`, `DRAIN_TOKEN`, Twilio and SIP credentials must be provisioned before deployment.
- The data-retention and follow-up jobs must be scheduled.
- Alert delivery needs a receiver ([incident-response-plan.md](incident-response-plan.md)).
