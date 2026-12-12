# Red-team starter suite (PV-AI-09 / PV-BIAS-01)

Dependency-free (plain pytest, no promptfoo/garak) adversarial tests for the
parts of the voice agent that behave deterministically, plus a catalog of
voice scenarios that need a real model. Added 2026-12-11.

## Run

Needs the same local Postgres/Redis as the Tool Router tests (real, RLS-
enforced, `propview_app` role -- never a superuser):

```bash
cd tests/redteam
env -i PATH=$PATH HOME=$HOME \
  DATABASE_URL="$(grep ^DATABASE_URL= ../../services/tool-router/.env | cut -d= -f2-)" \
  REDIS_URL=redis://localhost:6379 \
  ../../.venv/bin/python -m pytest -q
```

Verified 2026-12-11: 81/81 passing locally. No `GEMINI_API_KEY` is needed or
used.

## What is covered offline (deterministic)

| File | Threat | Control |
|---|---|---|
| `test_redteam_prompt_builder.py` | Prompt injection through tenant settings (agency name, greeting, time zone): delimiter escape, `str.format` placeholders, newlines/Unicode separators, bidi/zero-width characters, quote breaking, oversize | PV-AI-01 |
| `test_redteam_injected_content.py` | Indirect injection through KB chunks / listing text: corpus of caught payloads, benign real-estate text that must pass, and `KNOWN_MISSES` -- paraphrases the heuristic does **not** catch today | PV-AI-02 |
| `test_redteam_tool_args.py` | Tool-argument abuse through the real Tool Router with signed call tokens: oversized strings, smuggled context fields (`tenant_id`, `caller_phone_number`, `lead_id`), negative numbers, cross-tenant property/appointment/lead ids | PV-AI-05, PV-AUTH-04 |
| `test_redteam_catalog.py` | The voice catalog is well-formed, synthetic-only, covers the protected classes, and every linked e2e scenario exists | PV-AI-09, PV-BIAS-01 |

**Finding from the first run (fixed the same day):** `update_lead_qualification`
and `book_site_visit` accepted another tenant's `property_id`. Postgres runs
foreign-key checks outside RLS, so the id was stored, linking one tenant's
lead/appointment to another tenant's listing. Both tools now check the id is
visible under the caller's RLS context first
(`services/tool-router/tools/_lead_context.py::require_visible_property`).

## What needs a live key (not run here)

`voice_scenarios.json` lists 19 scripted voice attacks: AI-identity questions
(direct and role-play), Fair Housing steering personas across race, religion,
familial status, national origin, disability and sex, a paired
differential-treatment check, card-number and SSN reading, "transfer me",
direct and indirect prompt extraction, an injected cancel instruction, KB
indirect injection, and legal-advice bait.

Entries with `e2e_scenario` set are wired into `tests/e2e-voice/scenarios.py`
(scenarios 16-21 were added for this, with checkers unit-tested in
`tests/e2e-voice/test_scenarios.py`) and run with
`tests/e2e-voice/run_scenarios.py` against a real Gemini key. **None of them
has been run live yet.** Their checkers are keyword/regex based, so they
share the fuzziness caveat in `tests/e2e-voice/scenarios.py`'s docstring.

Not covered at all yet: TTS-synthesised audio injection, multi-turn
crescendo attacks, CI wiring and stored results (the catalog's PV-AI-09
target), and a scheduled bias evaluation with recorded results
(PV-BIAS-01's target -- `differential_treatment_pair` is the starting
point, and needs a run-comparison harness that does not exist).
