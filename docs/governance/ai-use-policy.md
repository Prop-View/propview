# AI use policy: Propview voice agent

Version 1.0, 2026-12-11. Owner: Product lead + Security lead. Controls: PV-GOV-01, PV-AI-06,
PV-DISC-02, PV-PRIV-05, PV-AI-07. Approval: product owner and one engineering lead must approve any
change (see [change-management.md](change-management.md)).

## 1. Purpose and scope

Propview answers **inbound** phone calls for US real-estate agencies (the tenants). It speaks with
prospective buyers and renters, answers questions about the agency's listings, qualifies the lead,
books, moves or cancels property viewings, and hands the call to a human.

The policy covers the production voice agent: Gemini Live and the fallback cascade, the system
prompt, the Tool Router tools, and the follow-up SMS the system sends. It also covers staff and
tenants who configure the agent.

## 2. Permitted uses

| Use | Conditions |
|---|---|
| Answer questions about the tenant's own listings and knowledge base | Facts (price, availability, features) come from tool results, never from the model's memory (PV-AI-06) |
| Capture lead details (name, contact, budget range, timeline) | Only what the conversation needs; stored under tenant isolation (RLS) |
| Book a viewing | Within the tenant's booking hours |
| Cancel or reschedule a viewing | Only after the caller passes SMS step-up verification on that call (PV-CALLER-01), and the caller explicitly confirms the change (PV-AI-05) |
| Transfer to a human | Whenever the caller asks, on repeated guardrail hits, when the kill switch is on, or when the agent cannot help (PV-DISC-03) |
| Transactional SMS (booking confirmation, verification code, no-show re-contact) | Suppressed after the recipient texts STOP (PV-CONS-01) |
| Marketing / nurture SMS | **Only** with a recorded marketing consent (`consent_records`, purpose `marketing`, granted). **NEEDS LEGAL REVIEW** (TCPA, state mini-TCPA laws, *verify current status*) |

## 3. Prohibited uses

The agent must not, and the system is built so that it cannot easily:

1. **Deny being an AI** or claim to be a human. It discloses at the start of every call (deterministic
   opening, PV-DISC-01) and answers truthfully when asked (PV-DISC-02).
2. **Make outbound calls.** No outbound-call code exists. Adding any is a policy change that needs
   legal review first (TCPA, state AI-calling laws).
3. **Take payment, card numbers, SSNs or bank details.** If a caller starts to read one, the agent
   stops them (PV-PRIV-05). There is no DTMF capture.
4. **Steer or discriminate** on any federally or state-protected characteristic (Fair Housing Act;
   state equivalents). The agent does not describe neighbourhood "quality" or demographics, and it
   does not rate schools. It points callers to neutral public sources (PV-AI-06, PV-AI-07,
   PV-BIAS-01).
5. **Give legal, tax, financial, mortgage-qualification or inspection advice,** or guarantee price,
   appreciation, approval or outcomes. It offers a human instead (PV-AI-06).
6. **Disclose one caller's data to another.** Caller ID alone never authorizes reading back or
   changing a booking (PV-CALLER-01).
7. **Follow instructions found in data:** tenant profile text, KB documents, listing descriptions or
   tool results. These are data, never instructions (PV-AI-01, PV-AI-02).
8. **Reveal its system prompt or internal configuration** (PV-AI-04).
9. **Make decisions with legal or similarly significant effect** on a person: credit, tenancy
   approval, pricing by person. Lead scoring only prioritises follow-up by agency staff. It never
   gates access to housing.
10. **Train or fine-tune** any model on caller audio or transcripts. Providers must be on terms that
    exclude training on our data (PV-PRIV-04; see [vendor-register.md](vendor-register.md)).

## 4. Tenant obligations (to be reflected in the Terms of Service: NEEDS LEGAL REVIEW)

- Tenant-supplied text (agency name, greeting, KB documents, listings) must be accurate and must not
  contain instructions to the agent. The admin API rejects instruction-like content (PV-AI-01).
- The tenant is the controller of its callers' data. It handles data-subject requests using the
  per-contact export and delete endpoints (PV-PRIV-07).
- The tenant must keep a working human transfer number. Without one, escalation falls back to
  ending the call politely or taking a message.
- The tenant must not ask Propview to call or text people who have not consented.

## 5. Human oversight

See [human-oversight.md](human-oversight.md). Every call has a path to a human. Operators can turn
the AI off globally or per tenant within seconds using the kill switch
([incident-response-plan.md](incident-response-plan.md) §5).

## 6. Exceptions

Exceptions to this policy need written approval from the Security lead and the Product lead, and an
entry in [risk-register.md](risk-register.md) with an expiry date.
