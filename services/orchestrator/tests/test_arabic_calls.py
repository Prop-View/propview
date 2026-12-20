"""Arabic/UAE call behaviour owned by the orchestrator: which recording
plays, in which language, and what the consent record says was played.

Run: python -m pytest tests/test_arabic_calls.py -v
"""

import os
import uuid
import wave
from unittest.mock import AsyncMock, MagicMock

import asyncpg
import pytest
from _security_helpers import drain, make_orchestrator

import call_session
import orchestrator as orchestrator_module
import system_clips
from db import close_pool
from fair_housing_filter import COMPLIANT_REDIRECT_RESPONSE, RESIDENTS_REDIRECT_RESPONSE, RESIDENTS_REDIRECT_RESPONSE_AR
from orchestrator import ARABIC_KICKOFF_SUFFIX
from tenant_settings import get_tenant_call_settings
from vocal_filler import FILLER_DIR

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://propview_app:devpassword@localhost:5433/propview_dev")


@pytest.mark.parametrize("clip", system_clips.ALL_CLIPS + system_clips.ALL_ARABIC_CLIPS, ids=lambda clip: clip.name)
def test_every_clip_has_a_playable_recording(clip):
    assert system_clips.load_clip_pcm(clip.path)


def test_arabic_tool_fillers_exist():
    assert len(list(FILLER_DIR.glob("ar/tool_*.wav"))) == len(list(FILLER_DIR.glob("tool_*.wav")))


@pytest.mark.asyncio
async def test_opening_plays_in_both_languages_and_greets_in_arabic():
    orch = make_orchestrator(call_language="ar", market="AE")
    await orch._run_opening()
    assert orch._transcript_lines == [
        f"Agent: {system_clips.localized(system_clips.OPENING, 'ar').text}",
        f"Agent: {system_clips.OPENING.text}",
    ]
    assert orch._gemini.send_text.await_args.args[0].endswith(ARABIC_KICKOFF_SUFFIX)
    await drain(orch)


@pytest.mark.asyncio
async def test_english_opening_is_unchanged():
    orch = make_orchestrator()
    await orch._run_opening()
    assert orch._transcript_lines == [f"Agent: {system_clips.OPENING.text}"]
    assert ARABIC_KICKOFF_SUFFIX not in orch._gemini.send_text.await_args.args[0]
    assert system_clips.opening_version("en") == system_clips.OPENING_SCRIPT_VERSION
    await drain(orch)


@pytest.mark.asyncio
async def test_half_a_bilingual_opening_is_not_played_or_recorded(tmp_path, monkeypatch):
    with wave.open(str(tmp_path / "opening_disclosure.wav"), "wb") as clip:
        clip.setparams((1, 2, 24000, 0, "NONE", ""))
        clip.writeframes(b"\0" * 1920)
    monkeypatch.setattr(orchestrator_module, "SYSTEM_AUDIO_DIR", tmp_path)
    orch = make_orchestrator(call_language="ar")
    await orch._run_opening()
    assert orch._transcript_lines == []
    await drain(orch)


def test_spoken_language_follows_the_caller_but_not_single_words():
    orch = make_orchestrator(call_language="ar")
    assert orch._spoken_language == "ar"
    orch._track_spoken_language("OK")
    assert orch._spoken_language == "ar"
    orch._track_spoken_language("do you have anything in the Marina")
    assert orch._spoken_language == "en"
    orch._track_spoken_language("500 000")
    assert orch._spoken_language == "en"
    orch._track_spoken_language("كم سعر الشقة")
    assert orch._spoken_language == "ar"


def test_english_calls_never_switch():
    orch = make_orchestrator()
    orch._track_spoken_language("كم سعر الشقة")
    assert orch._spoken_language == "en"


@pytest.mark.asyncio
async def test_card_number_warning_plays_in_the_callers_language():
    orch = make_orchestrator(call_language="ar")
    orch._screen_caller_utterance("رقم البطاقة ٤١١١ ١١١١ ١١١١ ١١١١")
    await drain(orch)
    assert f"Agent: {system_clips.localized(system_clips.PAN_WARNING, 'ar').text}" in orch._transcript_lines

    orch = make_orchestrator(call_language="ar")
    orch._screen_caller_utterance("my card number is 4111 1111 1111 1111")
    await drain(orch)
    assert f"Agent: {system_clips.PAN_WARNING.text}" in orch._transcript_lines


@pytest.mark.asyncio
@pytest.mark.parametrize("language, market, question, expected", [
    ("en", "US", "are the residents mostly white?", COMPLIANT_REDIRECT_RESPONSE),
    ("en", "AE", "are the residents mostly indian?", RESIDENTS_REDIRECT_RESPONSE),
    ("ar", "AE", "هل معظم السكان هنود؟", RESIDENTS_REDIRECT_RESPONSE_AR),
    ("ar", "AE", "are the residents mostly indian?", RESIDENTS_REDIRECT_RESPONSE),
])
async def test_steering_refusal_matches_language_and_market(language, market, question, expected):
    orch = make_orchestrator(call_language=language, market=market)
    orch._screen_caller_utterance(question)
    await drain(orch)
    assert orch._transcript_lines[-1] == f"Agent: {expected}"


@pytest.mark.asyncio
async def test_settings_load_from_postgres_and_default_to_english_us():
    tenant_id = f"test-arabic-{uuid.uuid4().hex[:8]}"
    try:
        for values, expected in (({}, ("en", "US")), ({"call_language": "ar", "market": "AE"}, ("ar", "AE"))):
            conn = await asyncpg.connect(DATABASE_URL)
            try:
                async with conn.transaction():
                    await conn.execute("SELECT set_config('app.tenant_id', $1, true)", tenant_id)
                    await conn.execute(
                        "INSERT INTO tenant_settings (tenant_id, agency_name) VALUES ($1, 'A') ON CONFLICT DO NOTHING",
                        tenant_id,
                    )
                    for column, value in values.items():
                        await conn.execute(f"UPDATE tenant_settings SET {column} = $2 WHERE tenant_id = $1", tenant_id, value)
            finally:
                await conn.close()
            settings = await get_tenant_call_settings(tenant_id, DATABASE_URL)
            assert (settings.call_language, settings.market) == expected
    finally:
        await close_pool()


@pytest.mark.asyncio
async def test_kill_switch_notice_is_bilingual_on_an_arabic_line(monkeypatch):
    played = []

    async def record(source, pcm):
        played.append(pcm)

    lk_api = MagicMock()
    lk_api.room.delete_room = AsyncMock()
    lk_api.aclose = AsyncMock()
    monkeypatch.setattr(call_session.api, "LiveKitAPI", lambda *args: lk_api)
    monkeypatch.setattr(call_session.rtc, "AudioSource", lambda **kwargs: MagicMock(wait_for_playout=AsyncMock()))
    monkeypatch.setattr(call_session.rtc.LocalAudioTrack, "create_audio_track", lambda *args: MagicMock())
    monkeypatch.setattr(call_session.system_clips, "play_pcm", record)
    room = MagicMock(remote_participants={})
    room.name = "kill-switch-ar"
    room.local_participant.publish_track = AsyncMock()

    await call_session.handle_disabled_call(room, "t", None, "test", call_language="ar")

    goodbye = system_clips.KILL_SWITCH_GOODBYE
    assert played == [
        system_clips.load_clip_pcm(system_clips.localized(goodbye, "ar").path),
        system_clips.load_clip_pcm(goodbye.path),
    ]
    lk_api.room.delete_room.assert_awaited_once()
