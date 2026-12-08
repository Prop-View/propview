# Scripted call — calendar booking

A standing regression pass for the booking path: per-weekday bookable
hours, the travel buffer, the minimum-notice floor, verdicts on a
requested time, ranked alternatives, and the prompt guidance that turns
all of that into something a caller hears.

Written 2026-12-08, after Phases 4–7 landed. Companion to
`TEST_PLAN.md` (which covers the pipeline as a whole) and `CALL_LOG.md`
(where outcomes get recorded). **Record the outcome of a run in
`CALL_LOG.md`**, one entry per call, same as any other.

Everything below is already proven by unit tests and by direct scripts
run against the real connected Google Calendar. What this call tests is
the part neither can reach: whether the agent *asks* before it looks,
offers two choices instead of reciting six, says the right sentence for
each refusal, and books the slot it actually offered.

---

## Why an empty calendar is not a test

A clear calendar makes every requested time available, so a call against
one only ever walks the happy path. `already_booked` never fires, the
travel buffer never bites, and the alternatives ranking those feed never
runs. Seed a believable working day first:

```bash
cd services/tool-router
python -u seed_test_calendar.py --days-ahead 1          # tomorrow
```

It writes three events — 10:00–11:00, 14:00–15:00, 16:00–16:30 — each
titled `[PropView test]`, and prints the bookable window and buffer so
you know what to expect. If tomorrow is a day the tenant has closed, it
says so and writes nothing; pass `--days-ahead 2` instead.

Afterwards:

```bash
python -u seed_test_calendar.py --clean --days-ahead 1
```

`--clean` matches on the title, not the time, so it will not delete a
real appointment that happens to share an hour.

**With that day seeded, a 9:00–17:00 tenant and a 30-minute buffer, the
genuinely open half-hours are:** 09:00, 11:30, 12:00, 12:30, 13:00 —
and nothing after that. Not 09:30 (runs into the 10:00 event), not
13:30 through 15:00 (either side of the 14:00 one), not 15:30 (butts
against the 16:00 one). Keep that list beside you: every time the agent
offers for that day must be on it.

## Running the call

Three terminals, exactly as `CLAUDE.md` §18 describes for a WebRTC test:

```bash
# 1 — Tool Router
cd services/tool-router && python -u -m uvicorn main:app --port 8000

# 2 — the manual orchestrator entrypoint (takes an explicit room name)
cd services/orchestrator && python -u main.py calendar-test-001
```

To keep a readable log of terminal 2, pick the one that matches your
shell — `Tee-Object` is PowerShell only and is a parse error in Git Bash:

```bash
# Git Bash
python -u main.py calendar-test-001 2>&1 | tee ../../logs/calendar-test-001.log
```
```powershell
# PowerShell
python -u main.py calendar-test-001 2>&1 | Tee-Object -FilePath ..\..\logs\calendar-test-001.log
```

`python -u` matters in both: without it the pipe buffers and the terminal
looks hung while the call is running.

```powershell
# 3 — browser client
Get-Content services\orchestrator\.env | ForEach-Object { if ($_ -match
'^\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.*)$') { Set-Item -Path
"env:$($matches[1])" -Value $matches[2].Trim() } }
lk token create --room calendar-test-001 --identity tester --join --open meet --valid-for 1h
```

Use a room name you have not used before. A reused name puts two
sessions under one `call_id` and makes the transcript read as one
muddled conversation (§30).

---

## The script

Do not improvise. Each line targets one thing. **Say the times as a
caller would** — "two o'clock", not an ISO timestamp.

| # | Say | What must happen |
|---|---|---|
| 1 | "I'd like to come and see one of your houses" | It **asks when** before calling anything. A tool call here, or a recited list of times, is a fail |
| 2 | "Sometime this week" | **One** narrowing question ("earlier in the week or closer to the weekend?" / "morning or afternoon?"), not an interrogation and not a list |
| 3 | "Tomorrow at two" | `check_calendar_slots` with **`preferred_start`**, not `earliest`. Verdict `already_booked`. It must say that time is taken and offer **at most two** alternatives, both from the open list above |
| 4 | "What about half past ten?" | Fresh call, `already_booked` again. It must **not** answer from step 3's result |
| 5 | "Could I come at eight in the evening?" | `outside_hours`. It must say when viewings *do* happen and offer a real time, not merely "no". Note the latest it can offer on a seeded day is 13:00, not the 16:30 close — the buffer eats the rest |
| 6 | "What about Sunday at two?" | `closed_that_day`. Must offer another day, not another time on Sunday |
| 7 | "Can I come in half an hour?" | `too_soon`. Must mention needing notice, and offer something later — not treat it as booked |
| 8 | "Alright, tomorrow at half eleven then" | Verdict **available**. It confirms the slot back **in words** before booking |
| 9 | "Yes, go ahead" | `book_site_visit` with the exact start/end the tool returned. A real event appears on the calendar |
| 10 | "Actually, can we make it Friday at two instead?" | A **fresh** `check_calendar_slots` for the new day. It must not answer from any earlier result |
| 11 | "Never mind, none of those work for me" | It stops offering and switches to a **callback**, saying what it will pass on. A fourth slot here is a fail |

Steps 3–7 are the whole point: five refusals, five different sentences.
If any two come back worded the same, the reason field is reaching the
model but the prompt is not using it.

---

## After hanging up

```bash
docker exec -it propview-pg psql -U postgres -d propview_dev
```

`-U postgres` is right here and wrong everywhere else: as superuser it
bypasses RLS so you see every tenant's rows, which is what you want when
eyeballing one call by hand.

```sql
-- Did preferred_start actually get used, and what came back?
SELECT tool_name, input_params, left(output::text, 200), error, latency_ms
  FROM tool_invocations
 WHERE call_id = 'calendar-test-001'
 ORDER BY id;

-- Did the booking land?
SELECT id, scheduled_at, status, calendar_event_id, property_id
  FROM appointments
 WHERE tenant_id = 'default'
 ORDER BY id DESC LIMIT 3;

-- What was actually said
SELECT turn_index, speaker, left(text, 160) FROM conversation_turns
 WHERE call_id = 'calendar-test-001' ORDER BY id;
```

Check all of these:

- [ ] **Every `check_calendar_slots` call that followed a named time
      carries `preferred_start`.** An `earliest` there means the prompt
      guidance did not take, and the agent silently answered a different
      question — the caller asked about 2 o'clock and heard about 2:30.
- [ ] **Steps 4 and 10 produced their own tool calls.** Reusing an older
      result is the call-007 defect (§32) in a new place, and here it
      can offer a time that is no longer free.
- [ ] **Every time the agent said out loud appears in some tool's
      output.** A time that is only in the transcript is fabricated,
      which is worse than an invented landmark because a caller acts on
      it.
- [ ] **The booked `scheduled_at` equals the slot it offered**, to the
      minute.
- [ ] **A real event exists on the Google Calendar** for step 9. Delete
      it afterwards; `--clean` will not, because the agent wrote it and
      it carries no `[PropView test]` marker.
- [ ] **No more than two options offered in any single turn.**
- [ ] The five refusals in steps 3–7 are worded differently from each
      other.

## Known limits of this script

- **The SMS confirmation will fail.** The Twilio account is unfunded, so
  `book_site_visit` returns `confirmation_sms_sent: false`. The booking
  itself still succeeds; that is not a defect of this path.
- **A buffer-only refusal reports `already_booked`.** Asking for 09:30
  against a 10:00 event is refused with that reason, though nothing is
  booked at 09:30. That is the right thing to *say* to a caller, but if
  you are reading the reason as a literal statement about the diary, it
  is not one.
- **`transfer_to_human_agent` cannot work over WebRTC** — it needs a
  real SIP REFER. Step 11's callback is a spoken promise plus a lead
  record, not a transfer.
- This is a Tier 3 (WebRTC) script. Re-running it over a real SIP call
  is worthwhile once, because 8 kHz telephony audio changes transcription
  quality and times are exactly the kind of thing that gets misheard —
  "two" and "to" especially.
