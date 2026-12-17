"""
PROP-104: WebSocket client for the Gemini Live API bidirectional audio stream.

Wraps google-genai's `client.aio.live` session with the shapes this project
needs: push 16kHz mono PCM16 frames in, get 24kHz mono PCM16 frames plus
turn/interruption events out, across the whole call (not just one turn).

Verified against the installed Google Gen AI SDK's actual Live API
surface (`google.genai.live.AsyncSession`) — not just the public docs —
since this SDK's live API has changed shape across versions. The
`google-genai>=1.75.0` minimum is also checked for the session-resumption,
GoAway, and context-compression types used here. If another SDK version
behaves differently, check `AsyncSession.receive`,
`send_realtime_input`, and the matching `google.genai.types` models.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass

from google import genai
from google.genai import types

INPUT_SAMPLE_RATE_HZ = 16000
OUTPUT_SAMPLE_RATE_HZ = 24000
DEFAULT_MODEL = "gemini-3.8-live"

# BCP-47. Pins the Live API's output language so it cannot drift
# mid-call -- see the note in __init__.
DEFAULT_LANGUAGE_CODE = "en-US"
logger = logging.getLogger(__name__)

# All 30 prebuilt voices Gemini Live/TTS currently share, with Google's own
# one-word character descriptor -- https://ai.google.dev/gemini-api/docs/speech-generation.
# Not enforced client-side (the SDK's PrebuiltVoiceConfig.voice_name is a
# plain Optional[str], validated server-side, not a client-side enum) --
# kept here so GEMINI_VOICE_NAME has a documented, spellable set of options
# rather than sending an unverified guess.
PREBUILT_VOICES = {
    "Zephyr": "Bright", "Puck": "Upbeat", "Charon": "Informative", "Kore": "Firm",
    "Fenrir": "Excitable", "Leda": "Youthful", "Orus": "Firm", "Aoede": "Breezy",
    "Callirrhoe": "Easy-going", "Autonoe": "Bright", "Enceladus": "Breathy", "Iapetus": "Clear",
    "Umbriel": "Easy-going", "Algieba": "Smooth", "Despina": "Smooth", "Erinome": "Clear",
    "Algenib": "Gravelly", "Rasalgethi": "Informative", "Laomedeia": "Upbeat", "Achernar": "Soft",
    "Alnilam": "Firm", "Schedar": "Even", "Gacrux": "Mature", "Pulcherrima": "Forward",
    "Achird": "Friendly", "Zubenelgenubi": "Casual", "Vindemiatrix": "Gentle", "Sadachbia": "Lively",
    "Sadaltager": "Knowledgeable", "Sulafat": "Warm",
}


@dataclass
class AudioChunk:
    """A chunk of 24kHz mono PCM16 audio spoken by the model."""

    data: bytes


@dataclass
class TurnComplete:
    """The model has finished speaking its turn."""


@dataclass
class Interrupted:
    """The model's turn was cut off (barge-in) — see PROP-204."""


@dataclass
class ToolCallRequest:
    """The model wants to call a function. Reply with
    GeminiLiveSession.send_tool_response(), or -- when `batch_size` > 1 --
    collect the whole batch and reply once with send_tool_responses().

    Gemini batches parallel function calls into a *single* `toolCall`
    message carrying a list, and the Live API expects every response for
    that message to come back together (`send_tool_response` takes "a
    FunctionResponse-like object or list of FunctionResponse-like
    objects"). Replying one at a time lets the model treat the first
    response as satisfying the tool phase and begin generating, then
    generate *again* when the second arrives -- audible on a real call as
    the same sentence spoken twice.

    These two fields let a consumer that cares reassemble the batch
    without changing the event stream's shape. A consumer that doesn't
    care can keep replying per call: `batch_size` is 1 for the
    overwhelmingly common single-call message, where per-call and batched
    replies are identical.
    """

    id: str
    name: str
    args: dict
    batch_size: int = 1
    batch_index: int = 0


@dataclass
class ToolResponse:
    """One tool's result, ready to be sent back. A list of these replies
    to a whole batched `toolCall` message in one go -- see
    GeminiLiveSession.send_tool_responses()."""

    call_id: str
    name: str
    response: dict


@dataclass
class TranscriptChunk:
    """Speech-to-text transcription of either side of the call.

    "The transcription is independent to the model turn which means it
    doesn't imply any ordering between transcription and model turn"
    (Gemini's own docs) -- so these can arrive interleaved with AudioChunk
    events in either order, not strictly before/after. Consumers should
    accumulate by `speaker` and use `finished` to know when one utterance
    is complete, not assume strict ordering against audio events.
    """

    speaker: str  # "caller" or "agent"
    text: str
    finished: bool


LiveEvent = AudioChunk | TurnComplete | Interrupted | ToolCallRequest | TranscriptChunk


class GeminiLiveSession:
    """One bidirectional voice session with the Gemini Live API.

    Usage:
        async with GeminiLiveSession(system_instruction=persona_prompt) as session:
            asyncio.create_task(feed_from_livekit(session))
            async for event in session.receive_events():
                handle(event)  # dispatch AudioChunk / TurnComplete / Interrupted
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        system_instruction: str | None = None,
        tools: list[types.Tool] | None = None,
        voice_name: str | None = None,
        language_code: str | None = None,
        start_sensitivity_high: bool = True,
    ):
        # Pin the API version: google-genai 3.x defaults to v1, where the
        # Live (bidi WebSocket) endpoint 404s for every model. Verified
        # 2026-12-15 with google-genai 3.3.0: v1alpha connects, v1 does not.
        self._client = genai.Client(
            api_key=api_key or os.environ["GEMINI_API_KEY"],
            http_options={"api_version": os.environ.get("GEMINI_API_VERSION", "v1alpha")},
        )
        self._model = model or os.environ.get("GEMINI_LIVE_MODEL", DEFAULT_MODEL)

        # GEMINI_VOICE_NAME (env, or the voice_name argument) selects one of
        # PREBUILT_VOICES. Unset/None = Gemini's own default voice -- this
        # was never explicitly chosen before this option existed. Not
        # validated client-side against PREBUILT_VOICES (the SDK doesn't
        # either): an unrecognized name is left for the Live API's own
        # connect-time error rather than guessed at here, in case Google
        # adds voices this list hasn't caught up to yet.
        resolved_voice_name = voice_name or os.environ.get("GEMINI_VOICE_NAME")

        # Left unset, the Live API infers the output language from the
        # caller's audio on every turn. On the 2026-12-06 call 006 it
        # switched to Spanish twice, mid-conversation, in response to
        # input it could not make out -- once after a non-committal
        # "Mhm." and once after a caller utterance it transcribed as
        # Spanish that was not Spanish. Both times it repeated its own
        # previous English answer in Spanish and the caller had to talk
        # it back. Pinning the language removes the inference.
        #
        # This is deliberately a single value, not per-tenant: a
        # bilingual deployment would want the inference back, and that
        # is a different feature from "do not randomly change language
        # mid-call". GEMINI_LANGUAGE_CODE="" restores the old behaviour.
        resolved_language_code = language_code
        if resolved_language_code is None:
            resolved_language_code = os.environ.get("GEMINI_LANGUAGE_CODE", DEFAULT_LANGUAGE_CODE)

        speech_config = None
        if resolved_voice_name or resolved_language_code:
            voice_config = None
            if resolved_voice_name:
                voice_config = types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=resolved_voice_name)
                )
            speech_config = types.SpeechConfig(
                voice_config=voice_config,
                language_code=resolved_language_code or None,
            )

        # Gemini runs its own server-side VAD to decide when the caller
        # has interrupted. Left unconfigured it used defaults, and on the
        # 2026-12-06 call its `interrupted` event arrived **1450ms and
        # 2200ms after** our local VAD saw the same speech -- the whole
        # of which the agent spends still talking over the caller.
        #
        # Raising start sensitivity asks Gemini to call speech earlier.
        # It cannot be verified from here (the latency is a property of
        # Google's detector, not of this code), so the gap between our
        # `vap_predictive` and Gemini's `interrupted` in the structured
        # log is the measurement: compare it against the numbers above.
        # `start_sensitivity_high=False` restores the previous default
        # so the two are comparable on consecutive calls.
        #
        # End of speech is the other half. Left at Gemini's default, the
        # 2026-12-15 test call had the agent answering into the caller's
        # mid-sentence pauses ("I want I'm looking for...", "Aham, so...").
        # LOW end sensitivity plus a longer silence window makes Gemini wait
        # for a real pause before taking the turn. The cost is that much
        # extra latency on every reply, so tune it by ear:
        # GEMINI_END_OF_SPEECH_SILENCE_MS (default 900) and
        # GEMINI_END_OF_SPEECH_SENSITIVITY ("low" default, "high", or ""
        # to leave Gemini's default).
        end_sensitivity = os.environ.get("GEMINI_END_OF_SPEECH_SENSITIVITY", "low").strip().lower()
        silence_ms_raw = os.environ.get("GEMINI_END_OF_SPEECH_SILENCE_MS", "900").strip()
        activity_detection_kwargs: dict = {}
        if start_sensitivity_high:
            activity_detection_kwargs["start_of_speech_sensitivity"] = types.StartSensitivity.START_SENSITIVITY_HIGH
        if end_sensitivity == "low":
            activity_detection_kwargs["end_of_speech_sensitivity"] = types.EndSensitivity.END_SENSITIVITY_LOW
        elif end_sensitivity == "high":
            activity_detection_kwargs["end_of_speech_sensitivity"] = types.EndSensitivity.END_SENSITIVITY_HIGH
        if silence_ms_raw:
            activity_detection_kwargs["silence_duration_ms"] = int(silence_ms_raw)

        realtime_input_config = None
        if activity_detection_kwargs:
            realtime_input_config = types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(**activity_detection_kwargs),
            )

        # GEMINI_GOOGLE_SEARCH=true adds Gemini's built-in Google Search
        # grounding next to the Tool Router functions, so the agent can
        # answer general/current questions it has no tool for. Off by
        # default: it adds latency to the turns that use it, and its results
        # are web text, so the system prompt's fair-housing and
        # listing-facts-only rules are what keep it in bounds.
        if os.environ.get("GEMINI_GOOGLE_SEARCH", "false").strip().lower() in {"1", "true", "yes", "on"}:
            tools = [*(tools or []), types.Tool(google_search=types.GoogleSearch())]

        self._config = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=system_instruction,
            tools=tools,
            speech_config=speech_config,
            realtime_input_config=realtime_input_config,
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            session_resumption=types.SessionResumptionConfig(),
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),
        )
        self._connect_cm = None
        self._session = None
        self._session_resumption_handle: str | None = None
        self._session_lock = asyncio.Lock()

    async def __aenter__(self) -> "GeminiLiveSession":
        await self._connect_session()
        return self

    async def __aexit__(self, *exc_info) -> None:
        async with self._session_lock:
            if self._connect_cm is not None:
                await self._connect_cm.__aexit__(*exc_info)
                self._connect_cm = None
                self._session = None

    async def _connect_session(self) -> None:
        config = self._config.model_copy(
            update={
                "session_resumption": types.SessionResumptionConfig(
                    handle=self._session_resumption_handle,
                )
            }
        )
        connect_cm = self._client.aio.live.connect(model=self._model, config=config)
        session = await connect_cm.__aenter__()
        self._connect_cm = connect_cm
        self._session = session

    async def _resume_session(self, time_left: str | None) -> None:
        if self._session_resumption_handle is None:
            raise RuntimeError(
                "Gemini Live requested connection shutdown but has not provided a resumable session handle"
            )
        async with self._session_lock:
            old_connect_cm = self._connect_cm
            config = self._config.model_copy(
                update={
                    "session_resumption": types.SessionResumptionConfig(
                        handle=self._session_resumption_handle,
                    )
                }
            )
            new_connect_cm = self._client.aio.live.connect(model=self._model, config=config)
            new_session = await new_connect_cm.__aenter__()

            self._connect_cm = new_connect_cm
            self._session = new_session
            if old_connect_cm is not None:
                await old_connect_cm.__aexit__(None, None, None)

        logger.info(
            "Resumed Gemini Live session before connection shutdown (time_left=%s)",
            time_left,
        )

    async def send_audio(self, pcm16_bytes: bytes) -> None:
        """Send a chunk of 16kHz mono PCM16 audio (e.g. one 20ms frame)."""
        async with self._session_lock:
            session = self._session
            if session is None:
                raise RuntimeError("GeminiLiveSession must be entered before sending audio")
            await session.send_realtime_input(
                audio=types.Blob(data=pcm16_bytes, mime_type=f"audio/pcm;rate={INPUT_SAMPLE_RATE_HZ}")
            )

    async def send_end_of_audio(self) -> None:
        """Signal the caller stopped speaking (e.g. call ended)."""
        async with self._session_lock:
            session = self._session
            if session is None:
                raise RuntimeError("GeminiLiveSession must be entered before ending audio")
            await session.send_realtime_input(audio_stream_end=True)

    async def send_tool_response(self, call_id: str, name: str, response: dict) -> None:
        """Reply to a ToolCallRequest event with the tool's result."""
        async with self._session_lock:
            session = self._session
            if session is None:
                raise RuntimeError("GeminiLiveSession must be entered before sending tool responses")
            await session.send_tool_response(
                function_responses=types.FunctionResponse(id=call_id, name=name, response=response)
            )

    async def send_tool_responses(self, responses: Sequence[ToolResponse]) -> None:
        """Reply to every call of one batched `toolCall` message at once.

        The Live API takes "a FunctionResponse-like object or list of
        FunctionResponse-like objects" -- verified against the installed
        google-genai, not from docs. Sending a batch one response at a
        time makes the model generate once per response; see
        ToolCallRequest's docstring.
        """
        if not responses:
            return
        async with self._session_lock:
            session = self._session
            if session is None:
                raise RuntimeError("GeminiLiveSession must be entered before sending tool responses")
            await session.send_tool_response(
                function_responses=[
                    types.FunctionResponse(id=r.call_id, name=r.name, response=r.response)
                    for r in responses
                ]
            )

    async def send_text(self, text: str, end_of_turn: bool = True) -> None:
        """Send text as a user turn. Mainly for testing without a mic/real call."""
        async with self._session_lock:
            session = self._session
            if session is None:
                raise RuntimeError("GeminiLiveSession must be entered before sending text")
            await session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=text)]), turn_complete=end_of_turn
            )

    async def receive_events(self) -> AsyncIterator[LiveEvent]:
        """Yields events for the whole session (all turns, not just one).

        `session.receive()` only covers a single turn and returns when
        that turn completes, so this re-enters it in a loop to keep
        surfacing events for the life of the call.
        """
        while True:
            got_message = False
            reconnect = False
            async for message in self._session.receive():
                got_message = True

                resumption_update = message.session_resumption_update
                if (
                    resumption_update is not None
                    and resumption_update.resumable
                    and resumption_update.new_handle
                ):
                    self._session_resumption_handle = resumption_update.new_handle

                if message.tool_call:
                    batch = list(message.tool_call.function_calls or ())
                    for index, call in enumerate(batch):
                        yield ToolCallRequest(
                            id=call.id,
                            name=call.name,
                            args=call.args or {},
                            batch_size=len(batch),
                            batch_index=index,
                        )

                content = message.server_content
                if content is not None:
                    if content.interrupted:
                        yield Interrupted()

                    # `finished` is a field in its own right ("the bool
                    # indicates the end of the transcription"), and the
                    # message carrying it has no text of its own. Gating
                    # the yield on `.text` therefore swallowed every
                    # end-of-utterance marker: consumers saw one unbroken
                    # stream per speaker and never learned where an
                    # utterance ended. Downstream that silently disabled
                    # per-turn transcripts, the ack filler and the Fair
                    # Housing check, all three of which key off `finished`.
                    # Observed on the 2026-12-05 call: a whole conversation
                    # stored as exactly two rows, every caller utterance
                    # concatenated into one and every agent utterance into
                    # the other.
                    for field, speaker in (
                        (content.input_transcription, "caller"),
                        (content.output_transcription, "agent"),
                    ):
                        if field is not None and (field.text or field.finished):
                            yield TranscriptChunk(
                                speaker=speaker,
                                text=field.text or "",
                                finished=bool(field.finished),
                            )

                    if content.model_turn:
                        for part in content.model_turn.parts:
                            if part.inline_data and part.inline_data.data:
                                yield AudioChunk(data=part.inline_data.data)

                    if content.turn_complete:
                        yield TurnComplete()

                if message.go_away is not None:
                    logger.info(
                        "Gemini Live connection is closing; reconnecting (time_left=%s)",
                        message.go_away.time_left,
                    )
                    await self._resume_session(message.go_away.time_left)
                    reconnect = True
                    break

            if reconnect:
                continue

            if not got_message:
                # `receive()` returned without yielding anything and without
                # raising -- treat that as the underlying connection having
                # closed rather than spin-looping calls to `receive()`
                # forever with no delay.
                return
