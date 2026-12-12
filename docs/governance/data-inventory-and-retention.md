# Data inventory and retention schedule

Version 1.0, 2026-12-11. Owner: Backend Eng + Legal. Controls: PV-PRIV-06, PV-PRIV-07, PV-PRIV-02,
PV-PRIV-03. Source of the inventory: [`00-architecture.md` §3](../security/00-architecture.md).
The retention periods below are **proposed defaults: NEEDS LEGAL REVIEW** (CCPA/CPRA requires
disclosing retention per category; state laws vary, *verify current status*).

## 1. Schedule

| Data class | Store | Masked? | Proposed retention | Enforced by |
|---|---|---|---|---|
| Caller audio | Not stored (streamed to provider) | n/a | 0 (not retained by Propview). Provider retention per [vendor-register.md](vendor-register.md) | Architecture |
| Live transcript context | Redis `call_context:{call}` | Yes (masked before write) | Deleted at call end; 4 h TTL as a backstop | Orchestrator (PV-PRIV-03) |
| Caller verification state | Redis `caller_verify:*` | Code stored as salted hash | 10 min (code), 4 h (verified flag), 1 h (send counters) | Redis TTL |
| Kill-switch flags | Redis `propview:killswitch:*` | n/a | Until cleared by operator | Admin API |
| Conversation turns, tool invocations, interactions | Postgres | Yes (Presidio) | Tenant `retention_days`; default proposal 90 days | `services/data-retention/retention_scan.py`, daily schedule |
| Compliance / guardrail events | Postgres `compliance_events` | Yes | 1 year (evidence of Fair Housing controls) | Retention job |
| Call analytics | Postgres | No PII by design | 2 years | Retention job |
| Contacts, leads, appointments | Postgres | Structured PII (intended); free-text notes masked | Life of the tenant relationship, or until deleted by DSAR | Tenant; DSAR endpoints (PV-PRIV-07) |
| Consent records | Postgres `consent_records` | Phone stored only via contact link | Life of the contact + 5 years (proof of consent and opt-out; TCPA claims) **NEEDS LEGAL REVIEW** | Retention job excludes it, deliberately |
| Audit log | Postgres `audit_log` | Actor identifiers only | 1 year minimum; survives tenant deletion (PV-LOG-01) | Append-only grants |
| Agency accounts, sessions, tokens | Postgres | Hashes only for secrets | Sessions: 8 h absolute / 30 min idle; tokens single use | Admin API |
| KB documents and embeddings | Postgres | Transcript-type uploads masked | Until the tenant deletes them | Tenant |
| Backups (Cloud SQL PITR) | GCP | as source | 7 days PITR; deleted data persists in backups until they age out | Terraform (documented in privacy notice) |
| Logs (stdout to Cloud Logging) | GCP | PII-redacted (PV-PRIV-01) | 30 days default bucket | GCP config |

## 2. Deletion paths

- **Per data subject (DSAR):** the tenant owner calls the per-contact export/delete endpoints
  (re-authentication required; audited). Propview acts as **processor**; the agency, as controller,
  verifies the requester. **NEEDS LEGAL REVIEW** (CCPA 45-day response window; state laws).
- **Per tenant:** whole-tenant export/delete endpoints (pre-existing). Audit rows are kept.
- **Opt-out:** inbound SMS STOP is recorded in `consent_records` and suppresses all non-required SMS.

## 3. What is never collected

PHI, voiceprints or biometric templates, children's data (not targeted), card data (the agent
refuses it; any spoken digits are masked in stored copies).
