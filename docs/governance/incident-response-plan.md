# Incident response plan

Version 1.0, 2026-12-11. Owner: Security lead (incident commander rota in
[roles-and-training.md](roles-and-training.md)). Controls: PV-GOV-03, PV-DISC-04, PV-LOG-02.
Frameworks: NIST CSF 2.0 RS/RC, NIST 800-61r3, 800-53 IR family, ISO 27001 A.5.24–A.5.28.

## 1. Severities

| Sev | Definition | Examples | Response target |
|---|---|---|---|
| SEV1 | Active harm to callers or cross-tenant data exposure; legal-notification risk | Cross-tenant data leak; the agent steering or discriminating at scale; credentials leaked; mass PII exposure | Kill switch within 15 min; IC paged 24×7 |
| SEV2 | Contained harm or a control failure with likely harm | A single caller's data disclosed to another; the agent denying it is an AI; prompt leak; SMS sent without consent; toll-fraud spike | Mitigate within 4 h |
| SEV3 | Control degraded, no known harm | Guardrail false-negative found in review; fallback engaged for a long time; alert delivery broken | Next business day |
| SEV4 | Hygiene | Dependency CVE without exploit path | Normal backlog |

## 2. Roles

Incident Commander (IC), Tech lead, Comms lead, Legal contact. For a small team one person may hold
several roles, but the IC never also does hands-on fixing in a SEV1.

## 3. Lifecycle

1. **Detect:** alerts (`infra/observability/alerts.yml`), guardrail events in `compliance_events`,
   tenant or caller reports, `SECURITY.md` reports, sampled call review.
2. **Triage:** assign a severity, open an incident record (doc + channel), start a timeline.
3. **Contain:** for any AI-behavior SEV1/2, **turn on the kill switch first** (§5) and diagnose
   afterwards. Revoke or rotate credentials (§6).
4. **Eradicate and recover:** fix, add a regression test (red-team case for AI issues), clear the
   kill switch, watch the guardrail-event rate for 24 h.
5. **Notify:** see §7.
6. **Post-incident review** within 5 business days, blameless. Update
   [risk-register.md](risk-register.md), the threat model, and this plan.

## 4. AI-specific playbooks

| Scenario | Containment | Evidence | Follow-up |
|---|---|---|---|
| Agent denies being an AI / skips the disclosure | Kill switch (tenant or global) | `consent_records` for the call (missing row = opening didn't play), transcripts, output-guardrail events | Check the opening clip and `OPENING_SCRIPT_VERSION`; add a red-team case |
| Fair Housing steering or discriminatory statement | Kill switch for the tenant; set `FAIR_HOUSING_ENFORCE=true` if it was overridden | `compliance_events`, masked turns | Legal review (HUD exposure); update phrase list and recall test; PV-BIAS-01 run |
| Prompt injection succeeded (prompt leak, off-policy action) | Kill switch; inspect tool invocations for side effects | `tool_invocations`, guardrail events | Add the payload to `tests/redteam/`; tighten tool gating |
| Unauthorised booking change (caller impersonation) | Restore the appointment; notify the affected contact via the agency | Verification Redis state is gone after TTL, so use `tool_invocations` and logs | Review step-up limits |
| Tenant KB / profile poisoning | Disable the tenant AI; remove the KB doc | KB rows, `audit_log` | Review account security (MFA) |
| Cost runaway / toll fraud | Global or tenant kill switch; Twilio account suspend if needed | Call analytics, Twilio usage | Tighten `MAX_CALL_SECONDS`, SIP allowlist |
| Model provider outage | Fallback cascade engages automatically; if degraded, tenant kill switch → human transfer | Fallback metrics | Status page check |
| Provider data incident (Google/Deepgram/OpenAI/Cartesia) | Consider disabling the fallback provider; switch keys | Vendor notice | Legal: our notification duties |

## 5. Kill switch runbook (PV-DISC-04)

**What it does:** when on, new calls hear a short fixed notice and are transferred to the agency's
human number (or end politely if none is configured). Calls already in progress are checked every
~5 seconds and handed over the same way.

**Where it lives:** Redis keys `propview:killswitch:global` and `propview:killswitch:tenant:{tenant_id}`.
Presence of a key means the AI is off. The value is JSON `{"reason", "set_by", "set_at"}`. An
environment override `AI_KILL_SWITCH=1` on the workers turns it off globally with no Redis
dependency (needs a restart or redeploy).

**How to use it:**

- *Operator, global:* `PUT /admin/platform/kill-switch` with body `{"reason": "<one line>"}` and the
  platform operator token; `DELETE` the same path to clear it; `GET` for status.
- *Operator, one tenant:* `PUT|DELETE|GET /admin/platform/tenants/{tenant_id}/kill-switch`.
- *Tenant owner, own tenant:* `PUT|DELETE|GET /admin/tenants/{tenant_id}/kill-switch` with the
  owner's session. Recent re-authentication is required (`POST /auth/{tenant}/reauthenticate`). An
  owner can't clear a switch the platform set (409).
- *Redis down or the API unavailable:* set `AI_KILL_SWITCH=1` on the worker instance template and
  roll the MIG; or, as a last resort, `redis-cli SET propview:killswitch:global '{"reason":"…","set_by":"<name>","set_at":"<iso>"}'`.

**Fail mode:** if Redis can't be reached at check time, calls proceed (availability first) and the
worker logs an error. Use the env override when Redis itself is the problem.

**Every change is written to `audit_log`.** Clearing the switch: same endpoint (DELETE), then watch
guardrail events for 1 hour.

## 6. Credential rotation runbook

| Secret | Rotation | Notes |
|---|---|---|
| `CALL_TOKEN_PRIVATE_KEY` / `CALL_TOKEN_PUBLIC_KEY` (Ed25519 pair) | Generate with `scripts/generate_call_token_keypair.py`. Put the new **public** key in tool-router and the new **private** key in the workers, then roll both. Tokens live 60 s, so expect up to 60 s of 401s during the switchover. | A zero-downtime rotation needs multi-key verification support (not built; residual) |
| `INTERNAL_SERVICE_TOKEN` | New value in Secret Manager for both orchestrator and tool-router; roll together | Brief 401s during the roll |
| `ENCRYPTION_KEY` (MultiFernet) | Prepend the new key, run `services/admin-api/rotate_encryption_key.py`, then drop the old key | Must match admin-api and tool-router |
| `PLATFORM_OPERATOR_TOKEN` | Replace in Secret Manager; admin-api only | — |
| `DRAIN_TOKEN` | Replace in Secret Manager; roll workers | — |
| Twilio auth token / API key, SIP digest password | Rotate in the Twilio console, update Secret Manager, re-run the SIP routing setup | Webhook signature validation uses the auth token |
| Gemini / Deepgram / OpenAI / Cartesia keys | Rotate in the provider console, update Secret Manager, roll workers | — |
| Agency API keys / sessions | Tenant self-service rotation; sessions revoked on password reset | — |

## 7. Notification (NEEDS LEGAL REVIEW)

US state breach-notification laws (all 50 states, *verify current status*), tenant contractual
duties (DPA: notify the controller without undue delay), and FTC Act / FTC Safeguards
considerations. The Legal contact decides. Engineering supplies the scope: which tenants, data
classes, time window. Template letters to be prepared by counsel.

## 8. Testing

A tabletop exercise each quarter (rotate scenarios from §4). A kill-switch drill each month in
staging: set it, place a test call, confirm the notice and transfer, clear it.
