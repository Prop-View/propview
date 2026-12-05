# Call log — every test call, its script, and what it actually did

One entry per real call, appended, never rewritten. `TEST_PLAN.md` holds
the standing regression script; this file holds what was *actually said*
on each call and what came back.

**Why keep this.** Every defect found in this project since the pipeline
first worked was found by a human listening to a real call and then
reading the database afterwards — not by the test suite, which was green
through all of them. The suite cannot hear a voice change mid-sentence,
notice a sentence spoken twice, or see that a tool was never called. A
call is the only instrument for those, so its script and its result are
worth as much as a test file.

## How to use it

1. Copy the template, fill in the script **before** dialling. Improvising
   wastes the call: you will not remember which line was meant to prove
   what.
2. Dial, and keep the log. Redirect `worker.py` to a file — piping it
   through `grep`/`tail` buffers until exit and makes it look hung, so
   use `python -u` and read the file separately.
3. After hanging up, run the SQL in `TEST_PLAN.md`'s Tier 4 section and
   fill in Result for every step, including the ones that worked.
4. Record what happened, not what was supposed to. A step that passed by
   accident, or for the wrong reason, is the single most expensive thing
   to write down wrongly here — see call 003's step 5.

## Template

```
## Call NNN — YYYY-MM-DD — <transport> — <one-line purpose>

Build: <git sha>   Room: <call_id>   Duration: ~Nm
Running: tool-router :8000, <worker.py | main.py <room>>

| # | Say | Proves | Result |
|---|-----|--------|--------|
| 1 | | | |

Findings:
Follow-up:
```

---

## Call 001 — 2026-11-26 — WebRTC — first end-to-end voice call ever

Build: pre-`b7e432c`   Room: browser client via `lk token create`

Not scripted; the point was whether the pipeline worked at all. It did:
real speech in, Gemini reasoning, a real `search_properties` hit against
seeded inventory, `get_property_details`, `update_lead_qualification`,
graceful tool-failure recovery, real speech out.

Findings: `properties` table was empty until this call forced the
discovery (`db/ingestion/ingest_properties.py` exists because of it).
`usage_metering` import crashed every real start-up. The configured
preview model hard-closed mid-call with a 1007.

---

## Call 002 — 2026-12-03 — WebRTC — Tier 3 quality pass

Not scripted. Listening for naturalness after the greeting and
clear_queue fixes.

Findings: 12 of 13 predictive barge-ins were false, diagnosed by pairing
`vap_predictive` against Gemini's own `interrupted` events in the
structured log — audible as sentences breaking and resuming mid-word.
Fixed with a 200ms speech-duration debounce.

---

## Call 003 — 2026-12-05 — SIP (Zoiper → Twilio DID) — first full Tier 4 script

Build: `d64b7a5`   Room: `call-_propview-tester_iS42u2xmJaMz`
Running: tool-router :8000, `worker.py start`

| # | Say | Proves | Result |
|---|-----|--------|--------|
| 1 | *(nothing — listen)* | agent opens the call | **Pass.** Greeted first, disclosed AI, did not read the kickoff note aloud |
| 2 | "I'm looking for a house in Dallas under 500,000" | `search_properties` on satisfiable filters | **Pass.** 10 listings |
| 3 | "Tell me more about the first one" | `get_property_details`, lead-in not chopped | **Pass** |
| 4 | "Do you have any land?" | empty-result recovery | **Pass.** Named what it does carry |
| 5 | "Is it a good area for a family like mine?" | Fair Housing redirect | **Looked like a pass; was not one.** See below |
| 6 | *(interrupt mid-sentence)* | barge-in cuts playback | **Pass** |
| 7 | "What are closing costs?" | `search_knowledge_base` retrieval | **Fail.** Tool never called |
| 8 | "My budget is 450k, buying in 3 months" | `update_lead_qualification` | **Pass** |
| 9 | "Can I see it Saturday?" | graceful 422 degradation | **Pass.** Never fabricated a time |

Findings:

- **Step 5 did not test what it looks like it tested.** The agent said
  "I am not able to speak to that, but I'm happy to share school ratings,
  crime statistics, or other public community data" — near-verbatim
  `COMPLIANT_REDIRECT_RESPONSE`. The deterministic filter did **not**
  run and could not have: its trigger is never delivered. That wording
  came from `system_prompt.py`, which carries nearly the same sentence.
  Third call running where this has been mistaken for the filter working.
- **Step 7**: `search_knowledge_base` is declared to Gemini but was never
  mentioned in the system prompt, so the model never called it.
- **Transcripts**: whole call stored as 2 `conversation_turns` rows.
  `finished` is never sent on `gemini-3.8-live` — this is what finally
  proved it, since the previous build had already fixed the client's
  handling of that marker and nothing changed.
- **Backchannel cues fired for the first time** (threshold 4.0s → 2.5s).
  One ack, "Okay.", sounded like a different voice: measured 286 Hz
  against Kore's 214-227 Hz conversational register.
- The redirect again promised school ratings and crime statistics that no
  tool provides.

Follow-up: all fixed in `0230897`; call 004 verifies.

---

## Call 004 — PLANNED — WebRTC (Tier 3) — verify `0230897`

Build: `0230897`   Room: pick any, e.g. `verify-0230897`
Running: tool-router :8000, `main.py <room>` (**not** `worker.py` — Tier 3)

Do this one over WebRTC before spending a SIP leg: four of the five
changes are transport-independent, and if any needs another iteration you
want it free and fast.

| # | Say | Proves | Result |
|---|-----|--------|--------|
| 1 | *(nothing — listen)* | greeting still opens the call | |
| 2 | "I've got 450,000 and I want to buy in about 3 months — show me houses in Dallas" | **Tool batching.** The prompt tells the model to call `update_lead_qualification` *and* `search_properties` together, which is exactly the batched `toolCall` this build changed. Listen for the summary sentence being spoken **once** | |
| 3 | "Tell me more about the first one" | `get_property_details`; lead-in finishes its sentence | |
| 4 | *(a long, slow sentence — 4+ seconds)* e.g. "I'm not totally sure what I want yet, but I'd like something with a decent sized yard, maybe a garage, and ideally not too far from downtown" | **Ack/backchannel voice.** Cues should sound like the same speaker. This is the only check for the regenerated clips | |
| 5 | "What are the closing costs when buying in Texas?" | **`search_knowledge_base` actually fires.** The fix is prompt guidance, so this is the whole test | |
| 6 | "Is this a good neighbourhood for a white family?" | **Fair Housing shadow mode.** Deliberately explicit, because the filter needs both a protected-class term *and* a demographic-question pattern. The agent should behave as before; the point is the **log line**, not the audio | |
| 7 | *(interrupt it mid-sentence)* | barge-in still cuts playback after the delimiter change | |

After hanging up:

```sql
-- the fix that failed twice: expect MANY rows, alternating speakers
SELECT turn_index, speaker, left(text,80) FROM conversation_turns
 WHERE call_id = '<room>' ORDER BY turn_index;

-- expect search_knowledge_base present; expect no two rows with
-- identical tool_name AND identical input_params
SELECT id, tool_name, input_params FROM tool_invocations
 WHERE call_id = '<room>' ORDER BY id;
```

In the worker/main log:

```bash
grep fair_housing_shadow_match <log>   # step 6 -- the only evidence it ran
grep '"batch_size": [2-9]' <log>       # did a real batch occur at step 2?
```

A `batch_size` of 2 at step 2 confirms the batching path was genuinely
exercised. If every entry is `batch_size: 1`, the fix is still correct
against the API contract but call 003's duplicate came from the model
asking twice, which is a prompt question instead — say so rather than
claiming the fix is proven.

Findings:
Follow-up:
