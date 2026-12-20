"""
PROP-105: Orchestrator event loop connecting LiveKit audio frames to Gemini.

Verified against the installed livekit==1.1.17 (rtc) SDK's actual API
surface, same approach as services/gemini-client/.

Key finding from that inspection: `rtc.AudioStream.from_track(...,
sample_rate=16000)` and `rtc.AudioSource(sample_rate=24000, ...)` do real
resampling inside LiveKit's own media engine -- so this orchestrator talks
to Gemini's native 16kHz-in/24kHz-out directly and never touches raw
G.711 bytes itself. The custom codec in services/audio-pipeline/ is a
correct, tested building block, but it isn't wired in here: LiveKit's SIP
bridge + this SDK's rate-converting AudioStream/AudioSource already cover
that conversion end to end, and routing through a second (lower-quality)
resampler on top would only hurt audio quality. audio_resampler.py stays
available for anything that ever needs to touch raw G.711 directly
(e.g. a non-LiveKit fallback path in Sprint 5).
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable, Protocol

import asyncpg
from google.genai import types as genai_types
from livekit import api, rtc

import system_clips
from conversation_context import ContextLine, ConversationContextStore
from conversation_store import (
    ToolInvocationRecord,
    record_call_consent,
    record_compliance_event,
    save_conversation_data,
)
from db import tenant_connection
from log_redaction import redact_text, summarize_tool_args
from system_clips import SYSTEM_AUDIO_DIR, SystemClip, load_clip_pcm, play_pcm, wait_for_playout
from gemini_live_client import (
    AudioChunk,
    Interrupted,
    ToolCallRequest,
    ToolResponse,
    TranscriptChunk,
    TurnComplete,
)
from human_transfer import transfer_to_broker
from metrics import FALLBACK_SWITCHES, GUARDRAIL_EVENTS, HUMAN_TRANSFERS, TOOL_CALLS, TOOL_LATENCY_SECONDS
from pre_transfer_summary import build_pre_transfer_summary
from session_store import SessionStore
from telemetry import CallTelemetry, log_event
from tool_client import ToolRouterClient
from transcript_store import save_interaction
from vocal_filler import ACK_PREFIX, TOOL_PREFIX, VocalFillerPlayer
from external_tts import voicestudio_from_env

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vap-sidecar"))
from vap_processor import SpeechActivityDetector  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "compliance"))
from arabic_text import dominant_language  # noqa: E402
from fair_housing_filter import check_fair_housing  # noqa: E402
from guardrails import (  # noqa: E402
    OutputFinding,
    PromptLeakDetector,
    check_agent_output,
    detect_consent_objection,
    detect_escalation_request,
    detect_prompt_injection,
    mask_card_numbers,
)

sys.path.append(str(Path(__file__).resolve().parent.parent / "scheduling"))  # append, not insert(0) -- see tool-router/tools/_calendar_context.py
from sms_dispatch import SmsDispatchError, send_sms  # noqa: E402
from usage_metering import record_usage_event  # noqa: E402 -- also lives in services/scheduling

sys.path.append(str(Path(__file__).resolve().parent.parent / "fallback-pipeline"))
from health_monitor import HealthMonitor  # noqa: E402

logger = logging.getLogger("orchestrator")

GEMINI_INPUT_RATE_HZ = 16000
GEMINI_OUTPUT_RATE_HZ = 24000
AGENT_TRACK_NAME = "agent-voice"
FAIR_HOUSING_AUDIO_PATH = Path(__file__).resolve().parent / "fair_housing_audio" / "fair_housing_redirect.wav"
FAIR_HOUSING_FRAME_BYTES = GEMINI_OUTPUT_RATE_HZ * 20 // 1000 * 2

# PROP-503: a local tool -- not fetched from the Tool Router's /tools/schema
# like the others, since executing it needs direct LiveKit room/SIP admin
# access the Tool Router doesn't have. Dispatched locally in
# _handle_tool_call rather than forwarded over HTTP.
TRANSFER_TO_HUMAN_TOOL = genai_types.FunctionDeclaration(
    name="transfer_to_human_agent",
    description=(
        "Transfers the call to a human broker immediately. Call this the moment the caller "
        "explicitly asks for a person, a manager, or a human -- don't ask clarifying questions first."
    ),
    parameters_json_schema={
        "type": "object",
        "properties": {
            "reason": {"type": "string", "description": "Brief reason, e.g. 'caller asked for a human'"}
        },
    },
)
DEFAULT_FILLER_DELAY_SECONDS = 0.5  # plan's threshold for "tool calls expected to exceed 500ms"

# How long to let a caller sit in total silence after they stop speaking
# before playing a short acknowledgement. Deliberately looser than the
# tool-call threshold above: this fires on *every* turn, so a value too
# low makes the agent interject over its own fast replies. Measured
# first-audio latency on gemini-3.8-live runs ~0.6s at best, so 1.2s only
# triggers on turns that are genuinely slower than usual.
DEFAULT_ACK_DELAY_SECONDS = 1.2

# How long to wait after the caller stops speaking before treating their
# utterance as complete.
#
# Measured from the VAD's speech-offset, but **restarted by every caller
# transcript chunk that arrives after it**, so the wait self-tunes to
# however far behind Gemini's input transcription is running rather than
# assuming a fixed lag. On the 2026-12-06 call a fixed 0.6s was far too
# short: caller rows were flushed roughly a full exchange late, so the
# stored transcript reads as though the agent answered before it was
# asked, and the Fair Housing check -- which runs at that same moment --
# fired after Gemini had already replied.
#
# The delimiter used to be Gemini's own `finished` transcript marker.
# That marker never arrives on gemini-3.8-live -- proven on the
# 2026-12-05 Tier 4 call, where a whole conversation still persisted as
# two rows (every caller utterance in one, every agent utterance in the
# other) after a fix that made the client deliver the marker correctly
# if it were ever sent. Three features keyed off it and so had never
# once run: per-turn transcripts, the ack filler, and the Fair Housing
# check.
#
# The local VAD's speech offset is the signal that actually exists. It
# needs a settle window because transcription lags the audio: flushing
# the instant speech stops would cut the tail of the utterance and
# misattribute it to the next one. Cancelled if the caller resumes
# within the window, which is what makes a mid-sentence breath not a
# turn boundary.
DEFAULT_UTTERANCE_SETTLE_SECONDS = 0.6

# After a *predictive* barge-in, how long to keep dropping Gemini's audio
# while waiting for Gemini to notice the interruption itself.
#
# clear_queue() only discards frames already handed to LiveKit. Gemini
# keeps streaming the same turn until its own server-side VAD catches up,
# and those frames went straight back into the queue we had just emptied
# -- measured at 1450ms and 2200ms of agent speech continuing past the
# caller's interruption on the 2026-12-06 call, which is exactly the
# "it says a few more words" a caller hears.
#
# This is a backstop, not the usual exit. Suppression normally ends the
# moment Gemini confirms (its own Interrupted event), the turn completes,
# or -- the false-positive case -- the caller stops talking without
# Gemini ever agreeing, which releases it within a few hundred ms. A
# genuine barge-in means the caller keeps talking, so suppression lasts;
# a cough or a stray noise releases almost immediately. That asymmetry is
# what keeps a wrong prediction from muting a legitimate turn.
DEFAULT_BARGE_IN_SUPPRESS_TIMEOUT_SECONDS = 3.0

# Backchannel: the short "mm-hmm" a human listener makes *while* the
# other person is still talking. Without it the agent is perfectly,
# unnervingly silent through a long caller turn, and callers start asking
# "hello? are you there?".
#
# It fires at most once per caller utterance, only after the caller has
# been talking continuously for this long (a cue over a short question
# would be an interruption, not encouragement), and it re-checks at
# playback time that the agent has not meanwhile started speaking.
#
# Was 4.0s, which turned out to be far too conservative to ever fire: on
# the 2026-12-05 call no cue played once, because ordinary conversational
# turns ("I want to see a condo in a price range of 500k") run 2-3
# seconds. 2.5s still sits above a short question while actually
# reaching the long turns this exists for. Tune by ear, not by argument.
DEFAULT_BACKCHANNEL_DELAY_SECONDS = 2.5
# Tucked under the caller rather than level with them: at full volume a
# cue reads as the agent trying to take the turn.
BACKCHANNEL_GAIN = 0.45

# Gemini Live only generates audio in response to input, and a connected
# SIP leg is not input -- so with nothing sent, the agent sits silent
# until the caller speaks first. On a phone call that reads as a dead
# line: the caller says "hello?" into silence and only then gets greeted.
# One short text turn, sent the moment the caller's audio track is
# subscribed, starts the model's first turn. It deliberately carries no
# wording of its own: the system prompt already owns both the agency
# greeting and the TCPA AI disclosure, and duplicating either here would
# let the two drift apart.
GREETING_KICKOFF_TEXT = (
    "[The caller has just connected and has not said anything yet. "
    "Open the call now, in one short turn. Do not read this note aloud.]"
)

# Hold caller audio back for a moment after the greeting kickoff is sent.
#
# _start_forwarding_caller_audio used to send the kickoff and start
# streaming caller audio in the same breath. Gemini runs its own VAD on
# whatever we send it, and a freshly-connected leg is not silent --
# comfort noise, codec warm-up, a click. When that reached Gemini before
# its greeting turn was underway, Gemini flagged its *own* greeting as
# interrupted (`content.interrupted`, straight from the server -- never
# through our local VAD, so §23's debounce could not touch it) and the
# turn was flushed mid-sentence.
#
# Measured across 13 real calls in `conversation_turns`: turn_index 0
# came back interrupted on 4 of them. The decisive pair is `calendar-test`
# and `calendar-test-001` -- same day, same code, same machine, same
# browser client, one clean and one interrupted. Nothing differed but
# timing, which is what a race looks like.
#
# The cost is stated plainly: a caller who starts talking inside this
# window is not heard for its duration. That is the right trade only
# because it is the *opening* window -- the caller has just connected and
# nobody has said anything yet -- and because what it protects is the
# TCPA AI disclosure, which is the one turn in the call that must not be
# chopped. Set to 0.0 to restore the old behaviour exactly.
DEFAULT_GREETING_AUDIO_HOLDOFF_SECONDS = 0.5

# PV-DISC-01: sent instead of GREETING_KICKOFF_TEXT when the recorded
# opening disclosure (system_clips.OPENING) has just played, so the agent
# does not read the transcription/privacy notice out a second time. The
# AI disclosure itself stays in the agent's greeting too -- the system
# prompt requires it, and saying it twice is harmless where once
# missing is not.
GREETING_AFTER_OPENING_KICKOFF_TEXT = (
    "[The caller has just connected and has already heard a recorded notice "
    "that they are talking to an automated AI assistant, that the call is "
    "transcribed, and that they can ask for a person at any time. Do not repeat "
    "that notice. Open the call now, in one short turn. Do not read this note aloud.]"
)

# Appended to either kickoff on an Arabic call: the note itself is in
# English, and the model tends to answer in the language it was last sent.
ARABIC_KICKOFF_SUFFIX = " [Greet the caller in Arabic.]"

# PV-AI-03: the Nth prompt-injection match in one call escalates (human
# transfer if configured, otherwise a fixed steering announcement).
# Matches before that are recorded only -- the detector is a heuristic,
# and one odd sentence should not change the call.
DEFAULT_INJECTION_ESCALATE_AFTER = 3

# PV-AI-04: at most this many spoken AI-identity corrections per call.
MAX_AI_IDENTITY_CORRECTIONS = 2

# PV-COST-01 defaults (call_session.py reads the env overrides).
DEFAULT_DURATION_WARNING_LEAD_SECONDS = 60.0
DEFAULT_IDLE_END_AFTER_PROMPT_SECONDS = 20.0
CALL_LIMITS_TICK_SECONDS = 1.0


# Tools only some markets may use. The Tool Router refuses them elsewhere
# too; leaving them out of the schema means the model is never offered one.
MARKET_ONLY_TOOLS = {"record_marketing_consent": {"AE"}}


def build_gemini_tools(remote_tools: list[genai_types.Tool], market: str = "US") -> list[genai_types.Tool]:
    """Merges the Tool Router's remote tool schemas with locally-dispatched
    ones (just transfer_to_human_agent today) into the single list
    GeminiLiveSession(tools=...) expects, minus tools `market` may not use."""
    kept = []
    for tool in remote_tools:
        declarations = [
            declaration
            for declaration in (tool.function_declarations or [])
            if market in MARKET_ONLY_TOOLS.get(declaration.name, {market})
        ]
        if declarations:
            kept.append(genai_types.Tool(function_declarations=declarations))
    return [*kept, genai_types.Tool(function_declarations=[TRANSFER_TO_HUMAN_TOOL])]


class AudioChunkLike(Protocol):
    data: bytes


class GeminiSessionLike(Protocol):
    """Structural type for GeminiLiveSession -- lets tests substitute a fake."""

    async def send_audio(self, pcm16_bytes: bytes) -> None: ...
    async def send_end_of_audio(self) -> None: ...
    async def send_tool_response(self, call_id: str, name: str, response: dict) -> None: ...
    def receive_events(self): ...  # AsyncIterator[AudioChunk | TurnComplete | Interrupted | ToolCallRequest]

    # send_tool_responses(list[ToolResponse]) is optional: only sessions
    # that can emit a *batched* toolCall need it, and the cascaded
    # fallback session emits no tool calls at all. _reply_to_tool_batch
    # probes for it and degrades to one send_tool_response per call.


class CallOrchestrator:
    """Bridges one LiveKit room's caller audio to a Gemini Live session."""

    def __init__(
        self,
        room: rtc.Room,
        gemini_session: GeminiSessionLike,
        session_store: SessionStore | None = None,
        tool_client: ToolRouterClient | None = None,
        database_url: str | None = None,
        tenant_id: str = "default",
        vad_detector: SpeechActivityDetector | None = None,
        filler_delay_seconds: float = DEFAULT_FILLER_DELAY_SECONDS,
        ack_delay_seconds: float | None = DEFAULT_ACK_DELAY_SECONDS,
        lk_api: api.LiveKitAPI | None = None,
        broker_phone_number: str | None = None,
        sms_sender_number: str | None = None,
        health_monitor: HealthMonitor | None = None,
        fallback_session_factory: Callable[[], Awaitable[GeminiSessionLike]] | None = None,
        conversation_context: ConversationContextStore | None = None,
        greet_on_connect: bool = True,
        greeting_audio_holdoff_seconds: float = DEFAULT_GREETING_AUDIO_HOLDOFF_SECONDS,
        backchannel_delay_seconds: float | None = DEFAULT_BACKCHANNEL_DELAY_SECONDS,
        utterance_settle_seconds: float = DEFAULT_UTTERANCE_SETTLE_SECONDS,
        barge_in_suppress_timeout_seconds: float = DEFAULT_BARGE_IN_SUPPRESS_TIMEOUT_SECONDS,
        fair_housing_enforce: bool = True,
        opening_disclosure: bool = True,
        kill_switch_check: Callable[[], Awaitable[tuple[bool, str]]] | None = None,
        kill_switch_poll_seconds: float = 5.0,
        max_call_seconds: float | None = None,
        duration_warning_lead_seconds: float = DEFAULT_DURATION_WARNING_LEAD_SECONDS,
        idle_prompt_seconds: float | None = None,
        idle_end_after_prompt_seconds: float = DEFAULT_IDLE_END_AFTER_PROMPT_SECONDS,
        injection_escalate_after: int = DEFAULT_INJECTION_ESCALATE_AFTER,
        deterministic_escalation: bool = True,
        system_prompt_text: str | None = None,
        call_language: str = "en",
        market: str = "US",
    ):
        self._room = room
        # Tenant setting, fixed for the call. "ar" = Arabic and English.
        self._call_language = call_language
        self._market = market
        # Which of the two the caller is using right now. Only moves on an
        # "ar" call; it picks the language of recordings and fillers.
        self._spoken_language = call_language
        self._gemini = gemini_session
        # EXTERNAL_TTS=voicestudio (test mode): Gemini's audio is dropped and
        # its transcript is spoken by a local VoiceStudio server instead.
        self._external_tts = None
        self._session_store = session_store
        # PROP-204: None disables the live Redis context window entirely --
        # the in-memory _transcript_lines/_transcript_buffer below (and the
        # end-of-call Postgres persistence via transcript_store.py) work the
        # same either way, this only adds the mid-call, externally-readable
        # copy the plan's DoD names ("Redis context window").
        self._conversation_context = conversation_context
        self._tool_client = tool_client
        self._database_url = database_url
        self._tenant_id = tenant_id
        self._filler_delay_seconds = filler_delay_seconds
        self._ack_delay_seconds = ack_delay_seconds
        # PROP-503/504: both None disables transfer entirely -- transfer_to_human_agent
        # replies with an error to Gemini rather than raising, so a call
        # without transfer configured still degrades gracefully.
        self._lk_api = lk_api
        self._broker_phone_number = broker_phone_number
        self._sms_sender_number = sms_sender_number
        self._caller_identity: str | None = None
        self._last_lead_snapshot: dict | None = None
        # PROP-501/502: both None disables the cascaded fallback entirely --
        # a session error/latency spike just logs and (for errors) re-raises
        # as before. fallback_session_factory is a zero-arg async callable
        # (main.py builds one closing over the real API keys) returning an
        # already-entered CascadedFallbackSession-like object.
        self._health_monitor = health_monitor
        self._fallback_session_factory = fallback_session_factory
        self._fallback_session: object | None = None  # tracked separately so aclose() knows to __aexit__ it
        # None disables predictive barge-in entirely (e.g. lightweight unit
        # tests) -- Gemini's own reactive Interrupted signal still works
        # either way, this only adds the faster local path on top of it.
        self._vad = vad_detector
        self._telemetry = CallTelemetry(call_id=room.name, room_name=room.name, tenant_id=tenant_id)
        self._publish_source: rtc.AudioSource | None = None
        self._tasks: list[asyncio.Task] = []
        self._forwarded_track_sids: set[str] = set()
        self._transcript_lines: list[str] = []
        self._conversation_lines: list[ContextLine] = []
        self._transcript_buffer: dict[str, str] = {"caller": "", "agent": ""}
        self._call_started_at = time.monotonic()
        # Tracks whether the agent's audio is currently playing out, so a VAD
        # speech_started event only triggers a CLEAR_BUFFER when it's an
        # actual interruption (PROP-203) rather than every time the caller
        # speaks during their own turn.
        self._agent_speaking = False
        # Set only while a PROP-305 filler clip is playing during a slow
        # tool call, so a barge-in mid-filler can actually cancel it (see
        # _handle_predictive_speech_start) -- clear_queue() alone only
        # drops already-captured frames, it doesn't stop the filler's
        # capture loop from refilling the queue with the rest of the clip.
        self._active_filler: VocalFillerPlayer | None = None
        # Set while an ack_* clip is bridging the silence between the
        # caller finishing their sentence and Gemini starting to answer.
        # Kept separate from _active_filler so the tool-call filler's own
        # lifecycle (which owns that slot) stays exactly as it was.
        self._ack_filler: VocalFillerPlayer | None = None
        self._fair_housing_response_task: asyncio.Task | None = None
        self._suppress_gemini_audio = False
        # PROP-402: who's calling, and which lead row this call has already
        # created (so repeated update_lead_qualification calls within one
        # call update the same row instead of creating a new one per
        # field learned). Both threaded through to the Tool Router as
        # call-scoped context in _handle_tool_call, never exposed to
        # Gemini's function schema.
        self._caller_phone_number: str | None = None
        self._lead_id: int | None = None
        self._tool_invocations: list[ToolInvocationRecord] = []
        self._barge_in_count: int = 0
        self._call_transferred: bool = False
        # Whether the agent opens the call rather than waiting to be
        # spoken to. See GREETING_KICKOFF_TEXT.
        self._greet_on_connect = greet_on_connect
        self._greeting_sent = False
        # Only applied on the track that actually triggers the greeting.
        # See DEFAULT_GREETING_AUDIO_HOLDOFF_SECONDS.
        self._greeting_audio_holdoff_seconds = greeting_audio_holdoff_seconds
        # None disables backchannel cues entirely. See
        # DEFAULT_BACKCHANNEL_DELAY_SECONDS.
        self._backchannel_delay_seconds = backchannel_delay_seconds
        self._backchannel: VocalFillerPlayer | None = None
        # Responses accumulated for one batched `toolCall` message, held
        # back until the batch is complete -- see _handle_tool_call_event.
        self._pending_tool_responses: list[ToolResponse] = []
        self._utterance_settle_seconds = utterance_settle_seconds
        self._utterance_settle_task: asyncio.Task | None = None
        # Set while a predictive barge-in is waiting on Gemini to agree.
        # Distinct from _suppress_gemini_audio, which Fair Housing owns:
        # that one survives until the turn completes, this one is released
        # the moment the prediction is settled either way.
        self._barge_in_suppress_timeout_seconds = barge_in_suppress_timeout_seconds
        self._barge_in_pending = False
        self._barge_in_timeout_task: asyncio.Task | None = None
        # False between the VAD's speech-offset and its next onset. While
        # it is False, late-arriving transcript text still belongs to the
        # utterance that just ended.
        self._caller_speech_open = False
        self._caller_speech_ended_at: float | None = None
        # PV-AI-07 (2026-12-11): enforcing by default. Was shadow mode
        # (log only) because the filter had never run against real caller
        # audio; still overridable (FAIR_HOUSING_ENFORCE=false) for that
        # measurement. See _complete_utterance.
        self._fair_housing_enforce = fair_housing_enforce

        # ---- security controls (2026-12-11) ----
        # PV-DISC-01: recorded opening disclosure before any agent audio.
        # Caller audio is not forwarded until it has played (the gate
        # below), so the model cannot start a turn underneath it.
        self._opening_disclosure = opening_disclosure
        self._opening_started = False
        self._opening_done = asyncio.Event()
        if not opening_disclosure:
            self._opening_done.set()
        # True while ANY orchestrator-owned recording (opening, guardrail,
        # limit, kill-switch announcement) is being captured: model audio
        # is dropped rather than interleaved with it frame by frame.
        self._system_clip_playing = False
        self._system_clip_task: asyncio.Task | None = None
        # Set once the call is being handed off or ended by the
        # orchestrator itself; model audio is dropped for good from then.
        self._ai_audio_blocked = False
        self._terminal_action_started = False
        self._transfer_in_progress = False
        # Set when the orchestrator decides the call must end (kill
        # switch, limits). call_session.py waits on it and hangs up.
        self.call_end_requested = asyncio.Event()
        self.call_end_reason: str | None = None
        # PV-DISC-04
        self._kill_switch_check = kill_switch_check
        self._kill_switch_poll_seconds = kill_switch_poll_seconds
        # PV-COST-01
        self._max_call_seconds = max_call_seconds
        self._duration_warning_lead_seconds = duration_warning_lead_seconds
        self._duration_warning_played = False
        self._idle_prompt_seconds = idle_prompt_seconds
        self._idle_end_after_prompt_seconds = idle_end_after_prompt_seconds
        self._last_caller_activity = time.monotonic()
        self._last_agent_activity = time.monotonic()
        self._idle_prompted_at: float | None = None
        # PV-AI-03 / PV-DISC-03 / PV-PRIV-05 / PV-AI-04
        self._injection_escalate_after = injection_escalate_after
        self._injection_hits = 0
        self._deterministic_escalation = deterministic_escalation
        self._pan_warning_played = False
        self._ai_identity_corrections = 0
        self._prompt_leak_detector = PromptLeakDetector(system_prompt_text) if system_prompt_text else None

    async def start(self) -> None:
        self._telemetry.start()
        if self._session_store is not None:
            await self._session_store.create_session(call_id=self._room.name, room_name=self._room.name)

        self._publish_source = rtc.AudioSource(sample_rate=GEMINI_OUTPUT_RATE_HZ, num_channels=1)
        self._external_tts = voicestudio_from_env(self._publish_source, self._on_external_tts_speaking)
        if self._external_tts is not None:
            self._external_tts.start()
        track = rtc.LocalAudioTrack.create_audio_track(AGENT_TRACK_NAME, self._publish_source)
        await self._room.local_participant.publish_track(
            track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
        )

        # Register the listener *before* scanning for already-subscribed
        # tracks: the caller (e.g. a SIP participant) is typically already
        # in the room -- and may already have a subscribed audio track --
        # by the time this orchestrator joins and calls start(), since the
        # room is created by the inbound call itself. If we only listened
        # for future "track_subscribed" events, that already-subscribed
        # caller track would never fire one and we'd never forward their
        # audio to Gemini (one-way call: agent talks, never hears back).
        self._room.on("track_subscribed", self._on_track_subscribed)
        # PV-DISC-03: keypad 0 asks for a person. LiveKit's SIP bridge
        # forwards RFC 2833 DTMF to the room as this event.
        self._room.on("sip_dtmf_received", self._on_sip_dtmf)
        for participant in self._room.remote_participants.values():
            for publication in participant.track_publications.values():
                if publication.kind == rtc.TrackKind.KIND_AUDIO and publication.track is not None:
                    self._start_forwarding_caller_audio(publication.track, participant)

        self._tasks.append(asyncio.create_task(self._forward_gemini_audio_to_room()))
        if self._kill_switch_check is not None:
            self._tasks.append(asyncio.create_task(self._watch_kill_switch()))
        if self._max_call_seconds or self._idle_prompt_seconds:
            self._tasks.append(asyncio.create_task(self._enforce_call_limits()))

    def _on_track_subscribed(self, track: rtc.Track, publication, participant) -> None:
        if track.kind != rtc.TrackKind.KIND_AUDIO:
            return
        self._start_forwarding_caller_audio(track, participant)

    def _start_forwarding_caller_audio(self, track: rtc.Track, participant) -> None:
        # Guard against forwarding the same track twice -- it could show up
        # both in the start-up scan and in a near-simultaneous
        # "track_subscribed" event for the same track.
        if track.sid in self._forwarded_track_sids:
            return
        self._forwarded_track_sids.add(track.sid)
        # PV-PRIV-01: a SIP participant's identity embeds the caller's
        # number ("sip_+1..."), so it is logged redacted (phone hashed).
        logger.info("Subscribed to caller audio track from %s", redact_text(participant.identity))
        self._telemetry.record_track_subscribed(participant.identity)
        self._caller_identity = participant.identity  # needed for PROP-503's transfer_sip_participant call
        self._capture_caller_phone_number(participant)
        greeted = self._maybe_open_call()
        # Only the track that triggered the greeting waits. A second track
        # arriving later is not racing anything.
        holdoff = self._greeting_audio_holdoff_seconds if greeted else 0.0
        self._tasks.append(asyncio.create_task(self._forward_caller_audio_to_gemini(track, holdoff)))

    def _maybe_open_call(self) -> bool:
        """PV-DISC-01: play the recorded opening disclosure, then greet.

        Returns whether this track triggered the call's opening (and so
        should apply the greeting holdoff). Falls back to the plain
        greeting kickoff when the opening is disabled."""
        if not self._opening_disclosure:
            return self._maybe_greet_caller()
        if self._opening_started:
            return False
        self._opening_started = True
        self._tasks.append(asyncio.create_task(self._run_opening()))
        return True

    def _active_engine(self) -> str:
        return "fallback" if self._fallback_session is not None else "gemini"

    async def _run_opening(self) -> None:
        """Play the opening disclosure recording, log consent, then let
        the agent greet and release the caller's audio.

        Engine-agnostic by construction: the orchestrator plays the clip
        onto its own AudioSource, so a call that is already on the
        cascaded fallback hears exactly the same words (PV-AI-10)."""
        played = False
        try:
            clips = system_clips.opening_clips(self._call_language)
            recordings = [load_clip_pcm(SYSTEM_AUDIO_DIR / f"{clip.name}.wav") for clip in clips]
            opening_version = system_clips.opening_version(self._call_language)
            # All or nothing: half a bilingual notice is not the version
            # the consent record would claim was played.
            pcm = None if None in recordings else b"".join(recordings)
            if pcm is None or self._publish_source is None:
                # Never fail the call over a missing recording -- but this
                # is a compliance gap, so it is loud, and no consent row
                # is written for an opening that was not played. The
                # system prompt's own AI disclosure still applies.
                logger.error("Opening disclosure clip unavailable -- falling back to the prompt-only AI disclosure")
                log_event(
                    "opening_disclosure_unavailable",
                    self._room.name,
                    payload={"opening_version": opening_version},
                    level="ERROR",
                )
            else:
                self._system_clip_playing = True
                self._agent_speaking = True
                try:
                    await play_pcm(self._publish_source, pcm)
                finally:
                    self._system_clip_playing = False
                    self._agent_speaking = False
                played = True
                played_at = datetime.now(timezone.utc).isoformat()
                engine = self._active_engine()
                for clip in clips:
                    self._record_system_line(clip.text)
                log_event(
                    "opening_disclosure_played",
                    self._room.name,
                    payload={"opening_version": opening_version, "path": engine},
                )
                self._tasks.append(asyncio.create_task(self._record_opening_consent(played_at, engine)))
            self._mark_agent_activity()
            if self._greet_on_connect and not self._greeting_sent:
                send_text = getattr(self._gemini, "send_text", None)
                if send_text is None:
                    logger.info("Session exposes no send_text() -- skipping the connect greeting")
                else:
                    self._greeting_sent = True
                    await self._send_greeting_kickoff(
                        send_text, GREETING_AFTER_OPENING_KICKOFF_TEXT if played else GREETING_KICKOFF_TEXT
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 -- never lose a call over the opening
            logger.exception("Opening disclosure failed")
            self._telemetry.record_error("opening_disclosure", exc)
        finally:
            self._opening_done.set()

    async def _record_opening_consent(self, played_at: str, engine: str) -> None:
        """PV-DISC-01: the consent ledger entry for this call's opening.

        Verbal, implied by the caller continuing after the notice -- see
        COMPLIANCE_AND_ESCALATION.md for why an objection is not detected
        reliably. Best-effort: a failed write is logged, never fatal."""
        if not self._database_url:
            return
        try:
            await record_call_consent(
                self._database_url,
                self._tenant_id,
                self._room.name,
                purposes=("recording", "data_processing"),
                evidence={
                    "opening_version": system_clips.opening_version(self._call_language),
                    "played_at": played_at,
                    "path": engine,
                    "disclosed": ["ai_assistant", "transcription", "privacy_notice_on_request", "human_on_request"],
                },
            )
        except Exception:
            logger.exception("Failed to record opening consent for call %s", self._room.name)
            log_event("consent_record_failed", self._room.name, level="ERROR")

    def _maybe_greet_caller(self) -> bool:
        """Make the agent speak first.

        Hooked to the caller's audio track rather than to `start()`,
        because that is the earliest moment we know somebody is actually
        on the line *and* able to hear a reply. It covers both
        entrypoints without special-casing either: on a real SIP call the
        caller is already in the room when the job is dispatched, so the
        start-up scan fires this immediately; a browser participant
        (Tier 3) joins later and arrives via `track_subscribed`.

        Fires at most once per call -- a caller who publishes a second
        audio track must not be greeted twice.

        Returns whether a kickoff was actually scheduled, so the caller
        knows whether this track's audio needs holding back (see
        DEFAULT_GREETING_AUDIO_HOLDOFF_SECONDS).
        """
        if not self._greet_on_connect or self._greeting_sent:
            return False
        send_text = getattr(self._gemini, "send_text", None)
        if send_text is None:
            # The cascaded fallback session has no text-turn affordance.
            # Opening the call is worth having, not worth failing over.
            logger.info("Session exposes no send_text() -- skipping the connect greeting")
            return False
        self._greeting_sent = True
        self._tasks.append(asyncio.create_task(self._send_greeting_kickoff(send_text)))
        return True

    async def _send_greeting_kickoff(self, send_text, text: str = GREETING_KICKOFF_TEXT) -> None:
        if self._call_language == "ar":
            text += ARABIC_KICKOFF_SUFFIX
        try:
            await send_text(text)
            logger.info("Sent connect greeting kickoff -- agent opens the call")
        except Exception as exc:  # noqa: BLE001 -- never lose a call over a greeting
            logger.exception("Connect greeting failed; the caller will have to speak first")
            self._telemetry.record_error("greeting_kickoff", exc)

    def _capture_caller_phone_number(self, participant) -> None:
        # LiveKit's SIP bridge sets "sip.phoneNumber" on the SIP
        # participant's attributes (PROP-101/102, not yet deployed here --
        # so this is exercised so far only by tests that set it manually).
        # Falls back to a synthetic per-call id so update_lead_qualification
        # (PROP-402) always has *something* to key a contact record on --
        # not a reusable real phone number, a known limitation until real
        # telephony is wired up.
        if self._caller_phone_number is not None:
            return
        phone_number = getattr(participant, "attributes", {}).get("sip.phoneNumber")
        self._caller_phone_number = phone_number or f"unknown-{self._room.name}"

    async def _forward_caller_audio_to_gemini(self, track: rtc.Track, holdoff_seconds: float = 0.0) -> None:
        # PV-DISC-01: nothing the caller says reaches the model until the
        # opening disclosure has finished. The cost (stated in the
        # README): a caller talking over the notice is not heard.
        if self._opening_started:
            await self._opening_done.wait()
        if holdoff_seconds > 0:
            # Deliberately before the stream is opened, so these frames are
            # never delivered to us at all -- there is nothing to decide
            # whether to drop, and the local VAD never sees them either.
            logger.info("Holding caller audio %.2fs so the greeting is not interrupted", holdoff_seconds)
            await asyncio.sleep(holdoff_seconds)
        stream = rtc.AudioStream.from_track(track=track, sample_rate=GEMINI_INPUT_RATE_HZ, num_channels=1)
        try:
            async for event in stream:
                pcm16_bytes = bytes(event.frame.data)
                if self._vad is not None:
                    for speech_event in self._vad.process(pcm16_bytes):
                        self._mark_caller_activity()
                        if speech_event.kind == "speech_started":
                            self._on_caller_speech_started()
                            self._start_backchannel()
                        else:
                            self._stop_backchannel()
                            self._on_caller_speech_ended()
                await self._send_audio_with_fallback(pcm16_bytes)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Caller audio forwarding to Gemini stopped unexpectedly")
            self._telemetry.record_error("caller_audio_forwarding", exc)
            raise
        finally:
            await stream.aclose()

    async def _send_audio_with_fallback(self, pcm16_bytes: bytes) -> None:
        """PROP-502: a send_audio failure (the primary engine's connection
        dropped) is exactly the kind of error the health monitor should
        see. If it decides to trigger the cascaded fallback and the switch
        succeeds, this one chunk is simply dropped -- the next chunk goes
        to the new self._gemini automatically (looked up fresh each call,
        not captured in a local variable). If fallback isn't
        configured/available, re-raises so the caller's broader handler
        still logs and records it the same way it always has (crash-loud,
        matching pre-PROP-502 behavior with nothing to fall back to).

        A real bug PROP-40's live stress test caught: this used to
        re-raise whenever the switch didn't happen yet (below the health
        monitor's consecutive-errors threshold) too. That exception
        propagates out of _forward_caller_audio_to_gemini's `async for`
        loop entirely, killing that task for the rest of the call -- so a
        single transient failure, below the threshold, permanently
        silenced the caller before a second error ever had the chance to
        accumulate and actually trigger the fallback it was configured
        for. Now: when a health monitor IS configured, a sub-threshold
        error just drops this one chunk and lets the loop keep running --
        a genuinely dead connection keeps failing on the next chunks too
        and reaches the threshold; a transient blip loses one 20ms frame
        instead of the rest of the call."""
        try:
            await self._gemini.send_audio(pcm16_bytes)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if self._health_monitor is None:
                raise
            logger.exception("send_audio failed")
            self._telemetry.record_error("caller_audio_forwarding", exc)
            self._health_monitor.record_error()
            if self._health_monitor.should_fallback:
                await self._switch_to_fallback()

    async def _forward_gemini_audio_to_room(self) -> None:
        # A supervisor loop, not a single try/except: PROP-502's health
        # monitor can decide mid-call to switch self._gemini to the
        # cascaded fallback (_switch_to_fallback), but the `async for` in
        # _run_forward_gemini_audio_to_room below is bound to whichever
        # session's receive_events() generator was active when it started
        # -- reassigning self._gemini doesn't redirect an already-running
        # iterator. So on a session error that trips the fallback
        # threshold, this restarts the inner loop fresh against the (by
        # then already swapped-in) self._gemini instead of just dying.
        while True:
            try:
                await self._run_forward_gemini_audio_to_room()
                return  # the generator ended on its own -- nothing to restart
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Gemini audio forwarding to room stopped unexpectedly")
                self._telemetry.record_error("gemini_audio_forwarding", exc)
                if self._health_monitor is not None:
                    self._health_monitor.record_error()
                    if self._health_monitor.should_fallback and await self._switch_to_fallback():
                        continue
                raise

    async def _run_forward_gemini_audio_to_room(self) -> None:
        async for event in self._gemini.receive_events():
            if isinstance(event, AudioChunk):
                if self._suppress_gemini_audio or self._barge_in_pending:
                    # Dropped, not buffered: these frames belong to a turn
                    # the caller has already talked over. Letting them
                    # through is what refilled the queue clear_queue() had
                    # just emptied.
                    continue
                if self._system_clip_playing or self._ai_audio_blocked:
                    # An orchestrator recording owns the AudioSource (or
                    # the call is being handed off / ended). Interleaving
                    # model frames with it would garble both.
                    continue
                self._mark_agent_activity()
                # Gemini is speaking for real now -- the ack was only ever
                # a bridge across the silence before this moment.
                self._stop_ack_filler()
                latency_ms = self._telemetry.record_response_audio()
                if self._health_monitor is not None:
                    self._health_monitor.record_response_latency(latency_ms)
                    if self._health_monitor.should_fallback and await self._switch_to_fallback():
                        return  # this generator is bound to the OLD session -- the supervisor loop restarts against the new one
                if self._external_tts is not None:
                    continue  # spoken from the transcript instead (see TranscriptChunk below)
                self._agent_speaking = True
                frame = rtc.AudioFrame(
                    data=event.data,
                    sample_rate=GEMINI_OUTPUT_RATE_HZ,
                    num_channels=1,
                    samples_per_channel=len(event.data) // 2,
                )
                await self._publish_source.capture_frame(frame)
            elif isinstance(event, TurnComplete):
                logger.debug("Gemini turn complete")
                self._end_barge_in_suppression("turn_complete")
                self._complete_utterance("agent")
                self._suppress_gemini_audio = False
                if self._external_tts is not None:
                    # The external voice lags Gemini; it reports its own
                    # speaking state as it actually plays.
                    self._external_tts.flush()
                elif self._fair_housing_response_task is None or self._fair_housing_response_task.done():
                    self._agent_speaking = False
                self._telemetry.record_turn_complete()
            elif isinstance(event, Interrupted):
                # Gemini's own (reactive) barge-in signal -- arrives after a
                # server round trip. If the VAP sidecar already predictively
                # cleared the queue for this same interruption (see
                # _handle_predictive_speech_start), _agent_speaking is
                # already False here; clear_queue() is still safe to call
                # again (no-op on an already-empty queue).
                logger.info("Gemini turn interrupted (barge-in) -- clearing playout queue")
                self._telemetry.record_interrupted(source="gemini")
                self._barge_in_count += 1
                self._end_barge_in_suppression("confirmed_by_gemini")
                self._agent_speaking = False
                self._suppress_gemini_audio = False
                self._cancel_fair_housing_response()
                if self._external_tts is not None:
                    self._external_tts.cancel()
                self._publish_source.clear_queue()
                self._flush_transcript_buffer("agent", interrupted=True)
                self._stop_ack_filler()
                if self._active_filler is not None:
                    self._tasks.append(asyncio.create_task(self._active_filler.stop()))
            elif isinstance(event, ToolCallRequest):
                # The tool_* set is the correct filler for this wait, and
                # _handle_tool_call starts it -- drop the generic ack so
                # the two can never overlap on the same AudioSource.
                self._stop_ack_filler()
                await self._handle_tool_call_event(event)
            elif isinstance(event, TranscriptChunk):
                if (
                    self._external_tts is not None
                    and event.speaker == "agent"
                    and not (self._suppress_gemini_audio or self._barge_in_pending)
                    and not (self._system_clip_playing or self._ai_audio_blocked)
                ):
                    self._external_tts.feed(event.text)
                self._record_transcript_chunk(event)

    def _on_external_tts_speaking(self, speaking: bool) -> None:
        self._agent_speaking = speaking
        if speaking:
            self._mark_agent_activity()

    def _handle_predictive_speech_start(self) -> None:
        """PROP-203: the VAP sidecar detected caller speech onset locally --
        no round trip to Gemini needed. If the agent is mid-utterance, clear
        its playout buffer immediately rather than waiting for Gemini's own
        (reactive) Interrupted event, which only arrives after Gemini has
        itself processed enough caller audio to recognize the interruption.
        This is what gets barge-in under the plan's 80ms target."""
        # Unconditional and ahead of the early return below: a caller who
        # keeps talking past their own transcript's `finished` marker must
        # kill a pending ack, and that case does not set _agent_speaking.
        self._stop_ack_filler()
        if not self._agent_speaking:
            return  # caller speaking during their own turn, not an interruption
        logger.info("VAP predicted caller speech onset during agent playback -- clearing playout queue")
        self._telemetry.record_interrupted(source="vap_predictive")
        self._barge_in_count += 1
        self._agent_speaking = False
        self._begin_barge_in_suppression()
        self._cancel_fair_housing_response()
        if self._external_tts is not None:
            self._external_tts.cancel()
        self._publish_source.clear_queue()
        self._flush_transcript_buffer("agent", interrupted=True)
        if self._active_filler is not None:
            # A barge-in during PROP-305 filler audio: clear_queue() alone
            # only drops frames already handed to LiveKit -- the filler's
            # own capture loop would otherwise keep refilling the queue
            # with the rest of the clip. Cancel it too; _handle_tool_call's
            # `finally` clause still runs its own stop()/clear_queue() once
            # the tool call itself resolves, so this is safe to call twice.
            self._tasks.append(asyncio.create_task(self._active_filler.stop()))

    def _begin_barge_in_suppression(self) -> None:
        """Hold back Gemini's audio until the predicted interruption is
        settled. See DEFAULT_BARGE_IN_SUPPRESS_TIMEOUT_SECONDS."""
        self._barge_in_pending = True
        if self._barge_in_timeout_task is not None:
            self._barge_in_timeout_task.cancel()
        # Deliberately NOT in self._tasks: that list is in-flight work
        # aclose() awaits, and a 3-second timer would hold the teardown
        # open for its full duration. Cancelled explicitly instead, both
        # here and in aclose().
        self._barge_in_timeout_task = asyncio.create_task(self._expire_barge_in_suppression())

    async def _expire_barge_in_suppression(self) -> None:
        try:
            await asyncio.sleep(self._barge_in_suppress_timeout_seconds)
        except asyncio.CancelledError:
            return
        # Gemini never agreed and the caller never stopped. Rather than
        # mute the rest of the turn outright, let the audio through again
        # -- the caller hears the turn resume mid-sentence, which is the
        # behaviour before this existed, and strictly better than silence.
        self._end_barge_in_suppression("timeout")

    def _end_barge_in_suppression(self, reason: str) -> None:
        """Idempotent -- several outcomes race for the same prediction."""
        if self._barge_in_timeout_task is not None:
            self._barge_in_timeout_task.cancel()
            self._barge_in_timeout_task = None
        if not self._barge_in_pending:
            return
        self._barge_in_pending = False
        logger.info("Barge-in suppression released (%s)", reason)
        log_event(
            "barge_in_suppression_released",
            self._room.name,
            payload={"reason": reason},
        )

    def _start_backchannel(self) -> None:
        """Arm a listening cue for a caller who has settled into a long
        turn. Nothing plays unless they are still going after the delay,
        so short answers stay silent.

        Keyed off VAD speech onset rather than the transcript's `finished`
        marker (which the ack filler uses) because this must land *during*
        the caller's sentence, and the transcript marker by definition
        only arrives once it is over.
        """
        if self._backchannel_delay_seconds is None or self._publish_source is None:
            return
        self._stop_backchannel()
        cue = VocalFillerPlayer(
            self._publish_source,
            delay_seconds=self._backchannel_delay_seconds,
            prefix=self._filler_prefix(ACK_PREFIX),
            gain=BACKCHANNEL_GAIN,
            # The agent taking its turn during the wait turns a cue into
            # an interruption of the agent's own speech.
            should_play=lambda: not self._agent_speaking and not self._suppress_gemini_audio,
        )
        cue.start()
        self._backchannel = cue

    def _stop_backchannel(self) -> None:
        cue = self._backchannel
        if cue is None:
            return
        self._backchannel = None
        self._tasks.append(asyncio.create_task(cue.stop()))

    def _record_transcript_chunk(self, chunk: TranscriptChunk) -> None:
        # Transcription streams incrementally and "is independent to the
        # model turn" (Gemini's own docs) -- keep appending to a per-speaker
        # buffer, and flush it as one labeled line once `finished` marks
        # that utterance complete.
        self._transcript_buffer[chunk.speaker] += chunk.text
        if chunk.speaker == "caller" and chunk.text:
            self._mark_caller_activity()
        if (
            chunk.speaker == "caller"
            and chunk.text
            and not self._caller_speech_open
            # Only once a speech-offset has actually closed an utterance.
            # Without a VAD there is no offset, and the `finished` marker
            # below stays the only delimiter -- same behaviour as before.
            and self._caller_speech_ended_at is not None
        ):
            # Text for an utterance the VAD already closed. Gemini's input
            # transcription runs behind its audio, so this is the normal
            # path, not an edge case -- hold the close open until it stops
            # arriving.
            self._restart_utterance_settle()
        if chunk.finished:
            # Kept for the day Gemini starts sending this again, and for
            # any other session type that does. It is not relied on: see
            # DEFAULT_UTTERANCE_SETTLE_SECONDS.
            if chunk.speaker == "caller":
                self._stop_backchannel()
                self._cancel_utterance_settle()
            self._complete_utterance(chunk.speaker)

    def _on_caller_speech_started(self) -> None:
        """The caller began speaking.

        If the previous utterance was already closed by a speech-offset
        and its text has since arrived, flush it now -- otherwise this
        new speech appends to the same buffer and two turns merge into
        one row.

        The cost, stated plainly: a caller who pauses long enough
        mid-sentence for the VAD to call it an offset now gets two rows
        where they used to get one. That is a worse transcript than a
        merge in isolation, but far better than the alternative this
        replaces, where every caller row landed an exchange late and the
        compliance check fired after Gemini had already answered.
        """
        if not self._caller_speech_open and self._transcript_buffer["caller"]:
            self._complete_utterance("caller")
        self._caller_speech_open = True
        self._cancel_utterance_settle()
        self._handle_predictive_speech_start()

    def _on_caller_speech_ended(self) -> None:
        """The local VAD says the caller stopped. Arm the acknowledgement
        now -- it needs no text -- but give the transcript a moment to
        catch up before closing the utterance."""
        # The caller stopped and Gemini never agreed this was a barge-in,
        # so the prediction was most likely a cough, a stray noise, or a
        # backchannel of their own. Release immediately rather than
        # holding the agent silent for the full timeout: a real barge-in
        # keeps talking and so keeps its suppression.
        self._end_barge_in_suppression("caller_stopped_unconfirmed")
        self._caller_speech_open = False
        self._caller_speech_ended_at = time.time()
        self._start_ack_filler()
        self._restart_utterance_settle()

    def _restart_utterance_settle(self) -> None:
        """(Re)start the quiet window that closes the caller's utterance.

        Restarted by each transcript chunk that arrives after the caller
        has stopped, so the wait tracks the real transcription lag.
        """
        self._cancel_utterance_settle()
        self._utterance_settle_task = asyncio.create_task(self._settle_caller_utterance())

    def _cancel_utterance_settle(self) -> None:
        task = self._utterance_settle_task
        if task is None:
            return
        self._utterance_settle_task = None
        task.cancel()

    async def _settle_caller_utterance(self) -> None:
        try:
            await asyncio.sleep(self._utterance_settle_seconds)
        except asyncio.CancelledError:
            return  # the caller resumed -- one utterance, not two
        self._utterance_settle_task = None
        self._complete_utterance("caller")

    def _complete_utterance(self, speaker: str) -> None:
        """Close one speaker's utterance: flush it as its own turn, and
        for the caller run the compliance screen over the finished text.

        A no-op when nothing is buffered, so every delimiter that can
        fire for the same utterance (VAD offset, a late `finished`, a
        barge-in flush) is safe to call without checking."""
        completed_text = self._transcript_buffer[speaker]
        self._flush_transcript_buffer(speaker)
        if not completed_text or speaker != "caller":
            return
        if self._caller_speech_ended_at is not None:
            # How far Gemini's input transcription actually ran behind the
            # caller's audio. The settle window self-tunes to this, but it
            # is worth having the number on a real call rather than only
            # inferring it from transcript ordering afterwards.
            log_event(
                "caller_utterance_closed",
                self._room.name,
                metrics={"transcription_lag_ms": round((time.time() - self._caller_speech_ended_at) * 1000, 1)},
                payload={"chars": len(completed_text)},
            )
            self._caller_speech_ended_at = None
        self._screen_caller_utterance(completed_text)

    def _filler_prefix(self, prefix: str) -> str:
        # filler_audio/ar/ holds the Arabic set under the same names.
        return f"{system_clips.ARABIC_DIR}/{prefix}" if self._spoken_language == "ar" else prefix

    def _track_spoken_language(self, text: str) -> None:
        """Follow the caller between Arabic and English. One word ("OK",
        a building name) is not a switch -- the same rule the prompt gives
        the model, so recordings and agent stay in step."""
        if self._call_language != "ar" or len(text.split()) < 2:
            return
        self._spoken_language = dominant_language(text) or self._spoken_language

    def _residents_redirect(self, default_text: str) -> tuple[Path, str]:
        """Recording and wording of the "who lives there" refusal. Only an
        English call in the US cites US fair housing law."""
        if self._spoken_language == "en" and self._market == "US":
            return FAIR_HOUSING_AUDIO_PATH, default_text
        clip = system_clips.localized(system_clips.RESIDENTS_REDIRECT, self._spoken_language)
        return SYSTEM_AUDIO_DIR / f"{clip.name}.wav", clip.text

    def _screen_caller_utterance(self, raw_text: str) -> None:
        """Every deterministic check on one finished caller utterance, in
        priority order. Engine-agnostic: the cascaded fallback emits the
        same caller TranscriptChunks, so it gets the same screen
        (PV-AI-10).

        Everything below sees the card-masked text only (PV-PRIV-05)."""
        self._track_spoken_language(raw_text)
        text, card_count = mask_card_numbers(raw_text)
        if card_count:
            self._on_card_number_detected(text, card_count)

        # PV-DISC-03: a request for a person wins over everything else.
        if self._deterministic_escalation and detect_escalation_request(text):
            if self._start_deterministic_escalation("caller_request", "keyword"):
                return

        if detect_consent_objection(text):
            # Signal only -- see COMPLIANCE_AND_ESCALATION.md. The caller
            # was told they can ask for a person; the model can transfer.
            logger.warning("Caller objected to transcription/recording")
            log_event("consent_objection_detected", self._room.name, level="WARNING")
            self._schedule_compliance_event("consent_objection", "caller", text, enforced=False)

        injection = detect_prompt_injection(text)
        if injection is not None and self._on_prompt_injection(injection, text):
            return

        redirect = check_fair_housing(text)
        if redirect is None:
            return
        # Recorded in both modes -- the match happened either way, and
        # `enforced` is what differs. Scheduled rather than awaited:
        # this method is synchronous and on the transcript path, so a
        # slow database must not stall the call.
        self._schedule_compliance_event("fair_housing", "caller", text, self._fair_housing_enforce)
        if not self._fair_housing_enforce:
            # Shadow mode (FAIR_HOUSING_ENFORCE=false): record what it
            # *would* have done. PV-PRIV-01: the utterance itself is not
            # logged -- the masked copy is in compliance_events.
            logger.warning("Fair Housing match (shadow mode -- not enforcing), %d chars", len(text))
            log_event(
                "fair_housing_shadow_match",
                self._room.name,
                payload={"chars": len(text)},
                level="WARNING",
            )
            return
        self._stop_ack_filler()  # the redirect is the response; an ack on top would double-speak
        self._start_fair_housing_response(redirect)

    def _schedule_compliance_event(self, event_type: str, speaker: str, text: str, enforced: bool) -> None:
        self._tasks.append(
            asyncio.create_task(self._record_compliance_event(speaker, text, enforced, event_type=event_type))
        )

    def _on_card_number_detected(self, masked_text: str, count: int) -> None:
        """PV-PRIV-05. The transcript copies are already masked by the
        time this runs; what is left is to record it and, once per call,
        tell the caller to stop. The audio itself already went to the
        speech model -- that residual is accepted in the threat model."""
        logger.warning("Caller read out %d payment-card-like number(s); masked in transcript", count)
        log_event("guardrail_card_number_detected", self._room.name, payload={"count": count}, level="WARNING")
        self._schedule_compliance_event("pci_card_number", "caller", masked_text, enforced=not self._pan_warning_played)
        if not self._pan_warning_played:
            if self._start_system_clip(system_clips.PAN_WARNING, "pan_warning", cut_model_turn=True):
                self._pan_warning_played = True

    def _on_prompt_injection(self, label: str, text: str) -> bool:
        """PV-AI-03. Returns True if the call was steered or escalated
        (so lower-priority checks are skipped)."""
        self._injection_hits += 1
        escalate = self._injection_hits >= self._injection_escalate_after
        logger.warning("Prompt-injection pattern %r on caller utterance (hit %d)", label, self._injection_hits)
        log_event(
            "guardrail_prompt_injection",
            self._room.name,
            payload={"pattern": label, "hit": self._injection_hits, "escalated": escalate},
            level="WARNING",
        )
        self._schedule_compliance_event("prompt_injection", "caller", text, enforced=escalate)
        if not escalate:
            return False
        if self._start_deterministic_escalation("prompt_injection_repeat", "guardrail"):
            return True
        return self._start_system_clip(system_clips.INJECTION_STEER, "injection_steer", cut_model_turn=True)

    async def _record_compliance_event(
        self, speaker: str, text: str, enforced: bool, event_type: str = "fair_housing"
    ) -> None:
        """Best-effort: a compliance write must never drop a live call.

        A failure here is logged loudly because it means the record the
        broker would be shown is incomplete -- but the caller is still
        mid-sentence, and the structured log line already emitted is a
        usable fallback.
        """
        # PV-LOG-02: counted before the DB write so the alert still fires
        # when persistence is down. Labels carry no transcript text.
        GUARDRAIL_EVENTS.labels(self._tenant_id, event_type, "true" if enforced else "false").inc()
        if not self._database_url:
            return
        try:
            await record_compliance_event(
                self._database_url,
                self._tenant_id,
                self._room.name,
                speaker,
                text,
                enforced,
                event_type=event_type,
            )
        except Exception:
            logger.exception("Failed to persist compliance event for call %s", self._room.name)

    def _start_ack_filler(self) -> None:
        """Bridge the gap between the caller finishing a sentence and
        Gemini producing its first audio frame.

        The tool-call filler only ever covers latency *inside* a turn the
        agent has already begun. The longest silences a caller actually
        notices are before that: Gemini's own time-to-first-audio, which
        on a bad turn has been measured at several seconds with nothing
        audible at all. To a caller that is indistinguishable from a
        dropped call, and they talk over the answer when it finally
        arrives.

        Fires on the caller's `finished` transcript marker rather than on
        VAP speech-offset, because that marker is the same signal the
        Fair Housing filter already trusts for "the caller's utterance is
        complete". It costs a server round trip, so the clip lands a
        little later than a purely local detector would manage -- but it
        is the signal that already exists, and it is strictly better than
        the silence it replaces. Worth revisiting if VAP grows a
        trustworthy offset event.

        Cancelled by the first real audio frame, by a tool call taking
        over with its own clip set, by barge-in, or by Fair Housing
        enforcement -- so a fast turn plays nothing at all.
        """
        if self._publish_source is None or self._ack_delay_seconds is None:
            return  # None disables ack fillers entirely
        self._stop_ack_filler()  # never let two overlap on one AudioSource
        ack = VocalFillerPlayer(
            self._publish_source,
            delay_seconds=self._ack_delay_seconds,
            prefix=self._filler_prefix(ACK_PREFIX),
        )
        ack.start()
        self._ack_filler = ack

    def _stop_ack_filler(self) -> None:
        """Idempotent -- every cancel path calls it without checking, and
        several of them can fire for the same turn."""
        ack = self._ack_filler
        if ack is None:
            return
        self._ack_filler = None
        self._tasks.append(asyncio.create_task(ack.stop()))

    def _start_fair_housing_response(self, response: str) -> None:
        if self._fair_housing_response_task is not None and not self._fair_housing_response_task.done():
            return
        if self._ai_audio_blocked or self._system_clip_playing:
            # Another orchestrator recording (or a handoff) already owns
            # the audio; the model's reply is suppressed by it anyway.
            logger.info("Fair Housing redirect skipped: another announcement is playing")
            return
        if self._publish_source is None:
            raise RuntimeError("CallOrchestrator must be started before Fair Housing enforcement")

        logger.warning("Fair Housing steering question detected; replacing Gemini audio with compliant redirect")
        self._suppress_gemini_audio = True
        self._agent_speaking = True
        self._publish_source.clear_queue()
        self._flush_transcript_buffer("agent", interrupted=True)
        self._stop_ack_filler()
        if self._active_filler is not None:
            self._tasks.append(asyncio.create_task(self._active_filler.stop()))
            self._active_filler = None

        task = asyncio.create_task(self._play_fair_housing_response(response))
        self._fair_housing_response_task = task
        self._tasks.append(task)

    def _cancel_fair_housing_response(self) -> None:
        task = self._fair_housing_response_task
        if task is not None and not task.done():
            task.cancel()
        self._fair_housing_response_task = None

    async def _play_fair_housing_response(self, response: str) -> None:
        current_task = asyncio.current_task()
        audio_path, response = self._residents_redirect(response)
        try:
            source = self._publish_source
            if source is None:
                raise RuntimeError("Audio source is unavailable during Fair Housing response playback")
            with wave.open(str(audio_path), "rb") as audio_file:
                audio_format = (audio_file.getframerate(), audio_file.getnchannels(), audio_file.getsampwidth())
                if audio_format != (GEMINI_OUTPUT_RATE_HZ, 1, 2):
                    raise ValueError(f"Invalid Fair Housing response audio format: {audio_format}")
                audio_data = audio_file.readframes(audio_file.getnframes())

            for offset in range(0, len(audio_data), FAIR_HOUSING_FRAME_BYTES):
                frame_data = audio_data[offset : offset + FAIR_HOUSING_FRAME_BYTES]
                if len(frame_data) != FAIR_HOUSING_FRAME_BYTES:
                    break
                await source.capture_frame(
                    rtc.AudioFrame(
                        data=frame_data,
                        sample_rate=GEMINI_OUTPUT_RATE_HZ,
                        num_channels=1,
                        samples_per_channel=GEMINI_OUTPUT_RATE_HZ * 20 // 1000,
                    )
                )
            self._transcript_lines.append(f"Agent: {response}")
            line = ContextLine(speaker="agent", text=response, interrupted=False, timestamp=time.time())
            self._conversation_lines.append(line)
            if self._fair_housing_response_task is current_task:
                self._fair_housing_response_task = None
                self._agent_speaking = False
            if self._conversation_context is not None:
                await self._conversation_context.append_line(
                    self._room.name,
                    "agent",
                    response,
                    interrupted=False,
                    timestamp=line.timestamp,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Failed to play or record Fair Housing compliant response")
            raise
        finally:
            if self._fair_housing_response_task is current_task:
                self._fair_housing_response_task = None
                self._agent_speaking = False

    def _flush_transcript_buffer(self, speaker: str, interrupted: bool = False) -> None:
        """PROP-204: flush whatever's accumulated in one speaker's
        in-progress chunk buffer as one labeled line, and reset the buffer.

        Called both from the normal path (chunk.finished) and from both
        barge-in signals (interrupted=True) -- on a barge-in, whatever
        agent text had streamed in by that instant is the accurate
        chunk-granularity truncation (see conversation_context.py's
        docstring for why word-exact isn't achievable here). Resetting the
        buffer here, not just appending, is what stops a since-abandoned
        turn's later chunks (if Gemini's independent transcription stream
        keeps emitting any) from silently bleeding into whatever the agent
        says next.

        A no-op if the buffer is already empty -- safe to call from both
        interruption signals for the same barge-in (VAP predictive firing
        first, then Gemini's reactive Interrupted arriving after its own
        round trip) without double-flushing.
        """
        text = self._transcript_buffer[speaker]
        if not text:
            return
        # PV-PRIV-05: a card number never reaches the in-memory
        # transcript, the Redis context window, Postgres or the broker
        # SMS -- masked here, at the one place every line passes through.
        # Cleared before anything else: screening below can cut the
        # model's turn, which flushes this same buffer again.
        self._transcript_buffer[speaker] = ""
        text, _ = mask_card_numbers(text)
        label = "Caller" if speaker == "caller" else "Agent"
        suffix = " (interrupted)" if interrupted else ""
        self._transcript_lines.append(f"{label}: {text}{suffix}")
        line = ContextLine(
            speaker=speaker,
            text=text,
            interrupted=interrupted,
            timestamp=time.time(),
        )
        self._conversation_lines.append(line)
        if self._conversation_context is not None:
            self._tasks.append(
                asyncio.create_task(
                    self._conversation_context.append_line(
                        self._room.name,
                        speaker,
                        text,
                        interrupted=interrupted,
                        timestamp=line.timestamp,
                    )
                )
            )
        if speaker == "agent":
            self._screen_agent_utterance(text)

    # ------------------------------------------------------------------
    # Security controls (2026-12-11): output guardrail, announcements,
    # deterministic escalation, kill switch, call limits.
    # ------------------------------------------------------------------

    def _screen_agent_utterance(self, text: str) -> None:
        """PV-AI-04 (light). The audio for this utterance has already been
        heard by the time its transcript is complete, so this records the
        finding; the only spoken action is correcting a denial of AI
        status (PV-DISC-02), at most MAX_AI_IDENTITY_CORRECTIONS times."""
        findings = check_agent_output(text)
        if self._prompt_leak_detector is not None and self._prompt_leak_detector.leaks(text):
            if not any(finding.category == "prompt_leak" for finding in findings):
                findings.append(OutputFinding("prompt_leak", "verbatim_prompt_run"))
        for finding in findings:
            correct = (
                finding.category == "ai_identity_denial"
                and self._ai_identity_corrections < MAX_AI_IDENTITY_CORRECTIONS
            )
            logger.warning("Output guardrail: %s/%s on agent utterance", finding.category, finding.label)
            log_event(
                "guardrail_agent_output",
                self._room.name,
                payload={"category": finding.category, "label": finding.label, "corrected": correct},
                level="WARNING",
            )
            self._schedule_compliance_event(f"output_{finding.category}", "agent", text, enforced=correct)
            if correct and self._start_system_clip(
                system_clips.AI_IDENTITY_CORRECTION, "ai_identity_correction", cut_model_turn=True
            ):
                self._ai_identity_corrections += 1

    def _record_system_line(self, text: str) -> None:
        """An orchestrator recording is part of what the caller heard, so
        it belongs in the transcript exactly like the agent's own speech."""
        self._transcript_lines.append(f"Agent: {text}")
        line = ContextLine(speaker="agent", text=text, interrupted=False, timestamp=time.time())
        self._conversation_lines.append(line)
        if self._conversation_context is not None:
            self._tasks.append(
                asyncio.create_task(
                    self._conversation_context.append_line(
                        self._room.name, "agent", text, interrupted=False, timestamp=line.timestamp
                    )
                )
            )

    def _mark_caller_activity(self) -> None:
        self._last_caller_activity = time.monotonic()

    def _mark_agent_activity(self) -> None:
        self._last_agent_activity = time.monotonic()

    def _cut_model_audio(self) -> None:
        """Stop whatever the model (or a filler) is saying right now."""
        if self._publish_source is not None:
            self._publish_source.clear_queue()
        self._flush_transcript_buffer("agent", interrupted=True)
        self._stop_ack_filler()
        self._stop_backchannel()
        if self._active_filler is not None:
            self._tasks.append(asyncio.create_task(self._active_filler.stop()))
            self._active_filler = None

    def _start_system_clip(self, clip: SystemClip, reason: str, cut_model_turn: bool) -> bool:
        """Play a non-terminal announcement. Returns False (and plays
        nothing) if another announcement or a handoff already owns the
        audio -- never two recordings on one AudioSource."""
        if self._publish_source is None or self._ai_audio_blocked:
            return False
        if self._system_clip_task is not None and not self._system_clip_task.done():
            return False
        if self._fair_housing_response_task is not None and not self._fair_housing_response_task.done():
            return False
        if cut_model_turn:
            # Immediately, not when the clip task first runs: every frame
            # the model gets out before then is heard.
            self._suppress_gemini_audio = True
            self._cut_model_audio()
        task = asyncio.create_task(self._play_system_clip(clip, reason, cut_model_turn=False))
        self._system_clip_task = task
        self._tasks.append(task)
        return True

    async def _play_system_clip(self, clip: SystemClip, reason: str, cut_model_turn: bool) -> bool:
        spoken = system_clips.localized(clip, self._spoken_language)
        pcm = load_clip_pcm(SYSTEM_AUDIO_DIR / f"{spoken.name}.wav")
        if pcm is None and spoken is not clip:
            # English beats silence: both languages are in use on this call.
            pcm = load_clip_pcm(SYSTEM_AUDIO_DIR / f"{clip.name}.wav")
        else:
            clip = spoken
        if pcm is None or self._publish_source is None:
            log_event("system_clip_unavailable", self._room.name, payload={"clip": clip.name}, level="ERROR")
            return False
        if cut_model_turn:
            # Same contract as the Fair Housing redirect: the model's
            # current turn is replaced, not talked over, and stays muted
            # until it completes.
            self._suppress_gemini_audio = True
            self._cut_model_audio()
        self._system_clip_playing = True
        self._agent_speaking = True
        try:
            await play_pcm(self._publish_source, pcm)
        finally:
            self._system_clip_playing = False
            self._agent_speaking = False
            self._mark_agent_activity()
        self._record_system_line(clip.text)
        log_event("system_clip_played", self._room.name, payload={"clip": clip.name, "reason": reason})
        return True

    def _transfer_available(self) -> bool:
        return (
            self._lk_api is not None
            and self._broker_phone_number is not None
            and self._caller_identity is not None
        )

    def _on_sip_dtmf(self, sip_dtmf) -> None:
        digit = getattr(sip_dtmf, "digit", "")
        self._mark_caller_activity()
        if digit == "0" and self._deterministic_escalation:
            logger.info("Caller pressed 0 -- deterministic escalation")
            self._start_deterministic_escalation("caller_request", "dtmf")

    def _start_deterministic_escalation(self, reason: str, source: str) -> bool:
        """PV-DISC-03: hand the caller to a person without asking the
        model. Returns False when no transfer is possible (no broker
        number configured) -- the model, which heard the same request,
        then answers it as before."""
        if self._terminal_action_started or self._transfer_in_progress:
            return True
        if not self._transfer_available():
            logger.warning("Caller asked for a person (%s) but transfer is not configured for this call", source)
            log_event(
                "deterministic_escalation_unavailable",
                self._room.name,
                payload={"reason": reason, "source": source},
                level="WARNING",
            )
            return False
        self._begin_terminal_action()
        self._tasks.append(
            asyncio.create_task(
                self._announce_then_transfer(
                    system_clips.TRANSFER_CONNECTING, reason, source, end_call_on_failure=False
                )
            )
        )
        return True

    def _begin_terminal_action(self) -> None:
        self._terminal_action_started = True
        self._ai_audio_blocked = True
        self._cancel_fair_housing_response()
        if self._system_clip_task is not None and not self._system_clip_task.done():
            self._system_clip_task.cancel()
        self._cut_model_audio()

    async def _announce(self, clip: SystemClip, reason: str) -> None:
        # Announcements for a terminal action are not cut by barge-in:
        # the action happens regardless of what the caller says over it.
        self._ai_audio_blocked = True
        await self._play_system_clip(clip, reason, cut_model_turn=False)
        if self._publish_source is not None:
            await wait_for_playout(self._publish_source)

    async def _announce_then_transfer(
        self, clip: SystemClip, reason: str, source: str, end_call_on_failure: bool
    ) -> None:
        await self._announce(clip, reason)
        response = await self._perform_transfer(reason, source)
        if "error" not in response:
            return
        if end_call_on_failure:
            self._request_call_end(f"{reason}_transfer_failed")
            return
        # The caller asked for a person and the transfer failed: give the
        # conversation back to the model rather than leave dead air.
        self._terminal_action_started = False
        self._ai_audio_blocked = False

    async def _announce_then_end(self, clip: SystemClip, reason: str) -> None:
        await self._announce(clip, reason)
        self._request_call_end(reason)

    async def _end_or_transfer(
        self, transfer_clip: SystemClip, goodbye_clip: SystemClip, reason: str
    ) -> None:
        """Used by the kill switch and the duration cap: a person if one
        is configured, otherwise a polite goodbye."""
        if self._terminal_action_started:
            return
        self._begin_terminal_action()
        if self._transfer_available():
            await self._announce_then_transfer(transfer_clip, reason, "orchestrator", end_call_on_failure=True)
        else:
            await self._announce_then_end(goodbye_clip, reason)

    def _request_call_end(self, reason: str) -> None:
        if self.call_end_requested.is_set():
            return
        self.call_end_reason = reason
        logger.warning("Orchestrator is ending the call (%s)", reason)
        log_event("call_end_requested", self._room.name, payload={"reason": reason}, level="WARNING")
        self.call_end_requested.set()

    async def _watch_kill_switch(self) -> None:
        """PV-DISC-04: mid-call poll. The dispatch-time check lives in
        call_session.py; this catches a switch flipped during a call."""
        while not self._terminal_action_started:
            await asyncio.sleep(self._kill_switch_poll_seconds)
            try:
                disabled, reason = await self._kill_switch_check()
            except Exception:  # noqa: BLE001 -- the checker is meant not to raise; fail open if it does
                logger.exception("Kill switch check raised; continuing the call (fail-open)")
                continue
            if disabled:
                logger.error("Kill switch active mid-call (%s) -- handing the call off", reason)
                log_event("kill_switch_triggered", self._room.name, payload={"reason": reason, "when": "mid_call"}, level="ERROR")
                await self._end_or_transfer(
                    system_clips.KILL_SWITCH_TRANSFER, system_clips.KILL_SWITCH_GOODBYE, "kill_switch"
                )
                return

    async def _enforce_call_limits(self) -> None:
        """PV-COST-01: maximum duration (warning, then wrap-up) and the
        silence timeout (prompt, then goodbye)."""
        while not self._terminal_action_started:
            await asyncio.sleep(CALL_LIMITS_TICK_SECONDS)
            if self._terminal_action_started:
                return
            now = time.monotonic()
            busy = (
                self._agent_speaking
                or self._system_clip_playing
                or self._active_filler is not None
                or not self._opening_done.is_set()
            )
            if self._max_call_seconds:
                elapsed = now - self._call_started_at
                if elapsed >= self._max_call_seconds:
                    log_event("call_limit_reached", self._room.name, payload={"limit": "max_duration"}, level="WARNING")
                    await self._end_or_transfer(
                        system_clips.DURATION_END_TRANSFER, system_clips.DURATION_END_GOODBYE, "max_call_duration"
                    )
                    return
                warn_at = self._max_call_seconds - self._duration_warning_lead_seconds
                # Waits for a gap in the agent's speech rather than
                # talking over it.
                if not self._duration_warning_played and elapsed >= warn_at and not busy:
                    if self._start_system_clip(system_clips.DURATION_WARNING, "duration_warning", cut_model_turn=False):
                        self._duration_warning_played = True
            if not self._idle_prompt_seconds:
                continue
            if busy:
                self._mark_agent_activity()
                continue
            last_activity = max(self._last_caller_activity, self._last_agent_activity)
            if self._idle_prompted_at is None:
                if now - last_activity >= self._idle_prompt_seconds:
                    if self._start_system_clip(system_clips.IDLE_PROMPT, "idle_prompt", cut_model_turn=False):
                        self._idle_prompted_at = now
                        log_event("idle_prompt_played", self._room.name)
            elif self._last_caller_activity > self._idle_prompted_at:
                self._idle_prompted_at = None  # the caller answered
            elif now - last_activity >= self._idle_end_after_prompt_seconds:
                log_event("call_limit_reached", self._room.name, payload={"limit": "idle"}, level="WARNING")
                self._begin_terminal_action()
                await self._announce_then_end(system_clips.IDLE_GOODBYE, "idle_timeout")
                return

    async def _handle_tool_call_event(self, call: ToolCallRequest) -> None:
        """Entry point from the event loop. Runs the tool; the reply is
        sent by _reply_to_tool_call, immediately or once the rest of the
        batch has run."""
        if call.batch_size > 1 and call.batch_index == 0:
            # A fresh batch. Drop anything stranded by a previous one --
            # an interruption or a session switch can abandon a batch
            # mid-flight, and those stale responses must never be sent
            # alongside this batch's (wrong call ids, wrong turn).
            self._pending_tool_responses = []
        await self._handle_tool_call(call)

    async def _reply_to_tool_call(self, call: ToolCallRequest, response: dict) -> None:
        """Hand one tool's result back to Gemini.

        A single-call `toolCall` message (the overwhelmingly common case)
        replies immediately, exactly as before. A *batched* message is
        held until every call in it has run, then answered in one send:
        the Live API expects all of a batch's responses together, and
        replying one at a time makes the model generate a turn per
        response. On the 2026-12-05 call that was audible as the same
        sentence spoken twice.
        """
        if call.batch_size <= 1:
            await self._gemini.send_tool_response(call_id=call.id, name=call.name, response=response)
            return

        self._pending_tool_responses.append(ToolResponse(call_id=call.id, name=call.name, response=response))
        if len(self._pending_tool_responses) < call.batch_size:
            return

        batch, self._pending_tool_responses = self._pending_tool_responses, []
        send_many = getattr(self._gemini, "send_tool_responses", None)
        if send_many is None:
            # A session that cannot batch (the cascaded fallback, or a
            # test fake) -- one at a time is still correct, just the
            # behaviour this method exists to avoid.
            logger.warning(
                "Session exposes no send_tool_responses() -- replying to a batch of %d one at a time",
                len(batch),
            )
            for reply in batch:
                await self._gemini.send_tool_response(
                    call_id=reply.call_id, name=reply.name, response=reply.response
                )
            return
        logger.info("Replying to a batch of %d tool calls in one message", len(batch))
        await send_many(batch)

    async def _handle_tool_call(self, call: ToolCallRequest) -> None:
        if call.name == "transfer_to_human_agent":
            # Dispatched locally, not through self._tool_client -- see
            # TRANSFER_TO_HUMAN_TOOL's comment, the Tool Router has no
            # LiveKit room/SIP admin access to act on this itself.
            await self._handle_transfer_to_human(call)
            return

        if self._tool_client is None:
            logger.warning("Tool call %r received but no tool_client configured -- ignoring", call.name)
            return

        # PV-PRIV-01: argument *values* are caller PII (name, phone,
        # email, budget) -- only the tool name and argument keys are logged.
        logger.info("Tool call: %s %s", call.name, summarize_tool_args(call.args))
        started_at = time.monotonic()

        # PROP-305: mask latency on slow tool calls (DB queries, calendar
        # lookups, ...) with filler speech, since Gemini itself is
        # synchronously blocked awaiting this response and can't generate
        # anything else in the meantime. Filler audio counts as the agent
        # "speaking" for barge-in purposes -- a caller talking over a
        # filler clip should interrupt it exactly like any other agent
        # speech (handled by the shared _agent_speaking flag).
        filler = VocalFillerPlayer(
            self._publish_source,
            delay_seconds=self._filler_delay_seconds,
            prefix=self._filler_prefix(TOOL_PREFIX),
        )
        filler.start()
        self._active_filler = filler
        self._agent_speaking = True
        try:
            result = await self._tool_client.call_tool(
                call.name, call.args, caller_phone_number=self._caller_phone_number, lead_id=self._lead_id
            )
            error = None
            if call.name == "update_lead_qualification" and "lead_id" in result:
                self._lead_id = result["lead_id"]  # subsequent calls this turn update the same row
                self._last_lead_snapshot = result.get("captured")  # PROP-504's pre-transfer summary uses this
        except Exception as exc:  # noqa: BLE001 -- always report back to Gemini, even on failure
            logger.exception("Tool call %s failed", call.name)
            result = None
            error = str(exc)
        finally:
            self._active_filler = None
            await filler.stop()
            # Trim the filler's tail so it can't run on into Gemini's real
            # response, which starts as soon as send_tool_response() below
            # returns -- but ONLY if filler audio actually reached the
            # queue. clear_queue() is indiscriminate: it drops everything
            # still pending, and on a fast tool call (the common case --
            # a DB query beats the 0.5s filler threshold) the only thing
            # pending is Gemini's own lead-in. Clearing unconditionally
            # chopped "let me pull up the details for that home" off
            # mid-word every single time, immediately before the tool
            # result was spoken. Observed on the 2026-12-03 Tier 3 call.
            if filler.played:
                self._publish_source.clear_queue()
            self._agent_speaking = False

        execution_time_ms = (time.monotonic() - started_at) * 1000
        self._tool_invocations.append(ToolInvocationRecord(
            tool_name=call.name,
            input_params=call.args,
            output_result=result,
            error=error,
            latency_ms=execution_time_ms,
            success=error is None,
        ))
        log_event(
            "tool_execution_completed",
            self._room.name,
            metrics={"execution_time_ms": round(execution_time_ms, 1), "filler_played": filler.played},
            # batch_size/batch_index tell a duplicate tool call in one
            # batched message apart from the model genuinely asking twice
            # -- the two look identical in the tool_invocations table.
            payload={
                "tool_name": call.name,
                **summarize_tool_args(call.args),
                "error": error,
                "call_id": call.id,
                "batch_size": call.batch_size,
                "batch_index": call.batch_index,
            },
            level="ERROR" if error else "INFO",
        )
        TOOL_CALLS.labels(tenant_id=self._tenant_id, tool_name=call.name, outcome="error" if error else "success").inc()
        TOOL_LATENCY_SECONDS.labels(tenant_id=self._tenant_id, tool_name=call.name).observe(execution_time_ms / 1000)

        response = {"error": error} if error else {"result": result}
        await self._reply_to_tool_call(call, response)

    async def _handle_transfer_to_human(self, call: ToolCallRequest) -> None:
        """PROP-503/504: dispatches the pre-transfer SMS to the broker
        (best-effort -- a failed SMS doesn't block the transfer itself,
        same reasoning as book_site_visit's confirmation SMS), then hands
        the caller's SIP leg off to the broker's phone via LiveKit's
        TransferSIPParticipant API. Degrades to a spoken-by-Gemini "not
        available" response rather than raising if transfer isn't
        configured for this call (lk_api/broker_phone_number/caller_identity
        all need to be set -- see __init__)."""
        reason = call.args.get("reason", "")
        if self._transfer_in_progress or self._terminal_action_started:
            # The orchestrator is already handing this caller off (e.g. a
            # deterministic escalation on the same request).
            await self._reply_to_tool_call(call, {"status": "transfer_in_progress"})
            return
        if not self._transfer_available():
            logger.warning("Transfer requested but not configured for this call -- lk_api/broker_phone_number/caller_identity missing")
            await self._reply_to_tool_call(call, {"error": "Human transfer is not available for this call"})
            return
        response = await self._perform_transfer(reason, "model")
        await self._reply_to_tool_call(call, response)

    async def _perform_transfer(self, reason: str, source: str) -> dict:
        """The one transfer implementation, for the model's tool call and
        for every deterministic trigger (PV-DISC-03 keyword/DTMF, PV-AI-03
        repeat, PV-DISC-04 kill switch, PV-COST-01 duration cap).

        Best-effort pre-transfer SMS to the broker first (a failed SMS
        does not block the transfer), then LiveKit's
        TransferSIPParticipant. Returns the response dict the model is
        given for a tool call."""
        if not self._transfer_available():
            return {"error": "Human transfer is not available for this call"}
        if self._transfer_in_progress:
            return {"status": "transfer_in_progress"}
        self._transfer_in_progress = True
        logger.info("Transfer to human agent requested (source=%s): %r", source, redact_text(reason))

        try:
            message_sid = await send_sms(
                self._broker_phone_number,
                build_pre_transfer_summary(self._caller_phone_number, reason, self._last_lead_snapshot),
                from_number=self._sms_sender_number,
            )
            if self._database_url is not None:
                try:
                    async with tenant_connection(self._tenant_id, self._database_url) as connection:
                        await record_usage_event(
                            connection,
                            self._tenant_id,
                            "sms",
                            message_sid,
                            metadata={"purpose": "pre_transfer"},
                        )
                except (asyncpg.PostgresError, OSError):
                    logger.exception("Pre-transfer SMS succeeded but its usage event could not be recorded")
        except SmsDispatchError:
            logger.exception("Pre-transfer SMS to broker failed -- proceeding with transfer anyway")

        try:
            await transfer_to_broker(self._lk_api, self._room.name, self._caller_identity, self._broker_phone_number)
            response = {"status": "transferred"}
            self._call_transferred = True
        except Exception as exc:  # noqa: BLE001 -- always report back to Gemini, even on failure
            logger.exception("SIP transfer to human broker failed")
            response = {"error": str(exc)}
            self._transfer_in_progress = False

        log_event(
            "call_transferred_to_human",
            self._room.name,
            payload={"reason": reason, "source": source, "error": response.get("error")},
            level="ERROR" if "error" in response else "INFO",
        )
        HUMAN_TRANSFERS.labels(tenant_id=self._tenant_id, outcome="error" if "error" in response else "success").inc()
        return response

    async def _switch_to_fallback(self) -> bool:
        """PROP-501/502: builds a fresh cascaded fallback session (via the
        factory main.py supplied) and makes it the active engine. Returns
        whether the switch actually happened -- callers use this to decide
        whether to retry/continue or give up and re-raise the original
        error, so a broken factory (or none configured) degrades to "the
        call just drops," never to a silent hang."""
        if self._fallback_session_factory is None:
            return False
        if self._fallback_session is not None:
            return True  # already switched (e.g. both forwarding tasks hit errors around the same time)

        logger.warning("Switching to cascaded fallback session (reason: %s)", self._health_monitor.trigger_reason)
        try:
            new_session = await self._fallback_session_factory()
        except Exception:
            logger.exception("Failed to build fallback session -- staying on the primary engine")
            return False

        self._fallback_session = new_session
        self._gemini = new_session
        self._health_monitor.reset()
        log_event(
            "switched_to_cascaded_fallback",
            self._room.name,
            payload={"reason": self._health_monitor.trigger_reason},
            level="ERROR",
        )
        FALLBACK_SWITCHES.labels(tenant_id=self._tenant_id).inc()
        return True

    def _resolve_call_outcome(self) -> str:
        if self._call_transferred:
            return "transferred"
        tool_names = {inv.tool_name for inv in self._tool_invocations if inv.success}
        if "book_site_visit" in tool_names:
            return "booked"
        if "update_lead_qualification" in tool_names:
            return "qualified"
        return "unknown"

    async def aclose(self) -> None:
        if self._external_tts is not None:
            await self._external_tts.aclose()
        # Flush any incomplete utterance still sitting in the per-speaker
        # buffers (e.g. the call ended mid-sentence) so it isn't lost. Done
        # before the cancel loop below, but tracked separately: this can
        # itself append a new conversation-context task to self._tasks, and
        # that one must be *awaited*, not cancelled -- cancelling a task
        # this soon after asyncio.create_task() would kill it before it's
        # had a chance to actually run.
        # The two bare timers are not in self._tasks -- see
        # _begin_barge_in_suppression. Stop them before the final flush so
        # neither can fire against a half-torn-down orchestrator.
        self._cancel_utterance_settle()
        if self._barge_in_timeout_task is not None:
            self._barge_in_timeout_task.cancel()
            self._barge_in_timeout_task = None

        pre_flush_task_count = len(self._tasks)
        for speaker in list(self._transcript_buffer):
            self._flush_transcript_buffer(speaker)
        in_flight_tasks, flush_tasks = self._tasks[:pre_flush_task_count], self._tasks[pre_flush_task_count:]

        for task in in_flight_tasks:
            task.cancel()
        task_results = await asyncio.gather(*in_flight_tasks, *flush_tasks, return_exceptions=True)
        if any(
            isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError)
            for result in task_results
        ):
            self._telemetry.record_call_failure()
        if self._session_store is not None:
            await self._session_store.end_session(call_id=self._room.name)
        if self._tool_client is not None:
            await self._tool_client.aclose()
        if self._fallback_session is not None:
            await self._fallback_session.__aexit__(None, None, None)

        if self._database_url is not None and (self._transcript_lines or self._tool_invocations):
            duration_seconds = int(time.monotonic() - self._call_started_at)
            if self._transcript_lines:
                try:
                    await save_interaction(
                        database_url=self._database_url,
                        tenant_id=self._tenant_id,
                        call_id=self._room.name,
                        transcript="\n".join(self._transcript_lines),
                        duration_seconds=duration_seconds,
                    )
                except Exception:
                    logger.exception("Failed to save interaction transcript")

            outcome = self._resolve_call_outcome()
            try:
                await save_conversation_data(
                    database_url=self._database_url,
                    tenant_id=self._tenant_id,
                    call_id=self._room.name,
                    conversation_context=self._conversation_context,
                    tool_invocations=self._tool_invocations,
                    duration_seconds=duration_seconds,
                    barge_in_count=self._barge_in_count,
                    outcome=outcome,
                    lead_id=self._lead_id,
                    conversation_lines=self._conversation_lines,
                )
            except Exception:
                logger.exception("Failed to save conversation data")

        # PV-PRIV-03: the live context window exists for the call in
        # progress only. Its 4h TTL was the only thing removing it before;
        # now it goes the moment the durable (masked) Postgres copy above
        # has been written -- or the call ended without one.
        if self._conversation_context is not None:
            try:
                await self._conversation_context.clear(self._room.name)
            except Exception:
                logger.exception("Failed to clear the Redis conversation context for call %s", self._room.name)

        self._telemetry.end()
