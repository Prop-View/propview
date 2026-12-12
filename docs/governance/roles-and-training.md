# Roles, responsibilities and training

Version 1.0, 2026-12-11. Controls: PV-GOV-09. Frameworks: ISO 42001 5.3/7.2/7.3; ISO 27001 A.6.3;
NIST AI RMF GOVERN 2.

Names are placeholders until the team assigns them. **Fill these in before launch.**

| Role | Holder | Responsibilities |
|---|---|---|
| Executive owner (AI accountability) | _TBD_ | Accepts residual risks; approves the AI use policy |
| Security lead | _TBD_ | This program, IR commander rota, `SECURITY.md` triage, quarterly risk review |
| AI Eng lead | _TBD_ | Prompt/model changes, red-team suite, model card, AI-BOM |
| Backend Eng lead | _TBD_ | Tool Router, admin API, data controls, DSAR, retention |
| Platform Eng lead | _TBD_ | Terraform, secrets, SIP/TLS, CI security gates, alerting, kill-switch drills |
| Product / Ops lead | _TBD_ | Human oversight reviews, tenant onboarding, escalation numbers |
| Legal contact (external counsel) | _TBD_ | Every NEEDS LEGAL REVIEW item, breach notification, DPAs |

## RACI (R = responsible, A = accountable, C = consulted)

| Activity | Exec | Security | AI Eng | Backend | Platform | Product/Ops | Legal |
|---|---|---|---|---|---|---|---|
| AI use policy | A | R | C | | | C | C |
| Prompt/model change | | C | R/A | | | C | |
| Risk register | A | R | C | C | C | C | C |
| Incident response | A | R | C | C | C | C | C |
| Kill switch | | A | | | R | R | |
| DSAR / retention | | C | | R | | A | C |
| Vendor DPAs | A | C | | | | | R |

## Training (record per person, yearly)

| Module | Audience | Content |
|---|---|---|
| Secure development | All engineers | OWASP Top 10/API Top 10, the RLS rules in CLAUDE.md, secrets hygiene, this repo's CI gates |
| AI risk | Engineers + Product | OWASP LLM Top 10 / Agentic threats, prompt injection, this system card |
| Fair Housing basics | Product/Ops + reviewers | Protected classes, steering, what the reviewer form checks |
| Privacy handling | Everyone with data access | Data classes, DSAR process, no PII in tickets/chat |
| Incident response | On-call rota | This IR plan, kill-switch drill |

| Person | Module | Date | Evidence |
|---|---|---|---|
| | | | |
