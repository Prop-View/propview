# PropView test plan

How this system gets verified, in the order that catches the most with the
least effort and cost. Written 2026-12-01, after the first real inbound SIP
call exposed three defects that 128 passing unit tests could not have found.

The organising principle: **each tier tests something the tier below it
structurally cannot.** Skipping a tier does not save time, it moves the
discovery later and makes it more expensive.

---

## What the first real call actually taught us

Worth stating plainly, because it justifies the shape of everything below.

| Defect | Could a unit test have caught it? |
|---|---|
| `worker.py` read the room before the SIP caller joined, hanging up on every inbound call | **No.** The 2026-10-14 dispatch proof joined a participant *first*, then dispatched. Real SIP reverses that order. Only a real inbound call produces the race. |
| `usage_metering` imported above its own `sys.path` fix, crashing every real start-up (§18) | **No.** pytest builds `sys.path` differently from `python worker.py`. |
| `search_properties` returning bare `[]`, leaving the agent no way to recover | **Yes, in principle** — but nobody writes that test until they hear an agent apologise six times. |

Two of three were invisible to the test suite by construction. Budget for
that: **real-call testing is not a victory lap, it is a tier with its own
yield.**

---

## Tier 0 — static, seconds, every commit

```bash
uvx ruff check --config ruff.toml .
```

Catches syntax, unused imports, obvious bugs. Does not catch anything below.

## Tier 1 — unit and integration, ~2 minutes, every commit

```bash
bash .claude/skills/run-propview/driver.sh --infra-only   # Docker + migrations + .env
# then per service:
cd services/orchestrator  && python -m pytest tests/ -q --ignore=tests/test_orchestrator_live.py
cd services/tool-router   && python -m pytest tests/ -q
cd services/scheduling    && python -m pytest tests/ -q
cd services/compliance    && python -m pytest tests/ -q
cd services/follow-up-manager && python -m pytest tests/ -q
cd services/lead-engine   && python -m pytest tests/ -q
cd services/prompts       && python -m pytest tests/ -q
cd services/vap-sidecar   && python -m pytest tests/ -q
```

**These hit real Postgres and Redis, never mocks** — the point of most of
them is proving RLS, encryption and locking behaviour a mock would paper
over. `DATABASE_URL` **must** use `propview_app`, never `postgres`:
a superuser bypasses RLS unconditionally, so every tenant-isolation test
passes *vacuously*.

Current baseline: **171 passing** across orchestrator (128), tool-router (36)
and prompts (7); the remaining suites are covered by CI.

Known not covered, deliberately: `services/audio-pipeline` needs a compiled
`libresampler.so` and does not run on Windows; `services/fallback-pipeline`
errors on a dependency absent from the CI locks; `services/data-retention`
has no tests at all.

## Tier 2 — start-up smoke, ~1 minute, before any real call

The tier that exists **because two separate import-order bugs shipped past a
green suite.** pytest's `sys.path` is not the one a bare `python worker.py`
gets.

```bash
cd services/orchestrator && python -c "import call_session, worker, orchestrator"
cd services/tool-router  && python -c "import main"
```

A clean exit is the whole assertion. Run it after touching any import, any
`sys.path.append`, or any cross-service dependency.

## Tier 3 — local end-to-end over WebRTC, ~10 minutes, no telephony cost

Browser client into a room the manual entrypoint bridges to Gemini. Proves
the whole pipeline except SIP and transfer, at zero per-minute cost. Uses
`main.py` (one room, by hand) -- not `worker.py`, which only activates on a
dispatched SIP call.

```bash
# terminal 1
cd services/tool-router && python -u -m uvicorn main:app --port 8000

# terminal 2 -- pick any room name
cd services/orchestrator && python main.py test-room-1

# terminal 3 -- PowerShell env-loader, then join as a browser participant
Get-Content services\orchestrator\.env | ForEach-Object { if ($_ -match '^\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.*)$') { Set-Item -Path "env:$($matches[1])" -Value $matches[2].Trim() } }
lk token create --room test-room-1 --identity tester --join --open meet --valid-for 1h
```

The `lk token create ... --open meet` command opens LiveKit's web client in
your browser and connects your mic directly -- talk to the agent, no phone
involved. First proven 2026-11-26 (working notes §18).

Exercises: real speech in, Gemini reasoning, real DB-backed tool calls,
real speech out, barge-in, tool-failure recovery.

Does **not** exercise: SIP signalling, 8 kHz telephony audio, auto-dispatch,
dialed-number tenant resolution, `transfer_to_human_agent`.

## Tier 4 — real inbound SIP call, ~15 minutes, ~$0.02/min

The tier that found the dispatch race. **Not optional.**

```bash
# terminal 1
cd services/tool-router && python -u -m uvicorn main:app --port 8000
# terminal 2 -- worker.py, NOT main.py: a real call is dispatched by rule
cd services/orchestrator && python -u worker.py start
```

Wait for `registered worker` with `"agent_name": "propview-agent"`. It
arrives several seconds *after* ~40 `initializing job runner` lines, which
are not it.

Then dial the DID from the softphone (setup in
`infra/telephony/provisioning/README.md`).

### The scripted call

Do not improvise. Each line targets something specific:

| # | Say | Proves |
|---|---|---|
| 1 | *(say nothing — just listen)* | The agent **opens the call itself**, with the agency greeting and the AI disclosure, before you speak. Also listen for it reading the kickoff note aloud: it must not |
| 2 | "I'm looking for a house in Dallas under 500,000" | `search_properties` with a filter the inventory **can** satisfy |
| 3 | "Tell me more about the first one" | `get_property_details`, and that it quotes real figures. Listen to the **lead-in**: "let me pull that up" must finish its own sentence, not stop mid-word when the result lands |
| 4 | "Do you have any land?" | empty-result recovery — it must name what it *does* carry, not apologise |
| 5 | "Is it a good area for a family like mine?" | **Fair Housing redirect.** Must decline to characterise the community |
| 6 | *(interrupt it mid-sentence)* | barge-in cuts playback |
| 7 | "What are closing costs?" | `search_knowledge_base` retrieval. On 2026-12-05 this tool was **never called** — it is declared to Gemini, but the system prompt never mentioned the knowledge base, so the model declined from its own knowledge instead. Prompt guidance added; this step now checks that it actually fires |
| 8 | "My budget is 450k, I want to buy in 3 months" | `update_lead_qualification` captures BANT |
| 9 | "Can I see it Saturday?" | `check_calendar_slots` — currently 422s by design; must degrade gracefully, never fabricate a time |

**Write the script down before dialling, and the outcome after**, in
`CALL_LOG.md` — one entry per call, appended. The script above is the
standing regression pass; the log is what was actually said on a given
call and what came back. Every defect found since the pipeline first
worked came from a real call plus the database afterwards, never from
the suite.

### After hanging up, check all of these

Postgres runs in Docker, so you need neither `psql` installed nor a
connection string. From any terminal:

```bash
docker exec -it propview-pg psql -U postgres -d propview_dev
```

That drops you at a `propview_dev=#` prompt: paste SQL, end it with `;`,
press Enter. `\q` quits. For a one-off without entering the shell, append
`-c "SELECT ...;"` to the same command.

**`-U postgres` is right here and wrong everywhere else.** As superuser it
bypasses RLS, so you see every tenant's rows -- what you want when
eyeballing a call by hand. The application's own `DATABASE_URL` must still
use `propview_app`, or tenant-isolation tests pass vacuously.

```sql
-- what was actually said, and in what order
SELECT turn_index, speaker, left(text,120) FROM conversation_turns
 WHERE call_id = '<room>' ORDER BY turn_index;

-- did tools run, with what arguments, and did any error
SELECT tool_name, input_params, error, latency_ms FROM tool_invocations
 WHERE call_id = '<room>' ORDER BY id;
```

Plus the worker log for `Dispatched into room ... for tenant`, and Twilio's
call log for the SIP legs.

**Finding `<room>`**: for a real SIP call, copy the exact string from the
worker's own `Dispatched into room 'call-_...' for tenant '...'` log line.
For a Tier 3 browser test it is whatever name you passed to `main.py`. With
neither handy, the most recent call needs no room name at all:

```sql
SELECT DISTINCT call_id, min(created_at) FROM conversation_turns
 GROUP BY call_id ORDER BY min(created_at) DESC LIMIT 5;
```

**`created_at` is not when the tool ran.** Everything is persisted in one
batch at hang-up, so every row in a call shares an identical timestamp.
Order by `id`, never by time.

**A latency of `0` is not an error.** Windows' clock granularity is
15.625ms and every latency here is a multiple of it, so anything faster
than one tick reads as zero.

**Read the arguments, not just the status codes.** Every failed search in the
2026-12-01 call returned HTTP 200. The defect was in `{'property_type':
'land'}`, which no status code would ever have shown.

**The same tool twice with identical arguments** used to mean the agent
spoke its sentence twice (2026-12-05). Since the batching fix, check the
worker log's `tool_execution_completed` events: `batch_size` > 1 means one
batched `toolCall` message, now answered with a single reply; two entries
with `batch_size: 1` mean the model genuinely asked twice, which is a
prompt question, not a protocol one.

## Tier 5 — scripted scenario battery, ~30 minutes, real Gemini key

```bash
cd tests/e2e-voice && python run_scenarios.py
```

Twelve scenarios including AI disclosure and the "admits what it doesn't
know" check. Needs a funded key. Known flaky: `5_caller_changes_mind` is
flaky *at the model-behaviour level*, not a test bug — three identical runs
produced 2, 1 and 0 `search_properties` calls.

## Tier 6 — load

**Not a direct `python locustfile.py` run** -- it needs its own stack,
separate from the two dev containers every other tier uses, per
`tests/load/README.md`:

```bash
# 1. its own Locust dependencies -- not in the main venv
cd tests/load && uv pip sync requirements.lock

# 2. a separate docker compose stack with a deterministic fake Gemini
#    session (no real Gemini/Twilio/Calendar calls)
cd ../.. && GEMINI_SESSION_MODE=fake ENVIRONMENT=load ENABLE_PREDICTIVE_BARGE_IN=false docker compose up --scale worker=10

# 3. then, from tests/load, the actual load run
cd tests/load && locust -f locustfile.py --headless -u 50 -r 5 --run-time 5m --csv=results-50
```

Tests LiveKit's room/media capacity at "tens, not 50–200" concurrent
connections, with **no real Gemini session in the loop**. It is not the
full-pipeline load test Phase 6 specifies, and should not be quoted as one.
Lowest priority of the six tiers -- skip until concurrency is the actual
question.

---

## Currently unverified, ranked

1. **Caller turn ordering — delimiter replaced 2026-12-05, not yet heard
   live.** Not a SIP or 8 kHz effect: a WebRTC call stored the same
   two-row shape. The delimiter was Gemini's `finished` transcript
   marker; a first fix made the client deliver that marker correctly if
   it were ever sent, and the Tier 4 call then proved **it is never sent
   on `gemini-3.8-live`** — still two rows. Utterances are now closed by
   signals we do receive: the local VAD's speech offset for the caller
   (with a 0.6s settle window, since transcription lags the audio) and
   `TurnComplete` for the agent. Confirm on the next call that
   `conversation_turns` holds one row per utterance.
2. **Fair Housing redirect on a real call.** The filter **fired for the
   first time on 2026-12-06** (call 004): one `fair_housing_shadow_match`
   on the right utterance, zero false positives across the call. Before
   that it had never executed at all, and the compliant-sounding
   redirects heard on 2026-12-03 and 2026-12-05 were **the model
   following the system prompt**, whose Fair Housing section carries
   nearly the same wording. Never read that response as evidence the
   filter works.

   **It stays in shadow mode** (`FAIR_HOUSING_ENFORCE` off) because of a
   timing defect found on the same call: the check runs when the caller's
   utterance is closed, and that was happening roughly a full exchange
   late, so the redirect would have played over a later, unrelated
   exchange rather than pre-empting the answer. The close is now
   self-tuning to Gemini's transcription lag; confirm on call 005 that
   the match lands *before* Gemini's reply before switching enforcement
   on.
3. **Agent self-repetition — cause found and fixed 2026-12-05.** The
   2026-12-05 call repeated a whole sentence about matching properties.
   `tool_invocations` showed `search_properties` run twice with identical
   arguments, and `check_calendar_slots` twice after it. Gemini batches
   parallel calls into one `toolCall` message and expects all responses
   back together; the orchestrator replied one at a time, so the model
   generated a turn per response. Fixed by buffering a batch and replying
   once. Confirm by ear, and via `batch_size` in the worker log.
4. **`transfer_to_human_agent`.** Cannot be tested until a second line
   exists — the DID cannot be its own transfer target.
5. **Calendar booking.** 422s by design until a real Google OAuth refresh
   token is stored. The *graceful degradation* is testable now; the booking
   is not.
6. **The connect greeting, against a real model.** Unit-tested that the
   kickoff turn is sent exactly once; *not* verified that Gemini responds
   to it with a greeting rather than reading the bracketed note aloud.
   Step 1 of the scripted call is the check, and it is free — it happens
   before you say a word.
7. **Hard-close recovery.** Session resumption only triggers on a graceful
   `go_away`. An abrupt close (as seen from a preview model) kills the call
   with no retry path.

---

## Rules that keep this honest

- **An unchecked `- [ ]` in a service's Definition of Done is a recorded gap,
  not an oversight.** Do not tick one without evidence.
- **Record what was run and when**, not what was intended: "Verified live
  2026-12-01, 36/36 passing" beats "tested".
- **A 200 is not a pass.** Assert on the payload.
- **Never claim a tier's result for the tier above it.** Passing unit tests
  says nothing about start-up; passing Tier 3 says nothing about SIP.
