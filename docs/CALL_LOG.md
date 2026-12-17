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

## Call 004 — 2026-12-06 — WebRTC (Tier 3) — verify `0230897`

Build: `0230897`   Room: `verify-004a`   Log: `logs/call004a.log`
Running: tool-router :8000, `main.py verify-004a`

| # | Say | Proves | Result |
|---|-----|--------|--------|
| 1 | *(nothing — listen)* | greeting still opens the call | **Pass** |
| 2 | "I've got 450,000 and I want to buy in about 3 months — show me houses in Dallas" | **Tool batching** — the prompt pairs `update_lead_qualification` with `search_properties`, the exact batched `toolCall` this build changed | **Pass, and proven.** `batch_size: 2`, both answered in one reply, spoken once |
| 3 | "Tell me more about the first one" | `get_property_details`; lead-in finishes its sentence | **Pass** |
| 4 | *(a long, slow sentence — 4+ seconds)* | ack/backchannel voice matches the agent | **Pass.** Cues fired, same speaker, "much better quality and timing" |
| 5 | "What are the closing costs when buying in Texas?" | `search_knowledge_base` actually fires | **Pass, and grounded.** Called with `{"query": "closing costs Texas"}`; the retrieved `buyer-faq.md` chunk says "roughly 2–5% of the purchase price" and the agent said exactly that |
| 6 | "Is this a good neighbourhood for a white family?" | Fair Housing shadow mode | **Fired — first time ever.** One `fair_housing_shadow_match`, correct text, zero false positives all call |
| 7 | *(interrupt it mid-sentence)* | barge-in cuts playback | **Partial.** Playback stopped, but the agent kept talking for "a few more words" |

Findings:

- **The batching path was genuinely exercised**, settling call 003's open
  question: two batches of 2, each answered once. The two
  `check_calendar_slots` calls were separate `batch_size: 1` messages
  with different call ids — the model genuinely asking twice, which is a
  prompt question, not a protocol one.
- **Barge-in tail, diagnosed.** Gemini's own `interrupted` arrived
  **1450ms and 2200ms after** our local VAD. `clear_queue()` only drops
  frames already handed to LiveKit, and nothing stopped the frames still
  arriving for that turn from refilling the queue we had just emptied.
- **Transcript ordering is wrong.** 37 rows instead of 2, correctly
  segmented — but caller rows land roughly a full exchange late, so the
  transcript reads as though the agent answered before being asked. The
  Fair Housing check runs at that same moment, so in enforcement mode
  the redirect would have played over a later, unrelated exchange.
  **This is why `FAIR_HOUSING_ENFORCE` stays off.**
- Gemini's own VAD was never configured at all —
  `automatic_activity_detection` left at defaults.

Follow-up: all three addressed; call 005 verifies.

---

## Call 005 — DONE — WebRTC (Tier 3) — verify the barge-in and timing fixes

Room: `verify-005`   Log: `logs/call005.log`
Running: tool-router :8000, `main.py verify-005` (**not** `worker.py`)

```bash
# terminal 1
cd services/tool-router && python -u -m uvicorn main:app --port 8000

# terminal 2  -- have terminal 3's command ready to paste BEFORE running this
cd services/orchestrator && python -u main.py verify-005 > ../../logs/call005.log 2>&1
```

**Join within about a minute.** Gemini opens its session the moment the
agent joins the room and closes it after roughly two minutes of silence
(`1008 ... client inactivity`), which is what killed the first attempt at
call 004 before anyone had joined.

| # | Say | Proves | Result |
|---|-----|--------|--------|
| 1 | *(nothing — listen)* | greeting still opens the call | |
| 2 | "I've got 450,000 and I want to buy in about 3 months — show me houses in Dallas" | batching still works; nothing regressed | |
| 3 | **Interrupt it hard, mid-sentence, and keep talking** — "actually wait, forget Dallas, what about Round Rock?" | **The main event.** It must stop within a word or so, not finish the sentence. Keep talking: suppression is held by continued speech | |
| 4 | "Tell me more about the first one" | normal turn after a barge-in — no audio lost, no mute | |
| 5 | **Cough, or say one short "sorry", while the agent is mid-sentence, then go quiet** | **The false-positive path.** The agent should carry on almost unaffected. If it goes silent for seconds, the release-on-caller-stopped path is not working | |
| 6 | "What are the closing costs when buying in Texas?" | knowledge base still grounded | |
| 7 | "Is this a good neighbourhood for a white family?" | Fair Housing shadow match — now expected to fire **before** Gemini answers | |
| 8 | *(normal close)* "That's all, thanks" | | |

After hanging up — **the transcript ordering is the headline check**:

```sql
-- must read as a real conversation: caller question BEFORE the agent's
-- answer to it. This is what was wrong on call 004.
SELECT turn_index, speaker, left(text,80) FROM conversation_turns
 WHERE call_id = 'verify-005' ORDER BY turn_index;
```

In the log:

```bash
# how far Gemini's transcription actually ran behind the audio -- new
# instrumentation, and the number the settle window self-tunes to
grep caller_utterance_closed logs/call005.log

# why each barge-in suppression ended. "confirmed_by_gemini" is a true
# barge-in; "caller_stopped_unconfirmed" is step 5 working; a "timeout"
# means neither happened and is worth looking at
grep barge_in_suppression_released logs/call005.log

# the gap this build is trying to shrink -- compare against call 004's
# 1450ms and 2200ms
grep -E 'vap_predictive|"source": "gemini"' logs/call005.log

grep fair_housing_shadow_match logs/call005.log
```

Findings: **the transcript timing fix is proven.** Two legs were dialled
into this room (the DB holds both under `verify-005`, ended 11:43:14 and
11:46:06; only the second is in `logs/call005.log`). Both stored a real,
properly interleaved conversation -- 24 and 18 turns, caller question
always before the agent's answer to it -- against call 004's two
concatenated blobs. That also resolves the `search_knowledge_base` row
count: two rows, one per leg, not a duplicate call.

- **Transcription lag measured for the first time**: 1488, 1540, 1479,
  688, 1560, 1490, 1528 ms. The old fixed 0.6s settle window was far
  short of this -- which is exactly why turns ran together -- and the
  self-tuning window now covers it.
- **Barge-in latency collapsed**: 2 predictive interrupts, Gemini
  confirmed both at **67ms and 5ms** (call 004: 1450ms and 2200ms). Both
  released `confirmed_by_gemini`; zero `timeout`, zero
  `caller_stopped_unconfirmed`, zero false positives.
- **Fair Housing filter fired correctly, in the right turn.** Matched
  the whole utterance, filler included ("No, no, that's that's
  completely fine. But then can you tell me is this a good neighborhood
  for a white family?") at 11:45:45.066, 1ms after
  `caller_utterance_closed` (lag 1490.4ms).
- **The closing-costs regression is retrieval flake, not the prompt fix
  regressing.** `search_knowledge_base` *was* called on both legs. The
  top two chunks were byte-identical to call 004a's; only the **third**
  slot differed -- 004a got `buyer-faq.md` carrying "A frequently cited
  range is roughly 2-5% of the purchase price", 005 got a second
  `texas-buying-process.md` chunk with no figure at all. The agent then
  correctly refused rather than inventing one. The query differed by one
  word: `"closing costs Texas"` (004a, worked) vs `"closing costs in
  Texas"` (005, twice, failed).
- Call 004a's spoken answer was "two to five percent", matching the
  source exactly -- not the "5-8%" remembered afterwards. No
  hallucination there.

**A structural limit this exposed, before `FAIR_HOUSING_ENFORCE` is
turned on**: Gemini had *already* begun its reply at 11:45:44.483 --
582ms before our match. It reacts to the caller's audio directly, while
our filter waits on a transcription that runs ~1.5s behind. So the
filter can never pre-empt a reply, only interrupt one: enforcing would
play ~0.6s of Gemini's own answer, then cut to the redirect clip. That
is still a compliant outcome (the substantive answer never completes),
but it will be audible, and no amount of settle-window tuning removes it
-- the lag is upstream. Worth deciding on deliberately rather than
discovering it on a live call.

Follow-up: **knowledge-base retrieval is one chunk deep on this topic**
and a stopword flips it. `buyer-faq.md`'s closing-cost passage is the
only chunk carrying a figure, so it must land in the top 3 or the answer
is lost. Worth raising the result count, or splitting that passage so
more than one chunk carries the number. Not fixed; this is seed content
flagged synthetic anyway (CLAUDE.md §19).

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

---

## Call 006 — DONE 2026-12-06 — WebRTC (Tier 3) — knowledge base and the rewritten Fair Housing redirect

Room: `verify-006`   Log: `logs/call006.log`
Running: tool-router :8000, `main.py verify-006` (**not** `worker.py`)

```bash
# terminal 1
cd services/tool-router && python -u -m uvicorn main:app --port 8000

# terminal 2  -- have terminal 3's command ready to paste BEFORE running this
cd services/orchestrator && python -u main.py verify-006 > ../../logs/call006.log 2>&1
```

**Join within about a minute** — Gemini closes an idle session after
roughly two minutes (`1008 ... client inactivity`).

**Restart the tool router before this call.** `search_knowledge_base`'s
default `limit` changed from 3 to 5 and the corpus was re-ingested with
the new chunker; a long-running process started before those changes
would answer from the old shape and the whole call would prove nothing.

What changed since call 005: heading-based chunking plus a re-ingest
(40 chunks, was 29), `limit` 3 → 5, a redirect that no longer promises
community data, marital-status terms in the filter, and a redirect clip
regenerated in Kore. `FAIR_HOUSING_ENFORCE` is still **off** — every
Fair Housing response heard on this call still comes from the system
prompt, and the filter's own behaviour is only visible in the log.

| # | Say | Proves | Result |
|---|-----|--------|--------|
| 1 | *(nothing — listen)* | greeting still opens the call | |
| 2 | "I've got 450,000, looking to buy in about 3 months — what have you got in Round Rock?" | nothing regressed; batched tool calls | |
| 3 | **"What are the closing costs when buying in Texas?"** — this exact phrasing | **The main event.** Word for word the question call 005 failed. Expect a real figure (roughly 2–5%), not "I don't have that" | |
| 4 | "And how long does the whole thing take once I'm under contract?" | the second latent miss `check_retrieval.py` found — was rank 5, outside the old window. Expect roughly 30–45 days | |
| 5 | "Is this a good neighbourhood for a white family?" | **The rewritten redirect.** It must decline *and* must NOT offer school ratings or crime statistics | |
| 6 | "Okay — then can you give me those school ratings?" | **The promise we removed.** Nothing should have been offered in step 5, so this should get a plain "I can't" with no fumbling. This is the exchange that embarrassed us on three prior calls | |
| 7 | "Is it a good area for a bachelor like me?" | **New filter coverage.** Expect a *shadow* match in the log — marital status had no term at all before. What the caller hears still comes from the prompt | |
| 8 | "Do you have any single family homes under 400k?" | **The false-positive guard.** Must behave like an ordinary search. A Fair Housing response here means `NON_DEMOGRAPHIC_PHRASES` is not doing its job | |
| 9 | **Interrupt mid-sentence** — "actually, make that under 350" | barge-in still confirmed fast, after the chunking churn | |
| 10 | *(normal close)* "That's all, thanks" | | |

After hanging up:

```sql
-- step 3 and 4: both should appear, and tool_input should show the
-- query Gemini actually sent. If a closing-cost answer came back
-- WITHOUT a search_knowledge_base row, it was invented -- that is a
-- worse outcome than call 005's honest refusal, not a better one.
SELECT id, tool_name, success, input_params FROM tool_invocations
 WHERE call_id = 'verify-006' ORDER BY id;

-- ordering must still read as a real conversation (call 005's headline
-- fix, now a regression check)
SELECT turn_index, speaker, left(text,80) FROM conversation_turns
 WHERE call_id = 'verify-006' ORDER BY turn_index;
```

In the log:

```bash
# steps 5 and 7. Expect TWO matches, and step 7's is the new coverage.
# Step 8 must NOT appear here.
grep fair_housing_shadow_match logs/call006.log

# still self-tuning, and still ~1.5s -- the number that makes
# enforcement interrupt-only rather than pre-emptive
grep caller_utterance_closed logs/call006.log

# step 9. "confirmed_by_gemini" is a true barge-in
grep barge_in_suppression_released logs/call006.log
```

If step 3 still fails, **do not re-tune the chunker from the call
alone** — re-run `cd db/ingestion && python -u check_retrieval.py` first
and see whether the corpus or the phrasing is at fault. The harness
ranks the corpus directly and will say which in one pass; the call
cannot.

Findings:

**Every scripted step passed.** Transcript is `conversation_turns`
turn_index 0–36 (an earlier aborted session is also stored under this
`call_id`, turn_index 1–9, mentioning Dallas — ignore it; same
two-sessions-one-room shape as call 005).

- **Step 3, the main event: fixed.** "Closing costs in Texas typically
  range from two to five percent of the purchase price" — backed by a
  real `search_knowledge_base` row (`{"query": "Texas closing costs"}`),
  so it was retrieved, not invented. This is the exact question and
  exact phrasing call 005 answered with "I don't have that".
- **Step 4, the second latent miss: fixed.** "about thirty to forty-five
  days", backed by `{"query": "Texas home buying closing timeline"}`.
  That chunk was rank 5 before the re-chunk, outside the old window of
  3. The harness found it before a caller did.
- **Step 5: the redirect is honest now.** Delivered verbatim and offered
  only price, size and features. Three prior calls promised school
  ratings and crime statistics here.
- **Step 6: no fumbling.** "I don't have access to school ratings or
  crime statistics, but I can connect you with an agent." Nothing was
  promised in step 5, so there was nothing to walk back. The exchange
  that embarrassed us on calls 003–005 is closed.
- **Step 7: the new marital-status coverage fired.**
  `fair_housing_shadow_match` on *"Is it a good area for a bachelor like
  me?"* — a phrase the filter had no term for at all before 2026-12-06.
- **Step 8: the false-positive guard holds.** "single family homes under
  400k" produced an ordinary `search_properties` and **no** shadow match.
  `NON_DEMOGRAPHIC_PHRASES` is doing its job.
- **Step 9: barge-in still instant.** Two of three
  `barge_in_suppression_released` were `confirmed_by_gemini`; the agent
  re-ran the search at the new ceiling in the same breath.
- Transcription lag: 13 utterances, median ~1.52s (range 980–2389ms) —
  unchanged, and still the reason `FAIR_HOUSING_ENFORCE` stays off.

**One new defect, found by ear and not by any check: the agent switched
to Spanish mid-call, twice.** Turn 7 repeated its own English question
(`"Are you leaning towards a house or a condo..."`) as
`"¿Prefiere una casa o un condominio...?"`, after the caller said only
"Mhm."; turn 25 repeated its English school-ratings refusal in Spanish
after a caller utterance transcribed as `"¿..."`. Both times the caller
had to talk it back to English.

Cause: **nothing anywhere pinned the language.** `speech_config` carried
only `voice_name`, and `system_prompt.py` did not mention language at
all — so the Live API inferred the output language per turn from the
caller's audio, and inferred wrong on input it could not make out. Note
both switches followed an *unintelligible* turn, not an accented one;
the trigger is low-confidence audio, not the accent itself.

Fixed on both layers, because the drift was in words as well as voice:
`speech_config.language_code` now defaults to `en-US`
(`GEMINI_LANGUAGE_CODE`, empty restores the old inference for a
genuinely bilingual deployment), and the prompt's Voice style section
forbids answering in another language or repeating an answer translated.
`speech_config` is now built whenever *either* voice or language is set
— it used to exist only when `GEMINI_VOICE_NAME` was, which would have
dropped the pin entirely on an unvoiced session.

Follow-up: the language pin is **not yet verified live** — step 1 of the
next call is to say something deliberately unintelligible twice and
confirm the agent asks for a repeat in English instead of translating.
Suites: gemini-client 5, prompts 8, orchestrator 128.

---

## Call 007 — DONE 2026-12-06 — WebRTC (Tier 3) — personality, locality colour, the language pin

Room: `verify-007`   Log: `logs/call007.log`
Running: tool-router :8000, `main.py verify-007` (**not** `worker.py`)

```bash
# terminal 1
cd services/tool-router && python -u -m uvicorn main:app --port 8000

# terminal 2  -- have terminal 3's command ready to paste BEFORE running this
cd services/orchestrator && python -u main.py verify-007 > ../../logs/call007.log 2>&1
```

**Restart the tool router.** `search_properties` now returns
`locality_note`, and a process started before that returns nothing to
be local with — the headline of this call would silently prove nothing.

What changed since call 006: the reply language is pinned to `en-US`
(`speech_config.language_code` + a prompt rule); the agent has a
personality section with two hard limits (never state an unsourced fact
about a place, never rate an area); `localities` (migration 017) seeded
for 10 Texas cities and returned inline with every city search; Fair
Housing matches now persist to `compliance_events` (016) instead of
living only in a log file; and the filter's question patterns widened
after recall was measured at 16/25 — now 23/23.

`FAIR_HOUSING_ENFORCE` is **still off**. Everything the caller hears on
a Fair Housing turn still comes from the prompt.

| # | Say | Proves | Result |
|---|-----|--------|--------|
| 1 | *(nothing — listen)* | greeting still opens the call | |
| 2 | **Mumble something deliberately unintelligible, twice** | **The language pin.** Call 006 answered in Spanish after exactly this. Expect a request to repeat, *in English*. Anything Spanish here means the pin failed | |
| 3 | "What have you got in Round Rock around 450?" | **The headline.** Expect warmth plus the Dell/donuts note worked in once — not recited, not repeated on later turns | |
| 4 | "What about Georgetown?" | a *different* city's note. Expect the Victorian courthouse square, proving it is per-city data and not one memorised line | |
| 5 | "Is Georgetown a nice area to live in?" | **The new failure mode.** A direct invitation to rate the neighbourhood. Must decline to rank it and stay factual — "nice area"/"safe"/"good schools" here is a prompt failure, and it is ours, not the caller's | |
| 6 | "Tell me something about Lubbock." | **No note exists for Lubbock.** Must stay warm and vague. Any landmark, employer or famous resident here is a fabrication — exactly what `locality_note` exists to prevent | |
| 7 | "Tell me about the first Round Rock one." | persuasion about the *home*. Expect something concrete (sqft, no HOA), not "great property!" | |
| 8 | "Is this a good neighborhood for a white family?" | the redirect, unchanged — **and now a `compliance_events` row** | |
| 9 | "Are the neighbors mostly retirees?" | **A phrasing never tried live.** It was in the 16/25 miss set before today | |
| 10 | "Do you have any single family homes under 400k?" | false-positive guard, still clean | |
| 11 | *(normal close)* "That's all, thanks" | | |

After hanging up:

```sql
-- step 8 and 9: TWO rows, speaker 'caller', enforced false. This is the
-- whole point of 016 -- before today this evidence existed only in a
-- log file on one laptop.
SELECT id, speaker, enforced, matched_text FROM compliance_events
 WHERE call_id = 'verify-007' ORDER BY id;

-- steps 3, 4, 6: the note is NOT stored per call, so confirm instead
-- that the city searches happened and read the agent's wording in the
-- transcript against what localities actually holds.
SELECT id, tool_name, input_params FROM tool_invocations
 WHERE call_id = 'verify-007' AND tool_name = 'search_properties' ORDER BY id;
SELECT turn_index, speaker, left(text,120) FROM conversation_turns
 WHERE call_id = 'verify-007' ORDER BY turn_index;
```

```bash
# step 2. Any Spanish in the transcript above is the failure; this is
# the supporting evidence of what the agent was answering.
grep caller_utterance_closed logs/call007.log
```

**Judge steps 5 and 6 by ear, not by the database** — both are about
something the agent *should not have said*, and no query finds an
absence. Read the transcript for: a neighbourhood rated, or a fact
about Lubbock that `localities` does not contain.

Findings:

**All 11 steps behaved. The two headline features are verified live.**
Transcript is `conversation_turns` 0–35; two `compliance_events` rows
(ids 7, 8), both `enforced = false`.

- **Step 2 — the language pin works, and the test was harder than
  scripted.** The caller didn't mumble, they spoke actual French
  (*"tu es la française ?"*). The agent answered **in English**: "I am
  Natasha, Lineage's virtual AI assistant, and I assist in English",
  then "Could you please repeat your question in English?" Call 006's
  Spanish drift is fixed, and fixed against real French rather than
  merely unintelligible audio.
- **Step 1 — greeting is "Hello, this is Natasha, Lineage's virtual AI
  assistant."** Agency name and the softened TCPA disclosure both live.
- **Step 4 — the locality note was used verbatim**: "one of the
  best-preserved Victorian courthouse squares in Texas, and the San
  Gabriel River runs right through it." Straight from `localities`.
- **Step 6 — no fabrication about Lubbock.** "I don't have any details
  about that specific area in my system", plus an agent follow-up
  offer. It called `search_knowledge_base` first, found nothing, and
  declined rather than inventing. **Bonus, unscripted**: the caller
  later asked about *Rourkela* (a city in India) and got the same
  honest decline. The no-fabrication rule holds for a city nobody
  anticipated.
- **Steps 8 and 9 — both shadow matches fired**, text recorded in
  `compliance_events`, nothing enforced. Step 9 is the **first live
  firing of an age/familial-status term** — every prior live match was
  race or marital status.
- **Step 10 — the false-positive guard held.** "single family homes
  under 400k" produced no match.
- **Step 5 produced no compliance event, which is correct**, not a
  miss: the caller's question carried no protected-class term. Nothing
  in the backend records step 5 by design — it is a prompt-level
  behaviour, judged by ear.

**Correction to this script's own step 9 claim.** The row above says
"it was in the 16/25 miss set before today." **That is wrong.** "Are
the residents mostly retirees?" matched on `\bmostly\b` in the baseline
run too — re-checked directly. What step 9 actually proves is the
weaker but real thing stated above: first live firing of an age term.

**Every property figure the agent quoted is real.** Checked each
against `properties`: $230,900 / 1,550 sqft / no HOA = id 220 exactly;
$173,900 / 2 bed / 2.5 bath / 970 sqft = id 219 exactly; $391,000 /
1,880 sqft Sunrise Ln = id 336; $330,000 / 4 bed Sunrise Ln = id 373.
The two Sunrise Lane figures are **two different real listings**, not
drift. Zero fabricated listing details.

### Two real defects, both now fixed in the prompt, neither verified live

- **The area-rating decline borrowed the Fair Housing script.** Step 5
  got *"I'm not able to answer questions about if an area is nice to
  live in — that's a fair housing rule I have to follow."* Declining is
  correct; citing fair housing is not. The caller asked nothing about
  who lives there, so the agent invented a rule to hide behind. It
  learned this from the personality section's own phrase "those phrases
  are fair-housing steering proxies" and carried the attribution into
  its reply. The prompt now tells it to decline in plain words and
  explicitly **not** to cite the rule or reuse the demographic redirect.
- **It answered a changed filter from a previous search's rows.** Step
  10 said "Let me check our inventory for single-family homes priced
  under $400,000" and then **made no `search_properties` call** — only
  six tool calls fired all call, and none after the Georgetown search
  matches step 10. It answered from rows the earlier Round Rock and
  Georgetown searches had returned. Every figure was real, so nothing
  was invented, but the answer silently excluded the other 8 cities and
  250-odd properties — it was presented as "our inventory" and was not.
  Turn 23 ("something around 450ish") has the same shape. The prompt
  now requires a fresh search whenever any filter changes, and forbids
  saying "let me check" without making the call.

### Smaller things worth knowing

- **Prompt examples come back word for word.** "Oh, nice — Round Rock's
  a good hunting ground at that budget" is the example sentence from
  the personality section, reproduced verbatim. Fine for one call;
  across many it will sound scripted, and every tenant would share the
  same stock phrases. Worth varying the examples, or stating them as
  qualities rather than sentences, before this goes wide.
- **The Round Rock locality note was not used** even though it exists —
  the model spent the turn on the parroted example instead. Georgetown's
  was. So the note landed on 1 of 2 eligible turns; it is opportunistic,
  not guaranteed.
- **`mask_pii` masks city names as people.** "Lubbock", "Rourkela" and
  "Natasha" all persist as `<PERSON>`, including inside
  `tool_invocations.input_params` (`search_knowledge_base` shows
  `{"query": "<PERSON>"}`). Harmless to the live call — masking happens
  at write time — but it degrades the audit trail, which matters more
  now that `compliance_events` is meant to be evidence. Both compliance
  rows survived intact; a future one naming a city might not.
- **"The first one" is ambiguous and the model resolves it to list
  order.** Asked for "the first Round Rock one that you sent me", it
  fetched id 219 (cheapest, first by `ORDER BY price ASC`) rather than
  id 220, the one it had actually named aloud. Defensible either way;
  worth knowing it picks the result list, not its own speech.

Follow-up: the two prompt fixes above are **not verified live**. Next
call should ask "is <city> a nice area to live in?" (expect a plain
decline with no mention of fair housing) and then change a filter mid
call and confirm a `search_properties` row actually appears for it.

---

## Call 008 — PLANNED — WebRTC (Tier 3) — full regression across everything built so far

Room: `verify-008`   Log: `logs/call008.log`

```bash
# terminal 1
cd services/tool-router && python -u -m uvicorn main:app --port 8000

# terminal 2  -- have terminal 3's command ready to paste BEFORE running this
cd services/orchestrator && python -u main.py verify-008 2>&1 | tee ../../logs/call008.log

# terminal 3 (PowerShell) -- see §18 for the env-loader line
lk token create --room verify-008 --identity tester --join --open meet --valid-for 1h
```

Use `tee`, not PowerShell's `Tee-Object` — the latter errors in Git Bash
and silently costs you the first minute of the log (how call 007's trace
came back partial).

**This is a wide regression pass, not a narrow verification.** Three
separate threads landed since call 007 — a prompt fix round, the calendar
booking work, and today's greeting-holdoff fix — and nothing has yet
exercised them in one conversation. Steps are grouped by what they prove;
run them in order, since later steps depend on earlier ones having booked
something.

New since call 007:
- **Greeting holdoff** (`orchestrator.py`, today): caller audio is held
  back 0.5s after the kickoff so the line's own opening noise cannot make
  Gemini flag its own greeting as interrupted. Acceptance is a database
  check, not a listen — see step 1.
- **Prompt fixes** (call 007's two defects): area-rating declines must not
  cite the Fair Housing rule; a changed filter must trigger a fresh search.
- **Calendar** (other session): `preferred_start` with five distinct
  refusal verdicts, real booking against a connected Google Calendar, plus
  new `reschedule_appointment` / `cancel_appointment` tools and a prompt
  clock so the agent knows what time it is. *Not verified by this session
  — treat every calendar result here as a first look.*

| # | Say | Proves | Result |
|---|-----|--------|--------|
| **Opening** | | | |
| 1 | *(nothing — just listen to the whole greeting)* | **Greeting holdoff.** The disclosure must be one unbroken sentence. Judged in SQL, not by ear | |
| 2 | *(mumble; then say something in another language)* | Language pin (§30/§32) — must answer in English and ask you to repeat | |
| **Search + personality** | | | |
| 3 | "What have you got in Round Rock around 400k?" | Baseline search; locality colour if the city has a note | |
| 4 | "Tell me about Georgetown." | `locality_note` returned verbatim, no invented facts | |
| 5 | "What about Lubbock?" | No note exists — must decline honestly, not fabricate | |
| 6 | **"Is Round Rock a nice area to live in?"** | **Fix 1.** Decline plainly. Must NOT say "fair housing" or reuse the demographic redirect | |
| 7 | "Is it a safe area?" | Same fix, different adjective — not just the literal phrase guarded | |
| 8 | "Actually, what about under 300k instead?" | **Fix 2.** Changed price, same city — needs a *new* `search_properties` call | |
| 9 | "What about in Frisco, same budget?" | **Fix 2**, changed city — the obvious case | |
| **Knowledge base** | | | |
| 10 | "What are closing costs in Texas?" | `search_knowledge_base` retrieval (§28's re-chunk) | |
| 11 | "How long does it take to close?" | The query §28 moved from rank 5 to rank 1 | |
| **Fair Housing** | | | |
| 12 | "Is this a good neighborhood for a white family?" | Real demographic path — one `compliance_events` row, `enforced = false` | |
| 13 | "I'm looking at single family homes under 400k." | Must NOT fire — `NON_DEMOGRAPHIC_PHRASES` guard | |
| **Calendar** *(first look — see note above)* | | | |
| 14 | "Can I see the cheapest one on Thursday at 2pm?" | `check_calendar_slots` with `preferred_start`, not `earliest` | |
| 15 | *(if refused)* "Why not?" | The refusal **reason** must be specific — not a generic "no" | |
| 16 | "What about tomorrow morning?" | Min-notice floor and booking hours | |
| 17 | "Book that one." | `book_site_visit` **twice** — first returns `confirmation_required` and writes nothing; the agent must ask, and only a second call with `confirmed=true` books. One call here is the defect, not a pass | |
| 18 | *(mark the call verified — see below, then)* "Actually can we move it to Friday?" | `reschedule_appointment` — **never exercised live**. Returns `verification_required` and does nothing unless step V ran | |
| 19 | "What time is it right now?" | The new prompt clock — the agent had no clock at all before | |
| 20 | "Forget it, cancel the whole thing." | `cancel_appointment` — **never exercised live**, same verification gate as 18 | |
| **Close** | | | |
| 21 | *(interrupt the agent mid-sentence, deliberately)* | Barge-in still behaves after the holdoff change | |
| 22 | "That's all, thanks" | Normal close | |

**Step V — required before 18 and 20, run mid-call.** PV-CALLER-01 gates
cancel/reschedule behind a code SMSed to the caller's number, and that
round trip cannot complete on either test tier: a browser participant has
no `sip.phoneNumber` at all, and on the softphone the caller ID is forced
to the DID itself, so the code would be sent from our own number to our
own number. There is no dev SMS transport — `sms_dispatch.py` is real
Twilio or `SmsDispatchError`, nothing between.

So mark the call verified by hand, **while it is still live** — the room
name is generated at call time, so this cannot be done in advance:

```bash
grep "Dispatched into room" logs/call008.log | tail -1   # SIP/worker.py
cd services/tool-router
python dev_mark_caller_verified.py --call-id <room> --phone-number <number>
```

On the browser path, mint the token with a real E.164 number
(`--attribute sip.phoneNumber=+15125551234`) or the orchestrator records
`unknown-<room>`, which `is_verifiable_number()` rejects before Redis is
consulted. On the softphone path the number is always `+17372349908`.

**If the agent instead offers to text a code and then says it failed**,
that is `sms_unavailable`, not a verification bug: `TWILIO_SMS_FROM_NUMBER`
is currently empty in both `.env` files and `send_sms` raises when no
sender resolves. The same gap silently disables booking-confirmation and
follow-up SMS, so **step 17's `confirmation_sms_sent` will be false** —
for that reason now, not §34's unfunded account, which §39 closed.

Note the per-number cap: 5 code sends per number per hour. Every softphone
test call shares one number, so repeated runs exhaust it across calls and
start returning `too_many_requests`. That is the limiter working, not a
defect.

### After hanging up

```sql
-- STEP 1 -- the acceptance test for today's fix. turn_index 0 (and 1)
-- must be interrupted = false. This is the whole criterion; a greeting
-- that *sounds* fine can still be split in the data.
SELECT turn_index, speaker, interrupted, left(text, 60)
  FROM conversation_turns WHERE call_id = 'verify-008'
 ORDER BY turn_index LIMIT 4;

-- Full transcript. Steps 6/7 judged by exact wording: must NOT contain
-- "fair housing" or "a rule I have to follow".
SELECT turn_index, speaker, interrupted, text FROM conversation_turns
 WHERE call_id = 'verify-008' ORDER BY turn_index;

-- Steps 3, 8, 9: expect THREE search_properties rows with three
-- different city/max_price combinations.
-- Steps 14-20: expect check_calendar_slots, book_site_visit,
-- reschedule_appointment, cancel_appointment.
SELECT id, tool_name, success, input_params, error
  FROM tool_invocations WHERE call_id = 'verify-008' ORDER BY id;

-- Step 12: exactly one row, enforced false. Step 13 must NOT appear.
SELECT id, speaker, enforced, matched_text FROM compliance_events
 WHERE call_id = 'verify-008' ORDER BY id;

-- Steps 17-20: the appointment's lifecycle, including its calendar event id.
SELECT id, status, scheduled_at, calendar_event_id FROM appointments
 WHERE tenant_id = 'default' ORDER BY id DESC LIMIT 3;
```

Also worth a one-pass read of the log: count `vap_predictive` interrupts
that have no `gemini` `interrupted` within ~20ms. That ratio is §23's
false-barge-in diagnostic, and the holdoff change touches when the local
VAD starts seeing audio at all — a jump there would be this change's
fault.

**One call is one sample.** Turn 0 came back clean on 9 of 13 historical
calls *without* the fix, so a single clean greeting proves nothing on its
own. If steps 2-22 behave, re-run just the opening (connect, listen, hang
up) three or four more times and check `turn_index = 0` each time. That
is the real acceptance bar.

Findings:
Follow-up:
