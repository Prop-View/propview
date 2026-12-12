# US legal compliance checklist (for counsel)

Version 1.0, 2026-12-11. Owner: Legal contact. Control: PV-GOV-08.

**Everything on this page is marked NEEDS LEGAL REVIEW.** Engineering has built the technical
controls listed. Whether they satisfy each law is counsel's decision, not engineering's. State law in
this area changes often: every state-specific item is *verify current status*. Rows match the
`US legal/regulatory` group in [`02-control-matrix.csv`](../security/02-control-matrix.csv).

## A. Call-time disclosures and consent

| # | Law / rule | Applies? | Technical control in place | Questions for counsel |
|---|---|---|---|---|
| A1 | State recording/interception consent: all-party states incl. CA (Penal Code 632, CIPA), FL, IL, MD, MA, MT, NH, PA, WA and others (*verify current status*) | Yes: calls are transcribed in real time by a third party (AI provider) | Deterministic opening before any AI audio: "automated assistant… this call is transcribed… ask for a person any time" (PV-DISC-01); `consent_records` row per call with script version; caller can reach a human | Is "transcribed" + continued participation sufficient consent in all-party states? Does real-time AI processing by a vendor count as "recording" or "eavesdropping" (CIPA s.631 vendor-as-third-party theories)? Is an explicit "say yes to continue" needed? Exact script wording? |
| A2 | AI disclosure: CA BOT Act (B&P 17940 et seq.), Utah AI Policy Act (as amended), other state chatbot-disclosure laws, FTC Act s.5 deception (*verify current status*) | Yes | Opening states it is automated AI; prompt rule never to deny AI status; output guardrail on denial (PV-DISC-01/02, PV-AI-04); same opening on the fallback path (PV-AI-10) | Is the wording "clear and conspicuous" enough? Any state requiring disclosure on request only vs up front? |
| A3 | Human escalation | Good practice; some state bills (*verify*) | Spoken-keyword escalation independent of the model; kill switch → human; max-duration wrap-up (PV-DISC-03/04) | Is a callback/voicemail acceptable when no human is available? |

## B. Messaging

| # | Law / rule | Applies? | Technical control | Questions |
|---|---|---|---|---|
| B1 | TCPA (47 U.S.C. 227) + FCC rules for texts; CTIA guidelines; state mini-TCPAs (FL, OK, MD, etc., *verify current status*) | Yes, for SMS | STOP/START/HELP webhook with Twilio signature check; consent ledger; nurture/marketing SMS only with a recorded marketing consent (none captured yet, so nurture is effectively off); quiet hours 08:00–21:00 recipient-local (tenant TZ fallback); transactional SMS stopped after STOP (PV-CONS-01, PV-TEL-03) | Are booking confirmation, verification code and no-show re-contact "transactional" with implied consent from the inbound call? What consent capture (wording, method) is needed to enable nurture texts? FCC one-to-one consent rule status? DNC scrubbing need for texts? |
| B2 | TCPA: AI/artificial-voice **outbound calls** (FCC 2024 declaratory ruling) | **No:** no outbound calling exists | Policy prohibits adding outbound calling without legal review | Confirm that the blind transfer to the agency's own broker does not count as an outbound call to a consumer |

## C. Privacy

| # | Law / rule | Applies? | Technical control | Questions |
|---|---|---|---|---|
| C1 | CCPA/CPRA and other comprehensive state privacy laws (VA, CO, CT, TX, OR, etc., *verify current status*) | Likely (Propview as service provider/processor; agencies as businesses depending on thresholds) | Notice reference in the opening; per-contact export/delete endpoints; retention schedule and job; vendor register; masked storage; no sale/share (PV-PRIV-06/07/08, PV-GOV-04) | Retention periods in the schedule; the service-provider contract terms; is voice→LLM processing "sensitive" data? Notice-at-collection wording for a phone call |
| C2 | Biometric privacy: IL BIPA, TX CUBI, WA RCW 19.375 | **No** as built: no voiceprints or speaker identification | Architecture: none collected; policy prohibits adding voice authentication without review | Confirm that provider-side audio processing doesn't create biometric identifiers under BIPA |
| C3 | State breach notification (all 50 states, *verify current status*) | Yes | IR plan §7; audit log; scoping data in `compliance_events`/`audit_log` | Notification templates; contractual timelines to agencies |
| C4 | COPPA | No (not directed to children) | — | Confirm |
| C5 | GLBA Safeguards Rule | Not as built (no mortgage/financial services) | — | Confirm budget ranges don't make this a "financial institution" activity |
| C6 | HIPAA | No (no PHI) | — | — |
| C7 | PCI DSS v4.0 | Out of scope by design (no card acceptance) | Agent refuses card data; PAN detection masks stored copies; residual: spoken digits reach the provider (PV-PRIV-05) | Confirm that incidental, refused card data keeps Propview out of scope |

## D. AI and housing

| # | Law / rule | Applies? | Technical control | Questions |
|---|---|---|---|---|
| D1 | Fair Housing Act (42 U.S.C. 3604), HUD guidance on AI/advertising; state fair-housing laws | Yes | FH filter enforcing by default; prompt rules (no school ratings, no neighbourhood demographics); output check; bias persona catalog; monthly FH review (PV-AI-07, PV-BIAS-01) | Adequacy of the redirect script; review cadence; record-keeping |
| D2 | Colorado AI Act (SB 24-205; effective date and amendments *verify current status*) | Possibly ("consequential decision" in housing?) | Lead scoring only prioritises follow-up and never gates access; risk register; disclosure (PV-GOV-02) | Is Propview or the agency a "deployer" of a high-risk system? Impact-assessment duty? |
| D3 | FTC Act s.5: unfair/deceptive AI claims | Yes (marketing to agencies, behavior to callers) | AI use policy; no guarantees; grounded facts | Review marketing claims (e.g. "never makes mistakes") |
| D4 | IP in generated content (NIST AI 600-1 §2.10) | Low | No generated content is published | — |

## E. Documents to finalise

- `docs/legal/PRIVACY_POLICY_DRAFT.md`: fill in the retention periods ([data-inventory-and-retention.md](data-inventory-and-retention.md)) and the subprocessors ([vendor-register.md](vendor-register.md)); describe AI transcription.
- `docs/legal/DATA_PROCESSING_AGREEMENT_DRAFT.md`: subprocessor list, purge period, breach timeline.
- `docs/legal/TERMS_OF_SERVICE_DRAFT.md`: tenant obligations from [ai-use-policy.md](ai-use-policy.md) §4.
- The opening script wording (A1/A2).
