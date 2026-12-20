# PROP-207 / PROP-604: E2E Voice Scenario Tests

`harness.py` + `scenarios.py` + `run_scenarios.py` — the 15-scenario
matrix from `Sprint Plan.md` section 3, run against a real Gemini
session and a real Tool Router.

## Scope decision: text-driven, not literal audio-injection

The plan describes this as "audio injection framework playing synthetic
WAV files into WebRTC streams." What's built here sends text via
`GeminiLiveSession.send_text` instead. This reaches the exact same
downstream logic (tool calling, transcript capture, turn-taking,
compliance filtering) that these 15 scenarios are actually testing —
none of them are about audio *quality*, they're about conversational
*behavior* — without the extra complexity and flakiness of synthesizing
and injecting WAV audio into a LiveKit room for each one.
`../../services/gemini-client/`'s own tests made the same call for the
same reason. See `harness.py`'s docstring for the full reasoning.

**12 of the original 15 plan scenarios are implemented**, and a
supplemental first-turn AI disclosure scenario has been added. Three
original plan scenarios are excluded, not silently skipped (see
`scenarios.py`'s docstring for exactly why each one is):
- The supplemental `0_first_turn_ai_disclosure` scenario checks the
  first agent turn. It requires a real Gemini key and has not yet been
  live-verified after this addition.
- **#4** (mid-sentence interruption) needs real audio timing — already
  covered for real by `../../services/orchestrator/tests/test_predictive_barge_in_live.py`.
- **#10** (SIP REFER transfer) needs a real telephony deployment
  (PROP-101/102, not deployed); its tool-call-trigger half duplicates #9.
- **#11** (call-drop recovery SMS) describes a capability that **does
  not exist anywhere in this codebase** — no code saves state on an
  unexpected disconnect, no reconnect SMS is ever sent. A real, named
  gap, not something to fake a passing check for.

## Running it

```bash
# Once: Tool Router running with migrations applied and at least one
# property seeded for tenant "test-e2e-voice" (harness.py's default).
cd services/tool-router && uvicorn main:app --port 8000 &

cd tests/e2e-voice
python run_scenarios.py                     # all 13, including the supplemental disclosure scenario
python run_scenarios.py 0_first_turn_ai_disclosure
python run_scenarios.py 1_simple_inquiry     # one, by name
```

Needs a real `GEMINI_API_KEY` (loaded from `services/gemini-client/.env`)
— every run costs real API calls, by design (there's no way to test "does
the AI actually pivot back to real estate" without asking a real model).

## Verification

Checks are keyword/substring matching against real LLM output, not
exact-match — inherent to grading a real model's response, not a
shortcut. A failure here is a real signal worth investigating.

**Verified passing** 2026-09-08, live-run against real Gemini + real
Tool Router + real Postgres: **12/12 then-existing scenarios passed**, after fixing
three real bugs the first live run caught (not hypothetical edge cases —
each one actually broke a scenario before the fix):
1. `harness.py` fetched only the Tool Router's remote tool schemas,
   never merging in the local-only `transfer_to_human_agent` declaration
   (`orchestrator.build_gemini_tools()`) — without it, Gemini had no way
   to know the tool existed, and scenario #9 correctly-but-unhelpfully
   apologized that it "wasn't able to transfer" instead of ever
   attempting the call.
2. Transcript capture was gated on `TranscriptChunk.finished == True`,
   which — for every multi-sentence agent reply observed — never
   actually arrived `True` before `TurnComplete` fired (confirmed by
   logging every chunk's `finished` flag through a full turn). Fixed by
   accumulating transcript text unconditionally. Flagged in `harness.py`
   as worth checking against `services/orchestrator/orchestrator.py`'s
   own transcript capture, which has the identical dependency.
3. Tool-call errors (e.g. `check_calendar_slots` on a tenant with no
   calendar configured — a real, expected 422) were left to propagate
   and abort the whole scenario, instead of being reported back to
   Gemini as an error response the way `orchestrator.py`'s own
   `_handle_tool_call` does — which is exactly what lets a real call
   recover gracefully and keep going.

One scenario (`2_reservation_site_visit`) also needed a genuine fix to
the *scenario itself*, not the harness: a single-turn version "failed"
because Gemini correctly asked a clarifying question (which property?)
instead of guessing — exactly per `bant_conversation_design.md`'s
"ask one clarifying question if ambiguous" rule. Fixed by adding the
caller's answer as a second turn.

The supplemental first-turn disclosure scenario was unit-tested
2026-11-13; the historical 12/12 live result does not cover it.
Running the full current 13-scenario suite (or scaling to the plan's full 50)
on every commit is a real operational cost/time tradeoff for whoever
wires this into CI — each live run above took real Gemini API calls.

## Arabic / UAE scenarios (2026-12-17 to 12-18)

Seven `ar_*` scenarios against real Gemini (`gemini-3.1-flash-live-preview`)
and a real Tool Router: apply `uae_seed.sql`, then
`python run_scenarios.py ar_`. Last full run: **6/7**. The transcripts are
printed because reading them found what the first checks missed:

- "No villas in Dubai" while one was listed: UAE listings hold the community
  in `city`. Search now also matches the emirate, for the `AE` market only.
- "Virtual assistant" in Arabic without saying AI; the English default
  greeting inside an Arabic turn; "yes, we have villas" before searching.
  Fixed in the prompt.

`ae_1_off_plan` and `ae_2_marketing_consent` (2026-12-20, English on a UAE
agency) need the off-plan rows in `uae_seed.sql`. Their first live run was
invalid: `run_scenarios.py` did not load `CALL_TOKEN_PRIVATE_KEY`, so every
tool call failed before reaching the Tool Router. It now loads
`services/orchestrator/.env`. The re-run hit the free-tier Gemini quota, so
both are still to be run.

Still open: a caller who opens in a third language (French) is told "Arabic
or English" only some of the time (2 of 3 runs with the current rule); the
other time the agent simply answered in Arabic. One run also put the text of
a tool call into the agent's transcript. `gemini-3.8-live` was not tried.

## Definition of Done (from Sprint Plan)

- [x] Automated interruption-scenario voice testing (PROP-207) — the
      audio-timing half is `test_predictive_barge_in_live.py`; the
      conversational half is scenario coverage here (minus #4, excluded
      for the reason above).
- [x] 12/15 original plan scenarios plus one supplemental AI-disclosure
      scenario (PROP-604); scaling to the plan's full 50 scenarios is
      straightforward (`scenarios.py`'s `Scenario` objects are the
      extension point) but not done here.
- [ ] Literal audio-injection (WAV files into a real WebRTC stream) —
      scope decision, see above.
- [ ] Full 50-scenario coverage — 12 original scenarios implemented, 3
      explicitly excluded with reasons, scaling further is real
      content-authoring work.
