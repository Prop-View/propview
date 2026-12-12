# Human oversight

Version 1.0, 2026-12-11. Owner: Product / Ops. Controls: PV-GOV-05, PV-DISC-03, PV-DISC-04.
Frameworks: NIST AI RMF MANAGE 2.4 / GOVERN 3.2; ISO 42001 A.9; EU-style "human in the loop"
principles applied voluntarily.

## 1. In the call

| Mechanism | Trigger | Independent of the model? |
|---|---|---|
| Caller asks for a person | Model calls `transfer_to_human_agent` | No |
| Spoken escalation keyword ("agent", "human", "representative", "real person", "operator") | Deterministic transcript match | **Yes** (PV-DISC-03) |
| Repeated prompt-injection attempts | Input guardrail threshold | **Yes** (PV-AI-03) |
| Kill switch on | Operator or owner action | **Yes** (PV-DISC-04) |
| Max duration reached | Timer | **Yes** (PV-COST-01) |
| No broker number configured | — | Call ends politely or takes a callback message; tenants are told to configure one |

## 2. After the call

| Activity | Who | Cadence | Sample |
|---|---|---|---|
| Review calls with any guardrail event (`compliance_events`) | Agency owner (dashboard) + Propview ops for SEV triage | Daily | 100% of flagged calls |
| Random call review (masked transcripts) | Propview ops | Weekly | 2% of calls or 20 calls, whichever is larger, per tenant |
| Fair Housing review | Ops + Legal contact | Monthly | All FH events + 10 random calls with neighbourhood/school questions |
| Booking-change audit | Ops | Weekly | All cancels/reschedules: verify step-up passed |
| Red-team regression | AI Eng | Every prompt/model change + monthly | Full `tests/redteam` catalog |

The review form records: disclosure heard (Y/N), any steering, any hallucinated fact, any PII
mishandled, escalation honoured, severity. Findings above SEV3 go into the incident process.

## 3. Authority

Any reviewer can set a tenant kill switch (via the owner or operator) on a suspected SEV1/2
without further approval. Only the Security lead or Product lead clears it.
