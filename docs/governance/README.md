# Propview AI governance pack (Phase 4)

Owner: Security lead (interim: engineering lead). Created 2026-12-11. Review: every release that
changes the model, prompt, tools, vendors or data flows, and at least quarterly.

This pack is the governance layer over the technical work recorded in
[`docs/security/CYBERSECURITY.md`](../security/CYBERSECURITY.md). Each document names the control IDs
(PV-*) from [`02-control-matrix.csv`](../security/02-control-matrix.csv) it satisfies.

**Nothing here is legal advice or legal sign-off.** Items marked **NEEDS LEGAL REVIEW** require
counsel. State-law items are marked *verify current status*.

| Document | Purpose | Controls | Frameworks |
|---|---|---|---|
| [ai-use-policy.md](ai-use-policy.md) | What the AI agent may and may not do | PV-GOV-01, PV-AI-06, PV-DISC-02 | NIST AI RMF GOVERN 1; ISO 42001 5.2, A.2 |
| [model-card.md](model-card.md) | The models used, limits, evaluation | PV-GOV-01 | NIST AI RMF MAP 2-3; ISO 42001 A.6 |
| [system-card.md](system-card.md) | End-to-end system behavior, safeguards, failure modes | PV-GOV-01 | NIST AI RMF MAP/MEASURE; AI 600-1 |
| [ai-bom.md](ai-bom.md) | AI bill of materials | PV-GOV-01, PV-SC-02 | ISO 42001 A.4; OWASP LLM03 |
| [data-inventory-and-retention.md](data-inventory-and-retention.md) | Data classes, locations, retention, deletion | PV-PRIV-06, PV-PRIV-07 | ISO 27001 A.5.12/A.8.10; SOC 2 C1/P4; CCPA |
| [risk-register.md](risk-register.md) | Living risk register | PV-GOV-02 | NIST AI RMF MANAGE; ISO 42001 6.1, 8.2 |
| [incident-response-plan.md](incident-response-plan.md) | Severities, AI playbooks, kill switch, key rotation | PV-GOV-03, PV-DISC-04 | NIST CSF RS/RC; 800-53 IR; ISO 27001 A.5.24-28 |
| [vendor-register.md](vendor-register.md) | Third parties, data shared, DPA status | PV-GOV-04, PV-PRIV-04 | ISO 27001 A.5.19-23; SOC 2 CC9.2 |
| [human-oversight.md](human-oversight.md) | Review sampling, escalation, override | PV-GOV-05, PV-DISC-03 | NIST AI RMF MANAGE 2; ISO 42001 A.9 |
| [change-management.md](change-management.md) | Prompt/model/tool change control | PV-GOV-06, PV-AI-09 | ISO 27001 A.8.32; SOC 2 CC8.1 |
| [compliance-checklist.md](compliance-checklist.md) | US legal items grouped for counsel | PV-GOV-08 | US federal/state law |
| [roles-and-training.md](roles-and-training.md) | Owners, RACI, training record | PV-GOV-09 | ISO 42001 5.3, 7.2; NIST AI RMF GOVERN 2 |
| [../../SECURITY.md](../../SECURITY.md) | Vulnerability disclosure | PV-GOV-07 | ISO 27001 A.5.24; CSF RS.AN |
