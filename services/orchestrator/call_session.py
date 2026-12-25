"""
PROP-105 follow-up (auto-dispatch): everything needed to run one call's
worth of CallOrchestrator against an already-connected LiveKit room --
extracted out of main.py so main.py (manual, one room, started by hand)
and worker.py (auto-dispatched, triggered by LiveKit's Agent framework on
every new inbound call) share one implementation instead of two copies
that would quietly drift apart.

The one thing this module deliberately does NOT do is connect the room --
callers differ in how they get there (main.py: `room.connect(url, token)`
with an explicit room name; worker.py: the dispatched job's
`ctx.connect()`) -- and get a `tenant_id` resolved their own way (main.py:
a single process-wide env var; worker.py: per-call, from the dispatched
job's metadata -- see worker.py's own docstring for why). Everything from
"the room is connected and we know which tenant this is" onward is
identical regardless of how either of those happened, which is exactly
what's shared here.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path

# Same sys.path setup main.py has always needed -- gemini_live_client,
# system_prompt, vap_processor, and the fallback pipeline all live in
# sibling service directories, not installed as packages. Done here
# (not in main.py/worker.py individually) so importing this module is
# sufficient on its own; see tool-router/tools/_calendar_context.py for
# why fallback-pipeline is appended, not inserted first (keeps gemini-client's
# google-genai takng precedence over anything fallback-pipeline's deps
# might shadow).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gemini-client"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "prompts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vap-sidecar"))
sys.path.append(str(Path(__file__).resolve().parent.parent / "fallback-pipeline"))

from livekit import api, rtc  # noqa: E402
import redis.asyncio as redis_asyncio  # noqa: E402

import log_redaction  # noqa: E402

# PV-PRIV-01: every log record in a call process is redacted from here on
# (both entrypoints import this module before handling a call).
log_redaction.install()

import system_clips  # noqa: E402
from human_transfer import transfer_to_broker  # noqa: E402
from kill_switch import DEFAULT_POLL_SECONDS, is_ai_disabled  # noqa: E402

from conversation_context import ConversationContextStore  # noqa: E402
from call_lifecycle import WorkerDraining, active_call_count, register_active_call, unregister_active_call  # noqa: E402
from cloud_monitoring import schedule_active_calls  # noqa: E402
from db import tenant_connection  # noqa: E402
from gemini_live_client import GeminiLiveSession  # noqa: E402
from health_monitor import HealthMonitor  # noqa: E402
from metrics import ACTIVE_CALLS  # noqa: E402
from orchestrator import CallOrchestrator, build_gemini_tools  # noqa: E402
from session_store import SessionStore  # noqa: E402
from system_prompt import build_system_prompt  # noqa: E402
from tool_client import ToolRouterClient  # noqa: E402
from vap_processor import DEFAULT_MIN_SPEECH_DURATION_MS, SpeechActivityDetector  # noqa: E402
from tenant_settings import get_tenant_call_settings  # noqa: E402
from telemetry import log_event  # noqa: E402

sys.path.append(str(Path(__file__).resolve().parent.parent / "scheduling"))
from usage_metering import record_usage_event  # noqa: E402

logger = logging.getLogger("call_session")

LIVEKIT_URL = os.environ.get("LIVEKIT_URL", "ws://localhost:7880")
LIVEKIT_API_KEY = os.environ.get("LIVEKIT_API_KEY", "devkey")
LIVEKIT_API_SECRET = os.environ.get("LIVEKIT_API_SECRET", "secret")
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379")
TOOL_ROUTER_URL = os.environ.get("TOOL_ROUTER_URL", "http://localhost:8000")
DATABASE_URL = os.environ.get("DATABASE_URL")  # optional -- transcript saving skipped if unset
AGENCY_NAME = os.environ.get("AGENCY_NAME", "our brokerage")
ENABLE_PREDICTIVE_BARGE_IN = os.environ.get("ENABLE_PREDICTIVE_BARGE_IN", "true").lower() != "false"
# How long caller speech must persist before it counts as a barge-in.
# Raise it if the agent is still being cut off by room noise; lower it
# only with a real call to show the false positives have not returned.
# See vap_processor.DEFAULT_MIN_SPEECH_DURATION_MS for the full reasoning.
VAP_MIN_SPEECH_MS = int(os.environ.get("VAP_MIN_SPEECH_MS", DEFAULT_MIN_SPEECH_DURATION_MS))
# PV-AI-07 (2026-12-11): ON by default -- the redirect replaces the
# agent's reply to a steering question. Was off (shadow/log-only) because
# the filter had never run against real caller audio; set
# FAIR_HOUSING_ENFORCE=false to return to shadow mode for measurement.
FAIR_HOUSING_ENFORCE = os.environ.get("FAIR_HOUSING_ENFORCE", "true").strip().lower() not in {"0", "false", "no", "off"}
# PV-COST-01: hard cap on one call (spoken warning WARNING_LEAD seconds
# before, then transfer-or-goodbye) and the caller-silence timeout
# (prompt, then goodbye). 0 disables either.
MAX_CALL_SECONDS = float(os.environ.get("MAX_CALL_SECONDS", "1200"))
CALL_DURATION_WARNING_SECONDS = float(os.environ.get("CALL_DURATION_WARNING_SECONDS", "60"))
IDLE_PROMPT_SECONDS = float(os.environ.get("IDLE_PROMPT_SECONDS", "60"))
IDLE_END_AFTER_PROMPT_SECONDS = float(os.environ.get("IDLE_END_AFTER_PROMPT_SECONDS", "20"))
# PV-AI-03
INJECTION_ESCALATE_AFTER = int(os.environ.get("INJECTION_ESCALATE_AFTER", "3"))
# PV-DISC-04
KILL_SWITCH_POLL_SECONDS = float(os.environ.get("KILL_SWITCH_POLL_SECONDS", str(DEFAULT_POLL_SECONDS)))


def _optional_seconds(name: str, default: str) -> float | None:
    """A delay in seconds, or None when set to off/none/empty (feature disabled)."""
    raw = os.environ.get(name, default).strip().lower()
    return None if raw in {"", "off", "none", "false", "0"} else float(raw)


# Pre-recorded filler clips. On the 2026-12-15 test call the caller heard
# ~8 of them in 2.5 minutes -- "mm-hmm" backchannels played *while* they
# were talking (heard as the agent interrupting) and ack_* clips before
# replies -- and asked for them gone. Off by default; set a number of
# seconds to bring one back. The tool-call clip stays, but only once a
# lookup has run long enough that silence would otherwise be noticeable.
BACKCHANNEL_DELAY_SECONDS = _optional_seconds("BACKCHANNEL_DELAY_SECONDS", "off")
ACK_FILLER_DELAY_SECONDS = _optional_seconds("ACK_FILLER_DELAY_SECONDS", "off")
TOOL_FILLER_DELAY_SECONDS = _optional_seconds("TOOL_FILLER_DELAY_SECONDS", "1.5")
# PROP-501/502 -- all three unset skips the cascaded fallback entirely (a
# session error/latency spike just ends the call, as it did before this existed).
DEEPGRAM_API_KEY = os.environ.get("DEEPGRAM_API_KEY")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY")
CARTESIA_API_KEY = os.environ.get("CARTESIA_API_KEY")
CARTESIA_VOICE_ID = os.environ.get("CARTESIA_VOICE_ID")
FALLBACK_LATENCY_THRESHOLD_MS = float(os.environ.get("FALLBACK_LATENCY_THRESHOLD_MS", "1200"))


def _build_fallback_session_factory(
    agency_name: str,
    greeting: str,
    time_zone: str,
    call_language: str = "en",
    market: str = "US",
    brokerage_licence_number: str | None = None,
):
    """None if the fallback isn't fully configured. Deliberately imports
    CascadedFallbackSession lazily, inside here -- so a deployment that
    never sets these env vars doesn't need deepgram-sdk/openai/cartesia
    installed at all.

    `agency_name` is passed in (the already-resolved, possibly
    per-tenant one), not read from the AGENCY_NAME global directly --
    the fallback session must speak under the same agency name as the
    primary Gemini session it's standing in for, or a caller mid-call
    would hear the wrong name after a fallback switch."""
    if not (DEEPGRAM_API_KEY and OPENAI_API_KEY and CARTESIA_API_KEY and CARTESIA_VOICE_ID):
        return None

    async def factory():
        from cascaded_session import CascadedFallbackSession

        session = CascadedFallbackSession(
            deepgram_api_key=DEEPGRAM_API_KEY,
            openai_api_key=OPENAI_API_KEY,
            cartesia_api_key=CARTESIA_API_KEY,
            cartesia_voice_id=CARTESIA_VOICE_ID,
            system_prompt=build_system_prompt(
                agency_name,
                greeting=greeting,
                time_zone=time_zone,
                call_language=call_language,
                market=market,
                brokerage_licence_number=brokerage_licence_number,
            ),
            language=call_language,
        )
        await session.__aenter__()
        return session

    return factory


def _create_gemini_session(**kwargs):
    session_mode = os.environ.get("GEMINI_SESSION_MODE", "live").lower()
    if session_mode == "live":
        return GeminiLiveSession(**kwargs)
    if session_mode == "fake" and os.environ.get("ENVIRONMENT") == "load":
        from fake_gemini_session import FakeGeminiLiveSession

        return FakeGeminiLiveSession(**kwargs)
    raise RuntimeError(
        "GEMINI_SESSION_MODE must be 'live'; the fake session is only enabled "
        "when ENVIRONMENT=load"
    )


async def run_orchestrator_on_room(room: rtc.Room, tenant_id: str) -> None:
    if not register_active_call():
        raise WorkerDraining("Call worker is draining and no longer accepts calls")

    active_calls = ACTIVE_CALLS.labels(tenant_id=tenant_id)
    active_calls.inc()
    try:
        schedule_active_calls(active_call_count())
        await _run_orchestrator_on_room(room, tenant_id)
    finally:
        active_calls.dec()
        unregister_active_call()
        schedule_active_calls(active_call_count())


async def _run_orchestrator_on_room(room: rtc.Room, tenant_id: str) -> None:
    """Builds every per-call dependency, runs a CallOrchestrator against
    `room` until the call ends, then tears everything down.

    Preconditions the caller is responsible for: `room` is already
    connected to LiveKit, and `tenant_id` has already been resolved
    (main.py: a fixed env var; worker.py: per-call from job metadata).
    Everything else -- session store, Tool Router client, per-tenant
    branding, the Gemini session, VAD, the fallback factory, the
    CallOrchestrator itself, and waiting for the call to actually end --
    is identical regardless of which entrypoint got us here.
    """
    call_ended = asyncio.Event()
    # "disconnected" fires only if OUR OWN connection drops (server-forced,
    # or we call room.disconnect() ourselves) -- it does NOT fire just
    # because the caller leaves. So a call also ends when the caller (the
    # only other participant in a one-on-one SIP room) disconnects, even
    # if the room itself lingers past that (e.g. its empty_timeout hasn't
    # elapsed yet).
    room.on("disconnected", lambda reason: call_ended.set())
    room.on(
        "participant_disconnected",
        lambda participant: call_ended.set() if not room.remote_participants else None,
    )

    # PV-DISC-04: checked before a Gemini session (or anything else that
    # costs money or talks to the caller) is created.
    kill_switch_redis = redis_asyncio.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2)

    async def kill_switch_check() -> tuple[bool, str]:
        return await is_ai_disabled(kill_switch_redis, tenant_id)

    try:
        disabled, reason = await kill_switch_check()
        if disabled:
            tenant_settings = await get_tenant_call_settings(tenant_id, DATABASE_URL)
            await handle_disabled_call(
                room, tenant_id, tenant_settings.broker_transfer_number, reason, tenant_settings.call_language
            )
            return
        await _run_enabled_call(room, tenant_id, call_ended, kill_switch_check)
    finally:
        await kill_switch_redis.aclose()


async def handle_disabled_call(
    room: rtc.Room, tenant_id: str, broker_phone_number: str | None, reason: str, call_language: str = "en"
) -> None:
    """PV-DISC-04 at dispatch: the AI is off for this tenant (or
    globally). Play the fixed notice, then a person if the tenant has a
    broker number, otherwise end the call. No Gemini session is opened."""
    logger.error("Kill switch active at dispatch for tenant %r (%s)", tenant_id, reason)
    log_event("kill_switch_triggered", room.name, tenant_id=tenant_id, payload={"reason": reason, "when": "dispatch"}, level="ERROR")
    caller = next(
        (p for p in room.remote_participants.values() if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP),
        next(iter(room.remote_participants.values()), None),
    )
    transfer = broker_phone_number is not None and caller is not None
    clip = system_clips.KILL_SWITCH_TRANSFER if transfer else system_clips.KILL_SWITCH_GOODBYE
    lk_api = api.LiveKitAPI(LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET)
    try:
        source = rtc.AudioSource(sample_rate=system_clips.SAMPLE_RATE_HZ, num_channels=1)
        track = rtc.LocalAudioTrack.create_audio_track("agent-voice", source)
        await room.local_participant.publish_track(
            track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
        )
        # The caller has not spoken, so an Arabic line hears both languages.
        clips = [system_clips.localized(clip, "ar"), clip] if call_language == "ar" else [clip]
        recordings = [pcm for item in clips if (pcm := system_clips.load_clip_pcm(item.path)) is not None]
        for pcm in recordings:
            await system_clips.play_pcm(source, pcm)
        if recordings:
            await system_clips.wait_for_playout(source)
        if transfer:
            try:
                await transfer_to_broker(lk_api, room.name, caller.identity, broker_phone_number)
                return
            except Exception:
                logger.exception("Kill-switch transfer failed; ending the call")
        await lk_api.room.delete_room(api.DeleteRoomRequest(room=room.name))
    finally:
        await lk_api.aclose()


async def _run_enabled_call(room: rtc.Room, tenant_id: str, call_ended: asyncio.Event, kill_switch_check) -> None:
    session_store = SessionStore(redis_url=REDIS_URL)
    conversation_context = ConversationContextStore(redis_url=REDIS_URL)
    tool_client = ToolRouterClient(base_url=TOOL_ROUTER_URL, tenant_id=tenant_id, call_id=room.name)
    remote_tools = await tool_client.fetch_gemini_tools()

    # PROP-602/docs/AGENCY_ONBOARDING.md Stage 2b: per-tenant branding
    # (tenant_settings.agency_name) takes priority over the process-level
    # AGENCY_NAME env var when DATABASE_URL is configured. Resolved before
    # _build_fallback_session_factory() below, so the fallback session (if
    # it's ever switched to mid-call) speaks under the same agency name as
    # the primary one, not a stale env-var default.
    tenant_settings = await get_tenant_call_settings(tenant_id, DATABASE_URL)
    gemini_tools = build_gemini_tools(remote_tools, tenant_settings.market)
    agency_name = tenant_settings.agency_name

    lk_api = (
        api.LiveKitAPI(LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET)
        if tenant_settings.broker_transfer_number
        else None
    )
    fallback_session_factory = _build_fallback_session_factory(
        agency_name,
        tenant_settings.greeting,
        tenant_settings.time_zone,
        tenant_settings.call_language,
        tenant_settings.market,
        tenant_settings.brokerage_licence_number,
    )
    health_monitor = HealthMonitor(latency_threshold_ms=FALLBACK_LATENCY_THRESHOLD_MS) if fallback_session_factory else None

    # The tenant's zone, not the server's: the prompt renders the
    # current time in it so the agent can resolve "tomorrow" and "in
    # half an hour" instead of guessing (it guessed six hours wrong
    # on the 2026-12-08 test call).
    system_instruction = build_system_prompt(
        agency_name,
        greeting=tenant_settings.greeting,
        time_zone=tenant_settings.time_zone,
        call_language=tenant_settings.call_language,
        market=tenant_settings.market,
        brokerage_licence_number=tenant_settings.brokerage_licence_number,
    )
    async with _create_gemini_session(
        system_instruction=system_instruction,
        tools=gemini_tools,
        voice_name=tenant_settings.voice_name,
        # A language code pins one language, and an Arabic call needs two.
        # "" leaves it unset; the prompt names the two allowed. None keeps
        # the client's own default (en-US).
        language_code="" if tenant_settings.call_language == "ar" else None,
    ) as gemini_session:
        # One detector per call -- its VADIterator carries hysteresis state
        # across audio windows, so it must not be shared between calls.
        vad_detector = (
            SpeechActivityDetector(min_speech_duration_ms=VAP_MIN_SPEECH_MS)
            if ENABLE_PREDICTIVE_BARGE_IN
            else None
        )
        orchestrator = CallOrchestrator(
            room=room,
            gemini_session=gemini_session,
            session_store=session_store,
            tool_client=tool_client,
            database_url=DATABASE_URL,
            tenant_id=tenant_id,
            vad_detector=vad_detector,
            lk_api=lk_api,
            broker_phone_number=tenant_settings.broker_transfer_number,
            sms_sender_number=tenant_settings.sms_sender_number,
            health_monitor=health_monitor,
            fair_housing_enforce=FAIR_HOUSING_ENFORCE,
            fallback_session_factory=fallback_session_factory,
            conversation_context=conversation_context,
            kill_switch_check=kill_switch_check,
            kill_switch_poll_seconds=KILL_SWITCH_POLL_SECONDS,
            max_call_seconds=MAX_CALL_SECONDS or None,
            duration_warning_lead_seconds=CALL_DURATION_WARNING_SECONDS,
            idle_prompt_seconds=IDLE_PROMPT_SECONDS or None,
            idle_end_after_prompt_seconds=IDLE_END_AFTER_PROMPT_SECONDS,
            injection_escalate_after=INJECTION_ESCALATE_AFTER,
            system_prompt_text=system_instruction,
            call_language=tenant_settings.call_language,
            market=tenant_settings.market,
            backchannel_delay_seconds=BACKCHANNEL_DELAY_SECONDS,
            ack_delay_seconds=ACK_FILLER_DELAY_SECONDS,
            # "off" = a delay no tool call reaches (the player is cancelled when the call returns).
            filler_delay_seconds=TOOL_FILLER_DELAY_SECONDS if TOOL_FILLER_DELAY_SECONDS is not None else 3600.0,
        )
        await orchestrator.start()
        logger.info("Orchestrator running for room %r (tenant=%r)", room.name, tenant_id)

        try:
            await _wait_for_call_end(call_ended, orchestrator.call_end_requested)
            if orchestrator.call_end_requested.is_set() and not call_ended.is_set():
                # The orchestrator ended the call itself (kill switch,
                # limits). Deleting the room is what hangs up the SIP leg;
                # merely leaving it would leave the caller in silence.
                await _hang_up(room)
        finally:
            try:
                await orchestrator.aclose()
            finally:
                try:
                    if DATABASE_URL is not None:
                        async with tenant_connection(tenant_id, DATABASE_URL) as connection:
                            await record_usage_event(
                                connection,
                                tenant_id,
                                "call",
                                room.name,
                                metadata={"room_name": room.name},
                            )
                finally:
                    await session_store.aclose()
                    await conversation_context.aclose()
                    if lk_api is not None:
                        await lk_api.aclose()
                    if room.isconnected():
                        await room.disconnect()
                    logger.info("Call ended, cleaned up (room=%r tenant=%r)", room.name, tenant_id)


async def _wait_for_call_end(call_ended: asyncio.Event, end_requested: asyncio.Event) -> None:
    waiters = [asyncio.create_task(call_ended.wait()), asyncio.create_task(end_requested.wait())]
    try:
        await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for waiter in waiters:
            waiter.cancel()


async def _hang_up(room: rtc.Room) -> None:
    lk_api = api.LiveKitAPI(LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET)
    try:
        await lk_api.room.delete_room(api.DeleteRoomRequest(room=room.name))
    except Exception:
        logger.exception("Could not delete room %r to end the call", room.name)
    finally:
        await lk_api.aclose()
