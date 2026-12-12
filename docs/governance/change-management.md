# Change management for prompts, models, tools and guardrails

Version 1.0, 2026-12-11. Owner: AI Eng. Controls: PV-GOV-06, PV-AI-09, PV-SC-01.
Frameworks: ISO 27001 A.8.32; SOC 2 CC8.1; NIST AI RMF MANAGE 1.3; OWASP LLM Top 10 (LLM03/LLM05).

## 1. Change classes

| Class | Examples | Requirements |
|---|---|---|
| **AI-critical** | System prompt text; `GEMINI_LIVE_MODEL`; voice; fallback models; tool schemas or new tools; guardrail patterns; opening script; Fair Housing list | PR + 2 approvals (one AI Eng, one Security/Product); CI green incl. `tests/redteam` and prompt tests; live red-team catalog run with a real key **before production**; model-card changelog; bump `OPENING_SCRIPT_VERSION` if the opening changes |
| Security-relevant | Auth, RLS/migrations, secrets, infra/IAM, Tool Router gating | PR + 1 security-aware reviewer; CI security jobs green (gitleaks, Semgrep, pip-audit, npm audit, Trivy, Checkov) |
| Standard | Everything else | PR + 1 approval; CI green |

## 2. Gates in CI

Lint (ruff, eslint) · service test suites against real Postgres/Redis · `tests/redteam` deterministic
suite · gitleaks · Semgrep · pip-audit · npm audit · Trivy (fails on CRITICAL) · Checkov ·
`terraform validate` · CycloneDX SBOM artifact. Recommended: protect `main` with required status
checks and CODEOWNERS for `services/prompts/`, `services/compliance/`, `services/tool-router/tools/`,
`db/migrations/`, `infra/`.

## 3. Rollout

AI-critical changes go to one pilot tenant first (per-tenant model/prompt config where available),
with 48 h of guardrail-event monitoring before general rollout. Rollback = revert the PR, plus the
tenant kill switch if behavior is harmful.

## 4. Records

The PR is the change record. AI-critical PRs link the red-team run output and update
[model-card.md](../governance/model-card.md) / [ai-bom.md](ai-bom.md).
