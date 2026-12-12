# Risk register

Version 1.1, 2026-12-11 (after Phase 3). Owner: Security lead. Control: PV-GOV-02. Method:
likelihood (L) × impact (I), each scored 1–5, as in [`01-threat-model.md` §4](../security/01-threat-model.md).
"Inherent" is the Phase 2 score. "Residual" assumes the controls are **deployed**. Where a control is
still pending deploy, the "Residual today" column shows the real production exposure until then.

Review: quarterly, after every SEV1/SEV2, and on every AI-critical change.

| ID | Risk | Inherent | Controls (status) | Residual today | Residual after deploy | Treatment / owner |
|---|---|---|---|---|---|---|
| R1 | Spoofed caller ID changes or learns another person's viewing | 16 | PV-CALLER-01 ✅, PV-AI-05 ✅ (confirm + budgets) | 4 | 4 | Reduce. SIM-swap residual accepted (low value). Backend |
| R2 | No transcription/AI disclosure or consent record | 20 | PV-DISC-01 ✅, PV-DISC-02 ✅, PV-AI-10 ◐ | 10 | 10 | Reduce. Opening wording NEEDS LEGAL REVIEW; production voice render pending. Backend + Legal |
| R3 | Unauthenticated SIP ingress | 16 | PV-TEL-01 ⏳ | 16 | 8 | Reduce. Needs the LiveKit allowlist enabled + trunk update. Platform |
| R4 | Denial of wallet via long/looping calls | 16 | PV-COST-01 ◐ (duration + idle; no concurrency caps) | 8 | 8 | Reduce. Add per-number/tenant concurrency caps. Backend |
| R5 | Cross-tenant tool calls via body `tenant_id` | 10 | PV-AUTH-04 ✅, PV-INFRA-02 ⏳ | 5 | 5 | Reduce. Platform |
| R6 | PII in logs, Redis, broker SMS | 12 | PV-PRIV-01 ✅, PV-PRIV-03 ✅, PV-PRIV-09 ✅, PV-CRYPTO-01 ⏳ | 8 | 6 | Reduce. Redis TLS/AUTH on apply. Platform |
| R7 | Hallucinated commitments / prohibited advice | 12 | PV-AI-06 ✅ (prompt), PV-AI-04 ✅ (detect + correct) | 9 | 9 | Reduce. Live red-team run pending. AI Eng |
| R8 | Spoken prompt injection | 12 | PV-AI-03 ✅, PV-AI-04 ✅, PV-AI-05 ✅, PV-AI-09 ◐ | 9 | 9 | Reduce; heuristic limits accepted. AI Eng |
| R9 | Fair Housing steering | 15 | PV-AI-07 ✅ (enforcing), PV-AI-04 ✅, PV-BIAS-01 ◐ | 10 | 10 | Reduce. Real-audio verification + persona eval pending. AI Eng + Legal |
| R10 | SMS without consent / STOP handling (TCPA) | 12 | PV-CONS-01 ◐, PV-TEL-03 ⏳ | 4 | 4 | Reduce (nurture off). NEEDS LEGAL REVIEW for transactional classification. Legal |
| R11 | Agency account takeover | 12 | PV-AUTH-01 ◐ (MFA API-only), PV-AUTH-02 ✅, PV-APPSEC-01 ⏳ | 8 | 8 → 4 once the dashboard MFA UI ships | Reduce. Frontend |
| R12 | Provider retention/training on caller audio | 12 | PV-PRIV-04 (risk acceptance proposed), PV-GOV-04 ◐ | 12 | 4 once paid tier/Vertex + DPAs are in place | Transfer/accept. Legal |
| R13 | Indirect injection via tenant fields / KB | 8 | PV-AI-01 ✅, PV-AI-02 ◐ | 4 | 4 | Reduce. Add upload-time screening. AI Eng |
| R14 | App role abuses registry functions | 10 | PV-AUTH-06 ✅ | 5 | 5 | Reduce. Backend |
| R15 | Retention / DSAR / backups | 9 | PV-PRIV-06 ⏳, PV-PRIV-07 ✅ | 6 | 6 | Reduce. Legal sets periods. Backend + Legal |
| R16 | SIP/RTP interception | 6 | PV-TEL-02 ⏳ | 6 | 3 | Reduce. Platform |
| R17 | Undetected supply-chain/container compromise | 8 | PV-SC-01 ⏳, PV-INFRA-01 ⏳, PV-LOG-02 ⏳ | 8 | 4 | Reduce. Platform |
| R18 | Audit log repudiation | 6 | PV-LOG-01 ◐ (append-only, not hash-chained) | 3 | 3 | Accept residual. Backend |
| R19 | No kill switch / human path | 12 | PV-DISC-04 ✅, PV-DISC-03 ◐ (no voicemail) | 4 | 4 | Reduce. Ops |
| R20 | Card data spoken aloud | 6 | PV-PRIV-05 ✅ | 6 | 6 | **Accept (proposed):** audio reaches the model before detection |
| R11b | Worker taken out via `/drain` | 6 | PV-AUTH-07 ✅ | 3 | 3 | Reduce. Platform |

Legend: ✅ implemented · ⏳ implemented, pending deploy · ◐ partial.

## New risks found or introduced in Phase 3

| ID | Risk | L | I | Score | Treatment |
|---|---|---|---|---|---|
| R21 | **Primary model availability:** Gemini Live returned HTTP 404 for both `gemini-3.8-live` and `gemini-3.1-flash-live-preview` with the dev key on 2026-12-11. If that holds in production, every call runs on the tool-less fallback. | 3 | 4 | 12 | Verify the model ID and key tier before launch; alert on the fallback-switch rate. AI Eng |
| R22 | **Deployment cutover:** Redis instance replacement, new required secrets, the TLS-only SIP switch, and startup guards that refuse old DSNs could cause an outage if applied without staging | 3 | 3 | 9 | Staged rollout checklist in [`03-residual-risk.md`](../security/03-residual-risk.md) §3. Platform |
| R23 | Fair Housing filter now enforcing: false positives replace legitimate answers with the redirect clip | 2 | 2 | 4 | Monitor guardrail events; tune the phrase list. AI Eng |
| R24 | ~14 s opening (interim voice) raises call abandonment | 3 | 2 | 6 | Shorter script after legal review; production voice render. Product |
| R25 | Kill switch fails open while Redis is down | 1 | 4 | 4 | `AI_KILL_SWITCH=1` env override documented in the IR plan. Platform |
| R26 | Nurture SMS halted until consent capture exists (business impact, not security) | 5 | 1 | 5 | Accept until legal defines consent capture. Product + Legal |
| R27 | PV-TEL-05 not started: STIR/SHAKEN attestation unused | 2 | 2 | 4 | Accept; authorization never relies on caller ID. Backend |
