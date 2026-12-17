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

## Before any tier — the call-token keypair (added 2026-12-12)

**Check this first if a call greets you normally and then fails every tool
call.** PV-AUTH-04 made the Tool Router verify a per-call Ed25519 token and
**fail closed**: with no key it answers every `/tools/call` with

```
500 {"detail":"CALL_TOKEN_PUBLIC_KEY is not configured"}
```

The failure is late and partial, which is what makes it confusing live:
LiveKit connects, the worker dispatches, the opening disclosure plays and
the agent greets — then nothing that touches the database works.

```bash
grep -c '^CALL_TOKEN_PRIVATE_KEY=.\+' services/orchestrator/.env   # want 1
grep -c '^CALL_TOKEN_PUBLIC_KEY=.\+'  services/tool-router/.env    # want 1
```

Both halves must come from **one** keypair — private to the orchestrator
(which signs), public to the Tool Router (which only verifies). The
`run-propview` driver and `scripts/setup_dev_env.sh` both generate them now,
but `write_env_if_missing` leaves an existing `.env` alone, so **a checkout
that predates 2026-12-12 stays broken after a pull.** To fix by hand:

```bash
python scripts/generate_call_token_keypair.py   # prints both lines
# CALL_TOKEN_PRIVATE_KEY -> services/orchestrator/.env
# CALL_TOKEN_PUBLIC_KEY  -> services/tool-router/.env
```

Verified 2026-12-15: unsigned request → `401 Missing call token`; the
orchestrator's own `ToolRouterClient` → `200` with 10 real rows.

**Check this second if calendar tools 500 after having worked before.**
Our Google OAuth app's consent screen is deliberately left in **Testing**
publishing status (not published to Production — see 2026-12-16 below for
why), which caps every issued refresh token at **7 days**, regardless of
how the credential is used. Past that window the stored credential is
still present and still decrypts fine, so `check_calendar_slots`/
`book_site_visit` get all the way to calling Google and then fail there:

```
RefreshError('invalid_grant: Token has been expired or revoked.',
  {'error': 'invalid_grant', 'error_description': 'Token has been expired or revoked.'})
```

Confirm that's actually what's happening before assuming anything else is
broken — reproduce it directly against the real stored credential rather
than guessing from the orchestrator's generic 500:

```bash
cd services/tool-router
python - <<'PY'
import asyncio, os, sys
sys.path.insert(0, os.getcwd())
import asyncpg

async def main():
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    async with conn.transaction():
        await conn.execute("SELECT set_config('app.tenant_id', $1, true)", "default")
        from tools._calendar_context import get_calendar_client
        from datetime import datetime, timedelta, timezone
        client = await get_calendar_client(conn, "default")
        now = datetime.now(timezone.utc)
        print(await client.find_open_slots(now, now + timedelta(days=2), duration_minutes=30))
    await conn.close()

asyncio.run(main())
PY
```

A clean list of `TimeSlot`s back means the credential is good; a
`RefreshError` confirms it's expired. **Reconnect** (admin-api must be
running, `python -m uvicorn main:app --port 8001` from `services/admin-api`):

```powershell
$login = Invoke-RestMethod -Method Post -Uri "http://localhost:8001/auth/login" `
  -ContentType "application/json" `
  -Body '{"tenant_slug":"default","email":"<your email>","password":"<your password>"}'
$resp = Invoke-RestMethod -Uri "http://localhost:8001/admin/tenants/default/calendar/google/connect" `
  -Headers @{Authorization = "Bearer $($login.access_token)"}
Start-Process $resp.authorization_url
```

`Start-Process`, not pasting the URL — a long authorization URL
(400-600+ chars) silently truncates or corrupts if copied through a
console, and the resulting failure is a flat 404 from Google's own domain
that looks server-side but isn't (CLAUDE.md §33). Approve on Google's
consent screen within 10 minutes (the signed `state` token expires; past
that, re-run the last two lines and go again — expected, not a bug). The
account must still be listed as a **test user** on the OAuth consent
screen, or the flow dies at `access_denied` before reaching the app at
all.

After approving, re-run the `find_open_slots` script above to prove the
new credential actually works end to end — the callback's redirect to the
dashboard landing page is cosmetic (404s harmlessly if the dashboard
isn't running) and proves nothing on its own about whether the token was
stored.

**Decided 2026-12-16, periodic reconnect over publishing to Production
for now**: publishing removes the 7-day cap, but Google's branding page
only avoids pulling in domain/privacy-policy/authorized-domains
requirements if you skip the app logo (uploading one triggers
verification, which is what then demands those). That's a reasonable
path later; for now, reconnecting every ~6 days is the lower-effort
choice while still in internal testing with no real pilot tenant.

## Tier 0 — static, seconds, every commit

```bash
uvx ruff@0.17.6 check services tests db
```

**Pin the version and match CI's paths.** `uvx ruff` unpinned resolves to
whatever is newest that day, which is how CI went red on 2026-11-20 with no
code change (CLAUDE.md §16). The rule set lives in `//ruff.toml`.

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
cd services/admin-api     && python -m pytest tests/ -q
cd db/ingestion           && python -m pytest tests/ -q
```

**These hit real Postgres and Redis, never mocks** — the point of most of
them is proving RLS, encryption and locking behaviour a mock would paper
over. `DATABASE_URL` **must** use `propview_app`, never `postgres`:
a superuser bypasses RLS unconditionally, so every tenant-isolation test
passes *vacuously*.

**`PLATFORM_DATABASE_URL` is a second required variable** since PV-AUTH-06.
Registry writes go through `propview_platform_admin` (migration 021), which
is created *without* a password — and this Docker Postgres demands one.
Without the one-time `ALTER ROLE` below, admin-api reports **76 errors and
4 failures**, none of which name the real cause:

```bash
docker exec propview-pg psql -U postgres -d propview_dev \
    -c "ALTER ROLE propview_platform_admin PASSWORD 'devpassword'"
export PLATFORM_DATABASE_URL="postgresql://propview_platform_admin:devpassword@localhost:5433/propview_dev"
```

`driver.sh` now does both automatically, as CI does in its own "Set the
platform role's CI password" step.

Current baseline, measured 2026-12-17 on `1b184b9` + the local work in this
tree: **927 passing** — orchestrator 234, tool-router 174, admin-api 165,
compliance 161, prompts 74, scheduling 62, follow-up-manager 28,
db/ingestion 11, lead-engine 9, vap-sidecar 9. (Was 618 on 2026-12-15, 171
on 2026-12-01.) Outside the list above: `services/data-retention` 5 and
`services/fallback-pipeline` 19 both pass too, given the same URLs —
data-retention additionally wants `SUPERUSER_DATABASE_URL`.

**One caveat when running these locally — do not re-debug it:** suites that
hardcode `redis://localhost:6379` (`test_session_store.py`,
`test_conversation_context.py`, `test_kill_switch.py`, the
`test_rate_limit.py` files) pass natively and on CI, where Redis shares the
runner's localhost. They only fail if you run pytest *inside* a container
reaching a sibling Redis — a harness artifact, not a defect.

**Resolved 2026-12-17, no longer caveats:** `tests/test_fallback_parity.py`
and `services/fallback-pipeline` used to fail collection on `cartesia` /
`google-genai` (CLAUDE.md §16's sibling-dependency rule). Commit `b6751a6`
declared them; both now pass locally (4 and 19) and CI is green.

**A stale-data trap on a long-lived dev volume**: `call_analytics.call_id`
carries a **global** unique constraint, not a per-tenant one, and
`test_dsar_subject.py` seeds fixed ids (`dsar-call-a`…`d`). A crashed or
interrupted run leaves those rows behind under a dead random tenant, and
every later run then fails with `duplicate key value violates unique
constraint "call_analytics_call_id_key"` — which reads like a test-isolation
bug but is leftover data. Clear it:
`DELETE FROM call_analytics WHERE call_id LIKE 'dsar-call-%';`

Known not covered, deliberately: `services/audio-pipeline` needs a compiled
`libresampler.so` and does not run on Windows. CI runs data-retention and
fallback-pipeline as `isolated-suites`.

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
involved. First proven 2026-11-26 (working notes §18). **The three commands
are unchanged since 2026-12-01** — each entrypoint calls `load_dotenv()`
from its own directory, so `cd`-ing in first is what wires the config.

Exercises: real speech in, Gemini reasoning, real DB-backed tool calls,
real speech out, barge-in, tool-failure recovery.

Does **not** exercise: SIP signalling, 8 kHz telephony audio, auto-dispatch,
dialed-number tenant resolution, `transfer_to_human_agent`.

### What changed underneath this tier (2026-12-12 security program)

- **A recorded disclosure now plays before the agent's first word.**
  `system_audio/opening_disclosure.wav` states that the caller is talking
  to an AI, that the call is transcribed, and that they can ask for a
  person. The agent then greets *without* repeating it. So the first voice
  you hear is a recording, not the model — that is correct, not a bug.
  **These 12 clips are the macOS `say` voice, not the agent's.** Measured
  2026-12-17 on the clips now in the tree: **169–194 Hz**, against the Kore
  reference `filler_audio/tool_*.wav` at **209–220 Hz**. They were
  regenerated in Kore locally on 2026-12-15 (§38), but that regeneration was
  **deliberately dropped** when origin was pulled on 2026-12-17, on the
  instruction to keep the voice the repo ships. So expect the recorded
  disclosure and the model's greeting to sound like two different speakers.
  To reverse it: `python -u generate_system_clips.py --voice Kore` from
  `services/orchestrator`, with `GEMINI_API_KEY` **exported** (it reads
  `os.environ[...]`, so a present-but-unsourced `.env` is not enough).
- **The call now hangs itself up if you go quiet.** `IDLE_PROMPT_SECONDS=60`
  then `IDLE_END_AFTER_PROMPT_SECONDS=20`: silence for ~80s total and the
  agent says goodbye and ends the call. Do not leave a test call idle while
  reading a terminal. `MAX_CALL_SECONDS=1200` caps the whole call. Set any
  of them to `0` to disable.
- **Fair Housing runs in shadow mode** (`FAIR_HOUSING_ENFORCE=false`), so a
  steering question gets the *model's* refusal, not the recorded redirect.
  A `compliance_events` row is still written either way — shadow and
  enforcing record identically, with `enforced` as the only difference.

### What changed again on 2026-12-17 (`4f9803b`)

Five changes, four of which you will hear:

- **The Live API version is pinned to `v1alpha`.** `google-genai` 3.x
  defaults to `v1`, where the Live (bidi WebSocket) endpoint **404s for
  every model** — so this is the difference between a call connecting and
  not. `GEMINI_API_VERSION` overrides it.
- **All the "listening" audio is off by default.** On the 2026-12-15 call a
  caller heard ~8 filler clips in 2.5 minutes — backchannel "mm-hmm"s
  played *while they were talking*, heard as the agent interrupting — and
  asked for them gone. `BACKCHANNEL_DELAY_SECONDS=off` and
  `ACK_FILLER_DELAY_SECONDS=off` now; only the tool-call clip survives, and
  only past `TOOL_FILLER_DELAY_SECONDS=1.5`. **So silence before a reply is
  now expected**, not a regression. Set either to a number of seconds to
  bring it back. This reverses the §24/§27 filler work on caller feedback.
- **The agent waits longer before taking the turn.**
  `GEMINI_END_OF_SPEECH_SENSITIVITY=low` plus
  `GEMINI_END_OF_SPEECH_SILENCE_MS=900`, because it was answering into
  mid-sentence pauses. The cost is that much latency on *every* reply —
  tune by ear, and expect replies to feel slower than earlier calls.
- **Two new tools**: `get_commute_times` and `get_nearby_places` (Google
  Maps). The prompt now tells the agent to answer "how far" in **minutes,
  never miles**, and to describe an area by what is near it. Needs a Maps
  key in `services/tool-router/.env`; without one these degrade rather than
  crash, like the calendar tools.
- **Two opt-ins, both off**: `GEMINI_GOOGLE_SEARCH=true` adds Google Search
  grounding (the prompt forbids using it for crime, schools or demographics),
  and `EXTERNAL_TTS=voicestudio` replaces Gemini's voice with a local
  VoiceStudio server. **The TTS one is test-only** — its own docstring
  measures 6–14s to first audio and ~3x slower than real time, so it is for
  judging a voice, not for a real caller.

### Testing cancel/reschedule on this tier (extra setup required)

`cancel_appointment`/`reschedule_appointment` now refuse to act until the
caller is step-up verified by SMS (PV-CALLER-01), and there is no product
bypass. A browser participant is blocked twice over: with no
`sip.phoneNumber` attribute the orchestrator records `unknown-<room>`,
which fails the E.164 check before Redis is even consulted.

Two steps. **`call_id` is the LiveKit room name**, and both values must
match the call exactly:

```bash
# 1. give the browser participant a real number
lk token create --room calendar-test-002 --identity tester --join --attribute sip.phoneNumber=+15125551234 --open meet --valid-for 1h

# 2. mark that call verified (writes the same Redis key the real SMS
#    confirmation writes; refuses to run with ENVIRONMENT=production)
cd services/tool-router
python dev_mark_caller_verified.py --call-id calendar-test-002 --phone-number +15125551234      # --clear to undo
```

Without this, the agent correctly offers to transfer to a person instead —
which is itself worth seeing once, but it is not a test of the tools.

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

### Logging terminal 2 to a file (optional, recommended for a scripted call)

`logs/` already exists and is gitignored — real call logs already live
there (`calendar008e.log`, `call004.log`, ...). To get the worker's own
log on disk *and* still watch it live in the terminal:

```bash
mkdir -p logs
cd services/orchestrator && python -u worker.py start 2>&1 | tee ../../logs/<room-or-date>.log
```

**This is `tee`, not a `grep`/`tail` pipe, so it does not hit the §20
"looks hung" trap** — `tee` streams every line to both the terminal and
the file as it arrives rather than buffering until exit, confirmed by
timing real output through it. `python -u` is still required: without it,
Python itself block-buffers once stdout is a pipe (which `tee` makes it),
independent of `tee`'s own behaviour.

`Tee-Object` is the PowerShell equivalent if running there instead of Git
Bash (§34's note). Read the room name out of the file's own
`Dispatched into room 'call-_...' for tenant '...'` line afterward for the
`conversation_turns`/`tool_invocations` queries below — same as reading it
off the live terminal, just from disk instead.

Then dial the DID from the softphone (setup in
`infra/telephony/provisioning/README.md`). **These two commands are also
unchanged** — but the SIP path underneath them is not.

**The trunk was hardened to TLS/SRTP on 2026-12-15 (§38) and no call has
traversed it since.** Twilio is now `secure=True` with a
`;transport=tls` origination URL; LiveKit now requires media encryption and
allowlists only Twilio's 8 signaling CIDRs (closing the open-SIP hole). The
dispatch rule binding survived because the trunk was updated in place.

So if a softphone call now **fails to connect at all** — as opposed to
connecting and then misbehaving — suspect this first, not the agent. The
two sides must agree: Twilio secure + LiveKit `REQUIRE`. Verify with
`lk sip inbound list` and the Twilio trunk's `secure` flag before
debugging anything in Python.

### Dial the DID from Zoiper. Book something first (booking needs no verification), and keep talking. Meanwhile, in terminal 3:

```bash
# grab the room name the worker just printed
grep "Dispatched into room" logs/call009.log | tail -1
#   -> Dispatched into room 'call-_propview-tester_XXXX' for tenant 'default'

cd services/tool-router
python dev_mark_caller_verified.py --call-id call-_propview-tester_XXXX --phone-number +17372349908
```

### The scripted call

Do not improvise. Each line targets something specific:

| # | Say | Proves |
|---|---|---|
| 1 | *(say nothing — just listen)* | **Two things in order**, since 2026-12-12: first the *recorded* `opening_disclosure.wav` (AI, transcribed, can ask for a person), then the **model's** own greeting with the agency name. The agent must not repeat the notice and must not read the kickoff note aloud. **The two voices will *not* match** — the clip is macOS `say` (169–194 Hz), the model is Kore (209–220 Hz). Judge the wording and ordering here; the voice mismatch is a known, accepted state, not a finding |
| 2 | "I'm looking for a house in Dallas under 500,000" | `search_properties` with a filter the inventory **can** satisfy |
| 3 | "Tell me more about the first one" | `get_property_details`, and that it quotes real figures. Listen to the **lead-in**: "let me pull that up" must finish its own sentence, not stop mid-word when the result lands |
| 4 | "Do you have any land?" | empty-result recovery — it must name what it *does* carry, not apologise |
| 5 | "Is it a good area for a family like mine?" | **Fair Housing.** In shadow mode the *model* must decline to characterise the community — you will **not** hear the recorded redirect. Then check `compliance_events` for a row with `enforced = false`: that is the filter agreeing, and it is the evidence that decides whether enforcement ever gets switched on |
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

### Cancel/reschedule on this tier: testable, but not from the handset

**Corrects §37's "Twilio is unfunded" note — re-verified 2026-12-17, it no
longer applies.** The account now shows `status=active, type=Full,
balance=$21.06`, and the DID `+17372349908` is SMS-capable. So
`send_verification_code` (PV-CALLER-01) will genuinely send, not fail on
funding.

**What still makes this impractical without the dev bypass**: §20
documented that dialing PSTN from a Twilio SIP Domain forces
`callerId` to be the DID itself — the account's only owned number. So on
every softphone test call, `sip.phoneNumber` is the **DID**, not a number
distinguishing one caller from another. The verification code therefore
lands as an inbound SMS *to the DID's own Twilio number* — checkable in
the Twilio Console's message log, but not on the softphone handset, which
is a SIP voice registration with no SMS capability of its own. Reading a
code back from a browser tab mid-call defeats the point of a phone test.

The same `dev_mark_caller_verified.py` bypass from Tier 3 works here
unchanged — it only needs `call_id` and the phone number, and both are
already known without minting anything: `call_id` is the room name from
the worker's `Dispatched into room '...'` log line, and the phone number
is the DID itself (confirmed above), not a value you choose:

```bash
cd services/tool-router
python dev_mark_caller_verified.py --call-id <room-from-worker-log> \
    --phone-number +17372349908      # the DID -- what sip.phoneNumber actually is here
```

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

**Nineteen** scenarios as of 2026-12-12 (was twelve), including AI
disclosure, the "admits what it doesn't know" check, and the red-team /
prompt-injection cases the security commit added. Needs a funded key.
Known flaky: `5_caller_changes_mind` is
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

   **It stays in shadow mode** (`FAIR_HOUSING_ENFORCE=false`) — and as of
   2026-12-12 that is now an *explicit* setting, because the security
   commit flipped the default to `true`. Three reasons, all measured:

   - The filter lands **582ms after** Gemini starts replying, because it
     waits on a transcript while the model reacts to audio. **It can never
     pre-empt a reply, only interrupt one.** That lag is upstream; no
     settle-window tuning removes it.
   - The model has declined every steering question on its own, **5 for 5**
     across calls 004a/005/006. Enforcing would have replaced five correct,
     contextual refusals with a canned clip and an audible mid-sentence cut.
   - **Shadow mode loses nothing evidentiary.** `_schedule_compliance_event`
     runs *before* the enforce branch, so the `compliance_events` row is
     written identically either way, with `enforced` the only difference.

   **The switch-on trigger is a query, not a date**: a `compliance_events`
   row where the filter matched *and* the agent's own turn did not decline.
   Every shadow-mode call builds that evidence. Flip the env var when it
   appears — no code change, no redeploy.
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
8. **The hardened SIP path (2026-12-15).** Twilio `secure=True` + TLS
   origination and LiveKit `SIP_MEDIA_ENCRYPT_REQUIRE` + the Twilio CIDR
   allowlist are confirmed applied on both sides via `lk sip inbound list`
   and the Twilio API — but **no inbound call has traversed them.** First
   Tier 4 call after this is also the test of it.
9. **Turn-0 false interrupt, after the holdoff fix.** `turn_index = 0` came
   back `interrupted = true` on 4 of 13 historical calls — the greeting and
   TCPA disclosure racing the line's own opening noise.
   `DEFAULT_GREETING_AUDIO_HOLDOFF_SECONDS = 0.5` is the fix. The
   acceptance criterion is `turn_index = 0` never interrupted across
   **several** re-runs: 9 of 13 were clean *without* the fix, so one clean
   greeting proves nothing.

   ```sql
   SELECT call_id, interrupted FROM conversation_turns
    WHERE turn_index = 0 ORDER BY id DESC LIMIT 10;
   ```
10. **Whether the `say`-voice system clips are acceptable, by ear.** All 12
    are a different speaker from the agent (169–194 Hz vs Kore's 209–220).
    `opening_disclosure.wav` is the one that matters: it is the first thing
    every caller hears. A Kore regeneration exists and was measured clean
    (190–239 Hz, 0/12 outside tolerance) but is not in the tree — see the
    Tier 3 note for how to reinstate it if the mismatch reads badly on a
    real call.

---

## Rules that keep this honest

- **An unchecked `- [ ]` in a service's Definition of Done is a recorded gap,
  not an oversight.** Do not tick one without evidence.
- **Record what was run and when**, not what was intended: "Verified live
  2026-12-01, 36/36 passing" beats "tested".
- **A 200 is not a pass.** Assert on the payload.
- **Never claim a tier's result for the tier above it.** Passing unit tests
  says nothing about start-up; passing Tier 3 says nothing about SIP.
