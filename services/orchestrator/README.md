# PROP-105 / PROP-106 / PROP-206 / PROP-305 / PROP-501 / PROP-502 / PROP-503 / PROP-504: Orchestrator, Session Store, Telemetry, Vocal Filler, Cascaded Fallback & Human Transfer

Bridges a LiveKit room's caller audio to a Gemini Live session
(`../gemini-client/`): subscribes to the caller's track, forwards audio
to Gemini, publishes Gemini's spoken response back into the room.
`session_store.py` (PROP-106) gives it a place to look up which room a
`call_id` belongs to, in Redis, with automatic expiry. `telemetry.py`
(PROP-206) emits OpenTelemetry spans and structured JSON logs for the
call's lifecycle.

Neither PROP-106 nor PROP-206 had a directory assigned in the original
project scaffold — both are here rather than under `infra/` because
they're runtime logic the orchestrator itself owns and calls directly,
not a deployment/provisioning concern. (`infra/observability/` still
covers the *deployment* side — Grafana dashboards, an OTel collector — once
there's real infra to point at.)

## Telemetry (PROP-206)

`CallTelemetry` wraps one OTel span per call plus structured JSON logs
matching the Sprint Plan's exact schema (section 5): `correlation_id`
(call_id/session_id/tenant_id), `service`, `event`, `metrics`, `payload`.
Emits on: `call_started`, `caller_audio_subscribed`, `first_response_audio`
(with `response_latency_ms`), `turn_complete`, `interrupted`, `error`,
`call_ended` (with `call_duration_ms`).

**Honest scope note**: `response_latency_ms` measures time from the
agent's last `TurnComplete` to its next `AudioChunk` — an approximation of
per-turn response latency, not the plan's precisely-defined TTFA
(`Timestamp(First Audio Byte Sent) - Timestamp(User Finished Speaking)`).
Gemini's Live API doesn't surface an explicit "user finished speaking"
timestamp to the client in the current integration. Refining this with
Gemini's `input_transcription`/`waiting_for_input` signals is a documented
future improvement, not implemented here.

Defaults to a console span exporter for local dev; set
`OTEL_EXPORTER_OTLP_ENDPOINT` to ship to a real collector once one exists
(Sprint 6 / PROP-603).

**Verified live** 2026-09-03 as part of the full orchestrator test: real
spans exported with correct `call_id`/`room_name` attributes and
`response_latency_ms` values, structured JSON logs matching the schema
exactly, `call_started`/`call_ended` both firing.

## Important finding from building this

Inspecting the installed `livekit` (rtc) SDK directly (same approach as
`../gemini-client/`) turned up something that changes how PROP-103 gets
used: `rtc.AudioStream.from_track(..., sample_rate=16000)` and
`rtc.AudioSource(sample_rate=24000, ...)` do **real resampling inside
LiveKit's own media engine** — confirmed live, not just from docs (see
Testing below). So this orchestrator talks to Gemini's native
16kHz-in/24kHz-out directly and never touches raw G.711 bytes.

**`../audio-pipeline/`'s custom G.711/resampler is correct and tested, but
isn't wired in here** — LiveKit's SIP bridge plus this SDK's rate-converting
AudioStream/AudioSource already cover 8kHz↔16kHz end to end, and stacking a
second (lower-quality, linear-interpolation) resampler on top would only
hurt audio quality for no benefit. It stays available for any future path
that touches raw G.711 outside LiveKit (e.g. a non-LiveKit fallback stack).

## Cascaded fallback & health monitor (PROP-501/502)

`_switch_to_fallback()` swaps `self._gemini` from the primary
`GeminiLiveSession` to a `../fallback-pipeline/cascaded_session.py`
`CascadedFallbackSession` when `HealthMonitor` decides to (response
latency >1200ms, or 2 consecutive session errors) — see
`../fallback-pipeline/README.md` for the full design (why the fallback
implements the exact same `GeminiSessionLike` protocol, the "no tools
during fallback" scope decision, and how each of the three external
clients was verified against its real API with a fake key). Both
`health_monitor`/`fallback_session_factory` default to `None`, which
disables the fallback entirely — a session error just ends the call, as
it always did before this existed.

**Real bug caught building this**: reassigning `self._gemini` alone
doesn't redirect an already-running `_run_forward_gemini_audio_to_room`
task -- its `async for event in self._gemini.receive_events():` bound
one specific generator object at loop-start, from whichever session was
active *then*. `_forward_gemini_audio_to_room` is now a supervisor loop
that catches the resulting error, switches, and restarts the inner loop
fresh against the new session (`tests/test_fallback_switch.py` covers
this, including the case where both the caller-audio and Gemini-audio
forwarding tasks hit errors around the same time and try to switch
twice — idempotent, only one fallback session gets created).

## Lead qualification context (PROP-402)

`_handle_tool_call` threads two pieces of call-scoped context to the Tool
Router alongside every tool call, consumed by `update_lead_qualification`
and `book_site_visit` (`../tool-router/tools/`):
- `caller_phone_number` — captured from the SIP participant's
  `sip.phoneNumber` attribute when their track is first subscribed
  (`_capture_caller_phone_number`). **Not yet exercised against a real
  SIP call** (PROP-101/102 aren't deployed) — falls back to a synthetic
  `unknown-<room-name>` id so the tool never fails, but that's not a
  reusable real phone number. Real SIP deployment will need to confirm
  LiveKit actually sets that exact attribute key.
- `lead_id` — `None` until the first `update_lead_qualification` call in
  a given call returns one, then reused for every subsequent call so
  repeated BANT captures update the same `leads` row instead of creating
  a new one per field learned.

**Live-verified** 2026-09-04 (`tests/test_lead_qualification_live.py` —
text-only via `send_text`, no LiveKit room needed for this one, just a
running Tool Router + real Gemini API key): a real Gemini session, given
"My budget is around six hundred thousand dollars and I'm hoping to move
in the next month," correctly called
`update_lead_qualification(budget_max=600000, intent="buy",
timeline="immediate")` in the same turn it also searched listings, and
the Tool Router round-trip returned `priority: "high"`. Caught and fixed
a real bug in the process — the first two attempts silently exercised a
stale Tool Router process from before PROP-402 existed, so the tool was
never actually offered to Gemini; restarting it against current code is
what surfaced the real result.

## Interactive Vocal Filler (PROP-305)

`vocal_filler.py`'s `VocalFillerPlayer` masks slow tool calls (the plan's
>500ms threshold) with a pre-recorded filler clip ("Let me check our
active listings for you...") played directly onto the agent's LiveKit
track — bypassing Gemini entirely, since Gemini itself is synchronously
blocked awaiting the function response for the duration of the call and
has no "say something while you wait" affordance. `_handle_tool_call`
races a filler-start task against the real tool call: a fast (<500ms)
call never triggers any filler audio, a slow one does, and it's cut off
(mid-clip if needed) the instant the real result is ready, before
Gemini's real spoken answer starts. A caller barging in mid-filler
interrupts it exactly like any other agent speech (`_active_filler` is
tracked alongside `_agent_speaking` for this).

Clips are pre-recorded (`filler_audio/*.wav`, 24kHz mono PCM16, matching
`GEMINI_OUTPUT_RATE_HZ` — no resampling needed), not generated live: TTS
on the fly would itself take real time, defeating the purpose.

### Two clip sets

Filename prefix selects the set, because the two are played at different
moments and must say different things:

| Prefix | Played when | Delay | May say |
|---|---|---|---|
| `tool_` | a tool call is running long | `DEFAULT_FILLER_DELAY_SECONDS` (0.5s) | "let me check that" — the turn has already begun, so committing to an action is honest |
| `ack_` | Gemini has not started responding **at all** | `DEFAULT_ACK_DELAY_SECONDS` (1.2s) | only "mm-hmm" / "okay" — nothing is known yet about the answer, or even whether a tool is involved, so anything promising an action could turn out to be a lie |

The `ack_` set closes a gap the tool filler never covered. `tool_` audio
only ever masks latency *inside* a turn the agent has already started
speaking; the silences a caller actually notices come before that, in
Gemini's own time-to-first-audio — measured on real calls at 594ms at
best and 8.8s at worst (see §18 of the repo root's working notes). To a
caller, several seconds of nothing is indistinguishable from a dropped
call, and they start talking over the answer when it finally arrives.

`_start_ack_filler` arms on the **VAP sidecar's speech-offset event**.
It used to arm on the caller's `finished` transcript marker, on the
reasoning that it was the signal that already existed and the Fair
Housing filter already trusted it. The 2026-12-05 Tier 4 call proved
that marker **is never sent on `gemini-3.8-live`**, so neither the ack
filler nor the Fair Housing check had ever run once. The local detector
is both the signal that genuinely exists and the faster one — no server
round trip. It is disarmed by the first real audio frame, by
a tool call taking over with its own set, by barge-in (reactive or
predictive), or by Fair Housing enforcement — so a fast turn plays
nothing at all, and only one filler is ever armed on the AudioSource.

### Regenerating the clips

`generate_filler_clips.py` produces both sets in the call's own prebuilt
Gemini voice via a one-shot `send_text()` turn per phrase:

```bash
cd services/orchestrator
python generate_filler_clips.py            # uses $GEMINI_VOICE_NAME
python generate_filler_clips.py --kind ack
```

Re-run it whenever `GEMINI_VOICE_NAME` changes. It refuses to run against
Gemini's unnamed default voice, so the clips provably match the call.

The voice match used to be a documented non-issue — the original clips
were macOS `say`, audibly a different speaker, which was tolerable for
masking a ~1s DB query mid-turn. It stops being tolerable for `ack_`:
a stranger's voice answering you, then the real agent taking over, is
worse than the silence it replaced.

**Verified live** 2026-09-04 (`tests/test_vocal_filler_live.py`) against
a real LiveKit server: a fake tool call sleeping 1.5s produced real
filler audio frames on the caller's subscribed track (150 received,
`filler_played: true` in the structured log), cut off once the fake tool
result resolved. That run predates the `ack_` set, which has **not** yet
been exercised against a real call.

**Regenerated 2026-12-01** in `Charon` against `gemini-3.8-live`, all 8
clips. Contents verified by transcribing each WAV back: 7/8 matched the
intended phrase exactly. `ack_2.wav` ("Okay.", 0.40s) transcribed as
"It's entirely made up" — treated as a transcriber hallucination on
sub-second audio rather than a bad clip, since five words cannot fit in
0.40s, but it is the one clip to spot-check by ear.

`tests/test_vocal_filler.py` (8/8) covers play/no-play/cancel and the
two-set loading; `tests/test_ack_filler.py` (6/6) covers the ack's
arm/disarm lifecycle on the orchestrator.

## Opening the call, and not chopping the lead-in (2026-12-03)

Two defects heard on the Tier 3 WebRTC call of 2026-12-03, both fixed.
Neither was a model problem; both were ours.

**The agent never spoke first.** Gemini Live generates audio only in
response to input, and a connected SIP leg is not input — so nothing in
the session made the agent open the call. The caller heard silence until
they said something, which on a phone reads as a dead line. The greeting
had *always* been configured (`tenant_settings.greeting` →
`build_system_prompt(..., greeting=...)`), it just never had a turn to
land in.

Fixed by sending one short text turn (`GREETING_KICKOFF_TEXT`) the
moment the caller's audio track is subscribed. Three points worth
keeping:

- It is hooked to **track subscription, not `start()`** — that is the
  earliest moment somebody is provably on the line *and* able to hear a
  reply, and it covers both entrypoints without special-casing either.
  A real SIP caller is already in the room when the job is dispatched,
  so the start-up scan fires it immediately; a Tier 3 browser
  participant joins later and arrives via `track_subscribed`.
- It carries **no greeting wording of its own**. The system prompt
  already owns both the agency greeting and the TCPA AI disclosure;
  duplicating either here would let the two drift.
- It is **best-effort**. A session with no `send_text()` (the cascaded
  fallback has none) or a send that raises logs and moves on — the
  caller just speaks first, exactly as before. Never fail a call over a
  greeting.

Disable per call with `CallOrchestrator(greet_on_connect=False)`.

**The sentence before a tool result was cut off mid-word.** Heard as
*"let me pull up the details for that home—"* then straight into the
tool's answer. `_handle_tool_call`'s `finally` block called
`clear_queue()` unconditionally, to trim filler audio so it could not
run into Gemini's real response. But `clear_queue()` is
indiscriminate — it drops **everything** still pending, and on a fast
tool call (the common case: a DB query comfortably beats the 0.5s filler
threshold) no filler ever reached the queue, so the only thing it had to
drop was Gemini's own lead-in.

Fixed by gating the clear on `filler.played`. That flag now flips only
once a frame has actually been **accepted** by the `AudioSource`, not
merely when the delay timer fired — `capture_frame` back-pressures, so
"the timer went off" and "our audio is in the queue" are genuinely
different moments when the agent was already speaking.

`tests/test_call_opening.py` (8/8) covers both: greet-once, disabled,
no-`send_text`, failing-send; and clear-queue on/off for fast, slow and
failing tool calls.

## Backchannel cues (2026-12-03)

The short "mm-hmm" a human listener makes *while* the other person is
still talking. Without it the agent is perfectly, unnervingly silent
through a long caller turn, and callers start checking whether the line
is still up.

Reuses the `ack_*` clips and `VocalFillerPlayer`, with two additions:
`gain` (cues play at 45%, tucked *under* the caller -- at full volume a
cue reads as the agent trying to take the turn) and `should_play`, a
predicate re-checked **after** the delay rather than before it.

Keyed off VAD speech **onset**, not the transcript's `finished` marker
the ack filler uses: a listening cue has to land during the caller's
sentence, and `finished` by definition only arrives once it is over. It
arms on `speech_started`, and plays only if the caller is still going
`DEFAULT_BACKCHANNEL_DELAY_SECONDS` (4.0s) later -- so short answers
stay silent. At most one cue per utterance. Disarmed by `speech_ended`,
by the caller's VAD speech-offset event (the ack filler owns the gap
from there), by the agent starting to speak, and by Fair Housing enforcement.
`backchannel_delay_seconds=None` disables it.

**Needs a real call to judge, and one risk is worth watching**: on a SIP
leg with imperfect echo cancellation the caller's line can feed our own
cue back into their mic. The debounce added to the VAD the same day
(200ms minimum speech, see `../vap-sidecar/README.md`) covers blips
shorter than that, but an `ack_*` clip is longer -- so if false barge-ins
reappear specifically *after* a cue plays, this is the first suspect.
Not observed yet; stated because the mechanism is real, not because it
has happened.

`tests/test_backchannel.py` (9/9) covers arm/suppress/replace/disable and
that gain scaling cannot wrap a clipped sample into a click.

## Fair Housing enforcement (PROP-505)

When a caller's finished transcript matches the deterministic
Fair Housing filter (`../compliance/fair_housing_filter.py`),
`CallOrchestrator` clears queued Gemini audio, suppresses remaining
Gemini audio for that turn, and plays the bundled
`fair_housing_audio/fair_housing_redirect.wav` clip (24 kHz mono PCM16).
The playback is tracked, cancelled by barge-in/shutdown, and recorded in
the persisted call transcript after successful playback. Focused fake
audio tests cover detection boundaries, playback, suppression, and
interruption.

### Regenerating the clip — `generate_fair_housing_clip.py`

The clip was originally recorded with the local macOS `say` voice, and
measured **176 Hz** against Kore's 205-233 Hz in the committed `tool_*`
clips. Enforcing would have cut the agent off mid-sentence and answered
in a different speaker's voice, at the most sensitive moment in the
call. Its wording was also a third independent copy of a sentence that
lives in `fair_housing_filter.py` and `system_prompt.py`.

`generate_fair_housing_clip.py` renders it in the call's own prebuilt
Gemini voice, taking the text from `COMPLIANT_REDIRECT_RESPONSE` rather
than restating it, and refuses to run against Gemini's unnamed default
voice. Re-run it whenever `GEMINI_VOICE_NAME` changes or that constant
is edited.

It checks two things per render and retries on either:

- **Pitch**, against the median of the `tool_*` clips, the same
  reference `generate_filler_clips.py` uses for acks.
- **Wording**, by transcribing the rendered audio back and comparing it
  to the script. This is not belt-and-braces: the first real render
  passed the pitch check while saying *"That's a fair housing rule I
  have to follow."* **twice**. A clip that plays in place of the
  agent's own speech has to be checked for what it actually says, and
  a one-off listen does not scale to every voice change. The
  transcription step is best-effort — a 503 from the transcribe model
  skips the check with a warning rather than blocking regeneration.

**Not verified with live caller audio**: enforcement depends on the
caller-side utterance boundary, and `FAIR_HOUSING_ENFORCE` is off by
default while the filter runs in shadow mode. See
`../compliance/COMPLIANCE_AND_ESCALATION.md`.

**Unit-verified 2026-11-13**: 6 fake-audio tests cover finish gating,
redirect playback/persistence, suppression until turn end, and
interruption cancellation.

## Human transfer (PROP-503/504)

`transfer_to_human_agent` is a **local** tool — unlike every other tool
Gemini can call, it isn't fetched from the Tool Router's `/tools/schema`
(`build_gemini_tools()` in `orchestrator.py` merges it in directly),
because executing it needs direct LiveKit room/SIP admin access the Tool
Router doesn't have. `_handle_tool_call` special-cases it to dispatch
locally instead of forwarding to `self._tool_client`.

On call: (1) PROP-504's pre-transfer SMS goes to `BROKER_PHONE_NUMBER`
first, built by `pre_transfer_summary.py` from whatever's already in
memory — the caller's phone number, the transfer reason Gemini gave, the
most recent `update_lead_qualification` result (`_last_lead_snapshot`),
and the last few caller transcript lines — no extra DB round trip needed.
SMS failure doesn't block the transfer itself (best-effort, same
treatment as `book_site_visit`'s confirmation text). (2) The caller's SIP
leg is hard-transferred to the broker's phone via LiveKit's
`TransferSIPParticipant` API (`human_transfer.py`) — a blind/cold
transfer: the caller leaves this LiveKit room entirely, the AI's
involvement ends. This is the actual "SIP REFER" mechanism available in
an architecture that never terminates SIP itself (Twilio hands off to
LiveKit's SIP gateway, see `../../infra/livekit/`).

Both `lk_api` and `BROKER_PHONE_NUMBER` are optional — unset, transfer
replies to Gemini with a "not available" error rather than failing the
call, so a deployment without a configured broker number still works for
everything else.

**Not live-verified**: no real LiveKit SIP deployment with an actual
inbound caller to transfer exists yet (PROP-101/102 aren't deployed) —
same gap as everything else gated on real telephony infra.
`tests/test_human_transfer.py` mocks both the SIP transfer and the SMS
dispatch to verify the dispatch/degrade-gracefully logic (5/5 passing);
`tests/test_pre_transfer_summary.py` covers the summary text itself with
no mocks needed (6/6 passing).

## Setup

```bash
cd services/orchestrator
pip install -r requirements.txt
cp .env.example .env   # fill in GEMINI_API_KEY; LiveKit/Redis defaults match local dev
```

`main.py` adds `../gemini-client/` to `sys.path` itself at startup, so
`gemini_live_client` doesn't need to be separately installed or put on
`PYTHONPATH` by hand.

## Running a call

**Two entrypoints, sharing one implementation.** `call_session.py` holds
every bit of actual call-handling setup (session store, Tool Router
client, per-tenant branding, Gemini session, VAD, fallback factory, the
`CallOrchestrator` itself, and waiting for the call to end) — `main.py`
and `worker.py` differ only in *how a room gets connected* and *how
`tenant_id` gets resolved*, nothing else. Changing call behavior means
changing `call_session.py` once, not two places that can quietly drift
apart.

### Manual — one room, by hand

```bash
python main.py <room-name>
```

Connects to `<room-name>` as the agent, bridges it to Gemini, and runs
until the caller disconnects (or Ctrl+C). Useful for isolating one
specific test call without a real SIP trunk or dispatch rule in the way.
`TENANT_ID` (env var, default `"default"`) is fixed for the whole process.

**Verified live end-to-end** 2026-09-03 with real LiveKit, real Redis, and
a real Gemini API key (no telephony — a synthetic caller participant
stood in for the phone leg): the process joined the room, created its
Redis session, subscribed to the caller's audio track, and — when the
caller disconnected — cleanly cancelled its forwarding tasks, closed the
Gemini session, deleted the Redis session, disconnected from the room, and
exited. **Re-verified 2026-10-14 after the call_session.py refactor** —
identical result, 54/54 unit tests still pass.

### Auto-dispatch — the real production path (PROP-105 follow-up)

```bash
python worker.py dev
```

A long-running [LiveKit Agents](https://docs.livekit.io/agents/) worker
that registers itself with the LiveKit server and gets a job dispatched
to it automatically for every new inbound call — nobody runs this by hand
per call. Needs `livekit-agents` (in `requirements.txt`, a separate
package from `livekit`/`livekit-api` this codebase already used directly).

**Explicit dispatch, not automatic**: the worker registers with a
non-empty `agent_name` (`"propview-agent"`), which LiveKit's own docs
recommend over "dispatch to every new room" for anything beyond
prototyping. Something has to explicitly request this agent for a room —
for real inbound SIP calls, that's `../../infra/livekit/dispatch-rule.json`'s
`roomConfig.agents` entry, which must name the exact same agent name.

**Per-tenant resolution uses the inbound dialed number**: after connecting
to the room, the worker reads the SIP caller's `sip.trunkPhoneNumber`
attribute and resolves that E.164 number through the restricted platform
registry function. `worker.py` fails closed and ends the call if
`DATABASE_URL`, the dialed number, or an active mapping is unavailable;
it never falls back to `"default"`. `TENANT_ID` remains only for the
manual local `main.py` entrypoint. A single shared LiveKit dispatch rule
can serve multiple tenants; each DID is mapped through the Admin API's
platform phone-number endpoint (see `../../docs/AGENCY_ONBOARDING.md`).

At call start, `call_session.py` loads the tenant's voice, greeting,
agency name, broker transfer number, and SMS sender from
`tenant_settings`. Usage for the completed call and successfully sent
pre-transfer SMS is added to the tenant-scoped `usage_events` ledger.
Unset tenant settings can use the service `.env` values for local
development.

**API verified directly against the installed package, not assumed**:
the current shape is `AgentServer` + `@server.rtc_session(agent_name=...)`
+ `agents.cli.run_app(server)` — checked because older tutorials/docs
show a previous-generation `WorkerOptions(entrypoint_fnc=..., request_fnc=...)`
shape instead, which would not have worked against the version actually
installed here.

**Live-verified 2026-10-14**, no real telephony needed: a synthetic caller
joined a room and published audio; `lk.agent_dispatch.create_dispatch()`
requested `"propview-agent"` for that room with
`metadata='{"tenant_id": "dispatch-proof-tenant"}'` (standing in for what
a real SIP dispatch rule does automatically); the running `worker.py`
process picked up the job **with no one running `main.py` by hand** and
logged `Dispatched into room 'dispatch-proof-room' for tenant
'dispatch-proof-tenant'` — confirmed end to end via the structured
`call_started`/`caller_audio_subscribed`/`call_ended` telemetry, all
three correctly tagged with the dispatched tenant, not the default.

For local Redis: `brew install redis && brew services start redis` (or
`redis-server` directly). See `../../infra/redis/README.md` for cloud
deployment options.

## Testing

`tests/test_session_store.py` runs against a **real Redis instance** (not
mocked — the point is to verify actual TTL/expiry timing):

```bash
redis-server &   # or: brew services start redis
python -m pytest tests/test_session_store.py tests/test_transcript_store.py tests/test_orchestrator_barge_in.py -v
```

**Verified passing** 2026-09-03: all 7 cases, including a real 2.5s wait
to confirm TTL-based expiry and a touch()-refreshes-TTL check.


`tests/test_orchestrator_live.py` is a **live integration test**, not a
pytest unit test — it needs a real LiveKit server:

```bash
livekit-server --dev &
python tests/test_orchestrator_live.py
```

It uses a fake Gemini session (echoes audio back, no API key/cost needed)
to isolate and verify the LiveKit plumbing itself. **Verified passing**
2026-09-03 against `livekit-server --dev` (v1.13.6): two real participants
join a room, the caller publishes synthetic 8kHz audio, the orchestrator
correctly receives it resampled to 16kHz (confirmed via received chunk
sizes), and the caller correctly receives the echoed audio back at 24kHz
on the agent's published track. Real speech + real Gemini wasn't tested
together here since PROP-104's separate live test already validated the
Gemini side — the two aren't yet exercised in the same run.

`tests/test_predictive_barge_in_live.py` is the same kind of live test,
focused on PROP-202/203: real LiveKit server, real Silero ONNX VAD, a
real recorded-speech WAV as the "caller," and a fake Gemini that never
stops talking on its own (isolates the predictive path). **Verified
passing** 2026-09-04 — see the barge-in section above for the exact
result.

Auto-dispatch (`worker.py`) has no pytest suite — proving "does a job
really get pushed to a running worker automatically" needs a live LiveKit
server + a live worker process + a real dispatch request. The earlier
explicit-dispatch smoke test verified worker dispatch mechanics, but
used job metadata for tenant selection and does **not** verify the
Phase 2 dialed-number registry lookup. That lookup and fail-closed
behavior remain unverified against a live SIP participant; the local
environment also lacks the declared `livekit-agents` package for a
worker runtime test.

## Security controls (2026-12-11)

Control IDs are from `docs/security/tools/gen_control_matrix.py`. Every
behaviour change is listed here because each is audible on a call.

**Verified 2026-12-11**: against real local Postgres (propview_app role,
RLS) and real Redis: orchestrator 228/228 non-live tests passing (was 140),
compliance 161/161 (was 69), fallback-pipeline 19/19 unchanged;
`ruff@0.17.6 check services tests db` clean. **No live call** (LiveKit,
real Gemini, real SIP) has exercised any of this yet.

### System recordings — `system_clips.py`, `system_audio/`, `generate_system_clips.py`

Everything below that *speaks* plays a committed WAV, never model speech,
so the words are the same every time on either engine. The texts live in
`system_clips.py` (single source of truth); re-render with
`python generate_system_clips.py --voice <voice>` after any edit.

**Gap, stated plainly:** the committed clips are *interim* macOS `say`
renders (voice Samantha, `--engine say`), audibly a different speaker
from the agent. On 2026-12-11 the Gemini Live endpoint returned HTTP 404
for both `gemini-3.8-live` and `gemini-3.1-flash-live-preview` on the
available key, so the production-voice renders could not be made.
Re-run `generate_system_clips.py --voice Kore` (it transcribes each
render back and rejects wording drift, like the Fair Housing generator)
as soon as a working key exists. None of the clips names the agency:
names are per-tenant and a recording cannot carry one safely; the agent's
own greeting, which follows immediately, names it.

### Arabic calls (2026-12-17)

With `call_language = 'ar'` the opening notice plays in Arabic, then
English, and the consent record stores both versions. If either recording is
missing, neither plays and none is recorded. Other recordings and fillers
(`system_audio/ar/`, `filler_audio/ar/`) follow the language of the caller's
last sentence of two or more words. Gemini gets no language code on these
calls, because a code pins one language; the prompt limits it to the two.

    python -u generate_system_clips.py --voice Kore --language ar
    python -u generate_system_clips.py --language ar --verify   # wording check only
    python -u generate_filler_clips.py --voice Kore --language ar

On the cascaded fallback, Deepgram's Arabic model is single-language, so
English speech on an Arabic call is transcribed poorly there. No vendor
account was available to test it.

### PV-DISC-01: opening disclosure and consent log

- On the first caller audio track the orchestrator plays
  `opening_disclosure.wav` ("...you're speaking with an automated AI
  assistant, and this call is transcribed... privacy notice is available
  on request... ask to speak with a person at any time"). "Transcribed",
  not "recorded": no audio recording exists anywhere (no LiveKit egress).
- Then the greeting kickoff is sent (a variant telling the model the
  notice has played), then the existing 0.5s holdoff applies.
- After it plays, two `consent_records` rows (`recording`,
  `data_processing`; `verbal`, granted, `call_id`, evidence
  `{opening_version, played_at, path: gemini|fallback, disclosed}`) are
  written through `tenant_connection()`. A failed write is logged, never
  fatal. `OPENING_SCRIPT_VERSION` must be bumped with any wording change.
- A missing/invalid clip degrades to the old prompt-only disclosure,
  logs `opening_disclosure_unavailable` at ERROR, and writes **no**
  consent row.
- **Behaviour change:** callers hear ~14s of notice (interim clip
  length) before the agent greets them, and **caller audio is not
  forwarded to the model until it ends** -- a caller talking over the
  notice is not heard. The greeting now starts ~14s later than before.
- **Residual:** "continuing = consent" is the only consent signal. A
  spoken objection is detected heuristically (`consent_objection`
  compliance event, log) but triggers nothing; the caller can ask for a
  person (PV-DISC-03).
- Tests: `tests/test_disclosure_logged.py` (10), `tests/test_call_opening.py` (unchanged, 12).

### PV-PRIV-01: log redaction — `log_redaction.py`

Record factory installed by `call_session.py` redacts every log record in
the process (phones -> `<PHONE:hmac10>` keyed by `LOG_HASH_KEY`, emails,
card-like digit runs, SSNs), including exception text; `log_event`
payloads are redacted too. Call sites fixed: tool calls log name +
argument keys only; the Fair Housing shadow log has no utterance; the
worker's SIP attribute dump hashes values; participant identities
(`sip_+1...`) are redacted. Regex only: a bare **name** in free text is
not caught (residual) -- which is why the call sites stop logging values.
Tests: `tests/test_log_redaction.py` (16).

### PV-PRIV-03: Redis context minimisation — `conversation_context.py`

Lines are masked before `RPUSH` (Luhn card detector, regex phone/email,
then Presidio on a dedicated single worker thread, off the audio event
loop) and `CallOrchestrator.aclose()` deletes `call_context:<call_id>`
at call end; the 4h TTL remains only as a crash safety net. Presidio's
phone recognizer was found to *skip* 555-01xx numbers, hence the regex
pass first. Known over-masking: Presidio tags some place names as
PERSON ("North Austin"), same as the Postgres copy already did.
Redis AUTH/TLS is infra's (not done here).
Tests: `tests/test_conversation_context.py` (9, 3 new).

### PV-PRIV-05: card numbers — `../compliance/guardrails.py`

Luhn-valid 13-19 digit runs, as digits or spoken words, are masked in
every transcript copy (memory, Redis, Postgres, broker SMS) at
`_flush_transcript_buffer`, recorded as a `pci_card_number`
compliance_event, and the caller hears `pan_warning.wav` once per call
(replacing the model's reply to it). **Residual:** the audio already
reached the speech model; a number split across two utterances is not
joined. Tests: `../compliance/tests/test_pan_detection.py` (16),
`tests/test_caller_guardrails.py` (PAN cases).

### PV-AI-03 / PV-AI-07: input guardrail, Fair Housing enforcing

Heuristic prompt-injection patterns on finished caller utterances ->
`prompt_injection` compliance_event every hit; the 3rd hit
(`INJECTION_ESCALATE_AFTER`) transfers to the broker if configured,
otherwise plays `injection_steer.wav` in place of the model's reply.
**Behaviour change (PV-AI-07):** `FAIR_HOUSING_ENFORCE` now defaults to
**true** (was shadow mode) -- the caller-side filter's real-audio
verification is still outstanding, so a false positive now replaces a
legitimate answer. Set `false` to return to shadow mode.
Tests: `../compliance/tests/test_injection_guardrail.py` (51, incl. escalation/consent-objection phrases),
`tests/test_caller_guardrails.py` (9), `tests/test_utterance_delimiting.py` (13, 1 new).

### PV-AUTH-07: metrics/health server — `metrics.py`

Binds `127.0.0.1` by default (`METRICS_BIND_HOST` to override);
`POST /drain` is 403 unless the client is loopback or presents
`Authorization: Bearer $DRAIN_TOKEN` (constant-time compare; unset token
= loopback only). `worker_entrypoint.py` (the only caller, same
container) is loopback and also sends the token when set.
**Infra must:** set `METRICS_BIND_HOST=0.0.0.0` for the docker-compose
orchestrator, whose Prometheus scrapes it over the compose network
(otherwise scraping stops; the compose healthcheck uses 127.0.0.1 and
keeps working), and keep 9090 firewalled on GCE.
Tests: `tests/test_metrics.py` (18, 12 new, incl. a real-HTTP 403).

### PV-DISC-04: kill switch — `kill_switch.py`

Redis keys `propview:killswitch:global` / `propview:killswitch:tenant:{id}`
(presence = off; JSON `{reason,set_by,set_at}`) or `AI_KILL_SWITCH=1`.
Checked in `call_session.py` before any Gemini session is opened and
polled every `KILL_SWITCH_POLL_SECONDS` (5) mid-call. Disabled -> notice
clip, then transfer to the tenant broker number, else goodbye and the
room is deleted (hangs up the SIP leg). Redis unreachable -> **fail
open** with an ERROR log on every check. The Admin API writes the keys
(not this service). Tests: `tests/test_kill_switch.py` (15).

### PV-COST-01: call limits

`MAX_CALL_SECONDS` (default **1200**): warning clip ~60s before (waits
for a gap in the agent's speech), then transfer if a broker is
configured, else goodbye + hang-up. Silence: `IDLE_PROMPT_SECONDS`
(default **60**) with no caller *or* agent activity -> "Are you still
there?", then `IDLE_END_AFTER_PROMPT_SECONDS` (20) -> goodbye + hang-up.
**Behaviour change:** calls longer than 20 minutes, or with 80s of
mutual silence, now end. Not done: max turns, per-number/per-tenant
concurrency caps, daily minute budgets, alerts.
Tests: `tests/test_call_limits.py` (8).

### PV-PRIV-09: broker SMS — `pre_transfer_summary.py`

The pre-transfer SMS no longer contains transcript text (was: the
caller's last 3 lines, unmasked). It carries the caller's number, the
model's reason (regex-redacted, 200 chars max) and the structured lead
fields (intent/budget/timeline/priority). **Behaviour change** for
brokers. Tests: `tests/test_pre_transfer_summary.py` (7).

### PV-DISC-03: deterministic escalation

A finished caller utterance asking for a person ("talk to a real
person", "agent", "representative", "operator", ...) or keypad **0**
(LiveKit `sip_dtmf_received`) mutes the model, plays
`transfer_connecting.wav`, and transfers -- no model involvement. A
concurrent model `transfer_to_human_agent` call gets
`{"status": "transfer_in_progress"}`, never a second transfer. No broker
number -> nothing deterministic happens (the model answers as before);
a failed transfer hands the call back to the model. DTMF delivery has
**not** been verified on a real SIP trunk. Not built: voicemail/callback
capture when no broker or after hours.
Tests: `tests/test_deterministic_escalation.py` (9).

### PV-AI-10: fallback parity

All of the above runs in the orchestrator on the shared event
vocabulary, so the cascaded fallback gets the same opening, input and
output guardrails, and deterministic escalation -- the only route to a
person on the fallback, which has no tools.
Tests: `tests/test_fallback_parity.py` (4, real `CascadedFallbackSession`).

### PV-AI-04: output guardrail (light)

Finished agent utterances are checked for denial of AI status, prompt
leakage (phrases + an 8-word verbatim run of the system prompt with
quoted examples excluded; no canary, since the prompt is not this
service's), and prohibited claims (guaranteed appreciation, school
quality, neighbourhood steering, legal/tax advice) -> `output_*`
compliance_events. Only an AI-status denial gets a spoken correction
(`ai_identity_correction.wav`, at most 2 per call). The offending audio
has already been heard -- this records and corrects, it does not prevent.
Tests: `../compliance/tests/test_output_guardrail.py` (25), `tests/test_caller_guardrails.py`.

## Definition of Done (from Sprint Plan)

- [x] Orchestrator event loop connects LiveKit audio frames to Gemini.
- [x] Verified live against a real LiveKit server (fake Gemini session).
- [x] Redis session store: create/get/end/touch, verified against real
      Redis including actual TTL expiry timing (PROP-106).
- [x] `main.py` composes GeminiLiveSession + SessionStore + CallOrchestrator
      into one runnable process, verified live end-to-end (see above).
- [x] OpenTelemetry spans + structured JSON logs tracking call_id and
      per-turn response latency, verified live (PROP-206).
- [x] `tool_client.py` registers `../tool-router/`'s tools with Gemini and
      dispatches `ToolCallRequest` events to it, logging a
      `tool_execution_completed` structured event (plan section 5's exact
      schema) per call. **Live-verified** 2026-09-03: real text query →
      real `search_properties` call → real Postgres data → real spoken
      response, wired through `main.py`. Closes the "not yet registered
      as a Gemini tool" gap noted in the Tool Router's own README.
- [x] Speech transcription captured both directions (`TranscriptChunk`,
      `../gemini-client/`) and, on call end, PII-masked
      (`../compliance/pii_masking.py`, PROP-506) and persisted to
      `interactions.transcript` via `transcript_store.py` — the write path
      PROP-506's own README had flagged as missing. `DATABASE_URL` unset
      skips it entirely (safe no-op for local dev without Postgres).
- [x] Fair Housing matches in finished caller transcripts interrupt
      queued Gemini audio and play a pre-recorded redirect (PROP-505).
      Unit-tested; caller-side `finished` behavior still needs real-audio
      verification before claiming the detector fires for every call.
- [x] Structured `conversation_turns` and `tool_invocations` are PII-masked
      before Postgres writes. The call's in-process turn snapshot is
      persisted in full, independent of Redis's 200-line live context
      window; that window remains bounded for in-call use. The RLS-scoped
      backfill command for previously stored rows is
      `python mask_existing_conversation_pii.py --tenant-id <slug>` from
      this service directory, with `DATABASE_URL` set to the `propview_app`
      role. It must be run once per tenant.
- [x] Call outcomes only count successful booking/qualification tool
      invocations. Migration `010_conversation_outcome_values.sql`
      normalizes legacy `dropped`/`nurture` values to `unknown` and removes
      those unsupported outcomes from the schema.
- [x] **Verified passing 2026-11-13**: 29/29 focused orchestrator tests
      against real Postgres and Redis. The structured-conversation test
      confirms Redis retains only 200 lines while all 225 snapshot turns
      are persisted to Postgres.
- [x] Predictive barge-in (PROP-202/203/204): `../vap-sidecar/`'s Silero
      VAD runs in-process on every caller audio frame; a detected speech
      onset during agent playback clears the playout queue immediately,
      without waiting on Gemini's own server round-trip `Interrupted`
      signal. `_agent_speaking` tracks which source (VAP or Gemini) is
      "first" for a given interruption so both can coexist safely —
      `telemetry.record_interrupted(source=...)` tags which one fired.
      Set `ENABLE_PREDICTIVE_BARGE_IN=false` to disable and fall back to
      Gemini's reactive signal only. **Verified live** 2026-09-04
      (`tests/test_predictive_barge_in_live.py`) against a real LiveKit
      server: a real caller track publishing real recorded speech, real
      Silero ONNX inference, and a fake continuously-talking Gemini
      (isolates the predictive path from Gemini's own reactive signal) —
      `clear_queue()` fired within one 20ms audio frame of speech onset,
      and the `interrupted` OTel span event recorded
      `source="vap_predictive"`.
- [x] Interactive Vocal Filler masking tool-call latency >500ms
      (PROP-305) — see dedicated section above. Live-verified 2026-09-04.
- [x] SIP call transfer to a human broker (PROP-503) with a pre-transfer
      context SMS (PROP-504) — see dedicated section above. Not yet
      live-verified against real telephony (no SIP deployment exists).
- [x] Cascaded fallback (PROP-501) + health monitor (PROP-502) — see
      dedicated section above. Each external client (Deepgram/OpenAI/
      Cartesia) reached its real API with a fake key; the swap mechanism
      itself is unit-tested but not yet exercised against a real call.
- [ ] OTLP export to a real collector/Grafana once one exists (PROP-603).
- [ ] Verified with a real phone call once PROP-101/102 are deployed.
- [x] **Auto-dispatch on new inbound calls** (`worker.py`, 2026-10-14) — a
      LiveKit Agents worker (`livekit-agents`, registered with
      `agent_name="propview-agent"`) gets a job dispatched to it
      automatically; `main.py`'s explicit-room-name path is kept
      alongside it for manual single-call testing, not replaced. All
      shared call-handling logic extracted to `call_session.py` so the
      two entrypoints can't drift apart. Live-verified end to end (see
      the Auto-dispatch section above) — not yet exercised against a real
      SIP-originated call, since that needs PROP-101/102 deployed; the
      explicit-dispatch API used to prove this stands in for what a real
      SIP dispatch rule (`infra/livekit/dispatch-rule.json`, also updated)
      will trigger automatically once telephony exists.
- [x] PROP-204: barge-in truncates the interrupted speaker's transcript at
      chunk granularity (`_flush_transcript_buffer`, called from both the
      VAP predictive and Gemini reactive interrupt paths) and pushes it to
      a live Redis conversation-context window (`conversation_context.py`,
      new — distinct from `session_store.py`'s call_id→room mapping and
      `transcript_store.py`'s end-of-call Postgres persistence). Resetting
      the buffer on flush, not just appending, also closes a real bug a
      live stress run caught: without the reset, transcript chunks arriving
      after an interruption (Gemini's transcription stream runs
      "independent to the model turn," so this can happen) silently bled
      onto whatever the agent said next. **Live-verified** 2026-09-09
      (`tests/test_transcript_truncation_live.py`) against a real LiveKit
      call and real Redis: a fake Gemini streamed real `TranscriptChunk`
      deltas mid-utterance, a real caller speech recording triggered a
      predictive barge-in, and the truncated line landed correctly in both
      `_transcript_lines` and the real Redis store.
      Word-level truncation at the exact millisecond of interruption (the
      plan's literal wording) isn't achievable from this SDK's surface —
      Gemini's `output_transcription` streams text in chunks, not
      per-word timestamps (same honest-scope note `telemetry.py` already
      makes about TTFA) — so chunk granularity is what's actually
      implemented. Noted as a known limitation, not silently approximated.
- [ ] AEC3 (PROP-201): not implemented. This architecture never actually
      needs it — the caller is a SIP/PSTN participant and the agent is a
      separate LiveKit participant publishing its own track, so there's no
      local mic-hears-its-own-speaker loop for AEC to cancel (that's a
      browser-softphone problem). Real PSTN-side echo, if any, is the
      telco/SIP trunk's concern, not this service's. See
      `../vap-sidecar/README.md`.
- [x] Security controls 2026-12-11 (PV-DISC-01, PV-PRIV-01/03/05/09,
      PV-AI-03/04/07/10, PV-AUTH-07, PV-DISC-03/04, PV-COST-01) --
      unit/integration-tested against real Postgres/Redis, 228/228.
- [ ] System clips rendered in the production voice (interim macOS
      `say` renders committed; Gemini Live returned HTTP 404 on the
      available key 2026-12-11).
- [ ] Opening disclosure, kill switch, limits, DTMF-0 escalation and the
      guardrail clips heard on a real SIP call.
- [ ] Voicemail/callback capture when no broker is configured or after
      hours (PV-DISC-03 remainder).
- [ ] Arabic call heard end to end on real audio (so far: text-driven Gemini
      runs and unit tests only), with recordings checked by a native speaker.
