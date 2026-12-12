"""PV-DISC-01 (and PV-AI-10's opening half): the recorded opening
disclosure plays before any agent audio, on either engine, and is
written to consent_records through the RLS-scoped tenant_connection.

Real Postgres (DATABASE_URL must be the propview_app role -- CLAUDE.md
section 2), real committed WAV.

Run: python -m pytest tests/test_disclosure_logged.py -v
"""

import asyncio
import json
import os
import sys
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import asyncpg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _security_helpers import drain, make_orchestrator, played_clips  # noqa: E402

import orchestrator as orchestrator_module  # noqa: E402
import system_clips  # noqa: E402
from orchestrator import GREETING_AFTER_OPENING_KICKOFF_TEXT, GREETING_KICKOFF_TEXT  # noqa: E402

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://propview_app:propview_app@localhost:5432/propview_dev")


async def _consent_rows(tenant_id: str, call_id: str) -> list:
    conn = await asyncpg.connect(DATABASE_URL)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.tenant_id', $1, true)", tenant_id)
            rows = await conn.fetch(
                "SELECT purpose, granted, capture_method, evidence FROM consent_records "
                "WHERE call_id = $1 ORDER BY purpose",
                call_id,
            )
            await conn.execute("DELETE FROM consent_records WHERE call_id = $1", call_id)
            return rows
    finally:
        await conn.close()


def test_opening_clip_is_committed_and_valid():
    pcm = system_clips.load_clip_pcm(system_clips.OPENING.path)
    assert pcm is not None and len(pcm) > system_clips.SAMPLE_RATE_HZ * 2 * 5  # > 5 seconds


def test_opening_script_says_the_required_things_truthfully():
    text = system_clips.OPENING_DISCLOSURE.lower()
    assert "automated ai assistant" in text
    assert "transcribed" in text
    assert "recorded" not in text  # no audio recording exists anywhere in this system
    assert "privacy notice" in text
    assert "person" in text
    assert system_clips.OPENING_SCRIPT_VERSION


@pytest.mark.asyncio
async def test_opening_plays_before_greeting_and_writes_consent():
    tenant = f"disc-{uuid.uuid4().hex[:8]}"
    orch = make_orchestrator(database_url=DATABASE_URL, tenant_id=tenant)
    order: list[str] = []
    orch._publish_source.capture_frame = AsyncMock(side_effect=lambda frame: order.append("clip"))
    orch._gemini.send_text = AsyncMock(side_effect=lambda text: order.append("kickoff"))

    assert orch._maybe_open_call() is True
    assert orch._maybe_open_call() is False  # a second track never replays it
    await drain(orch)

    assert order[0] == "clip" and order[-1] == "kickoff" and order.count("kickoff") == 1
    orch._gemini.send_text.assert_awaited_once_with(GREETING_AFTER_OPENING_KICKOFF_TEXT)
    assert played_clips(orch) == [system_clips.OPENING_DISCLOSURE]
    assert orch._opening_done.is_set()

    rows = await _consent_rows(tenant, orch._room.name)
    assert [row["purpose"] for row in rows] == ["data_processing", "recording"]
    for row in rows:
        assert row["granted"] is True and row["capture_method"] == "verbal"
        evidence = json.loads(row["evidence"])
        assert evidence["opening_version"] == system_clips.OPENING_SCRIPT_VERSION
        assert evidence["path"] == "gemini"
        assert evidence["played_at"]


@pytest.mark.asyncio
async def test_consent_is_tenant_isolated():
    tenant = f"disc-{uuid.uuid4().hex[:8]}"
    orch = make_orchestrator(database_url=DATABASE_URL, tenant_id=tenant)
    orch._maybe_open_call()
    await drain(orch)
    assert await _consent_rows("some-other-tenant", orch._room.name) == []
    assert len(await _consent_rows(tenant, orch._room.name)) == 2


@pytest.mark.asyncio
async def test_fallback_path_plays_the_same_opening():
    """PV-AI-10: a call already on the cascaded fallback (no send_text)
    hears the identical recording, and the consent evidence says so."""
    tenant = f"disc-{uuid.uuid4().hex[:8]}"
    fallback = MagicMock(spec=["send_audio", "send_end_of_audio", "send_tool_response", "receive_events"])
    orch = make_orchestrator(database_url=DATABASE_URL, tenant_id=tenant)
    orch._gemini = fallback
    orch._fallback_session = fallback
    orch._maybe_open_call()
    await drain(orch)

    assert played_clips(orch) == [system_clips.OPENING_DISCLOSURE]
    rows = await _consent_rows(tenant, orch._room.name)
    assert {json.loads(row["evidence"])["path"] for row in rows} == {"fallback"}


@pytest.mark.asyncio
async def test_caller_audio_is_held_until_the_opening_finishes():
    orch = make_orchestrator()
    release = asyncio.Event()

    async def slow_frame(frame):
        await release.wait()

    orch._publish_source.capture_frame = AsyncMock(side_effect=slow_frame)
    orch._maybe_open_call()
    await asyncio.sleep(0.05)
    assert not orch._opening_done.is_set()
    release.set()
    await drain(orch)
    assert orch._opening_done.is_set()


@pytest.mark.asyncio
async def test_model_audio_is_dropped_while_the_opening_plays():
    from gemini_live_client import AudioChunk

    async def events():
        yield AudioChunk(data=b"\x00\x00" * 480)

    orch = make_orchestrator()
    orch._gemini.receive_events = events
    orch._system_clip_playing = True
    await orch._run_forward_gemini_audio_to_room()
    orch._publish_source.capture_frame.assert_not_awaited()


@pytest.mark.asyncio
async def test_missing_clip_degrades_to_prompt_disclosure_without_consent_row(monkeypatch, tmp_path):
    tenant = f"disc-{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(orchestrator_module, "SYSTEM_AUDIO_DIR", tmp_path)  # empty dir
    orch = make_orchestrator(database_url=DATABASE_URL, tenant_id=tenant)
    orch._maybe_open_call()
    await drain(orch)

    orch._gemini.send_text.assert_awaited_once_with(GREETING_KICKOFF_TEXT)
    assert played_clips(orch) == []
    assert orch._opening_done.is_set()  # the caller is not left unheard
    assert await _consent_rows(tenant, orch._room.name) == []


@pytest.mark.asyncio
async def test_consent_write_failure_does_not_break_the_call(caplog):
    orch = make_orchestrator(database_url="postgresql://propview_app:x@127.0.0.1:1/none", tenant_id="t")
    orch._maybe_open_call()
    await drain(orch)
    orch._gemini.send_text.assert_awaited_once()
    assert orch._opening_done.is_set()
    assert "Failed to record opening consent" in caplog.text


@pytest.mark.asyncio
async def test_opening_can_be_disabled_for_tests_only():
    orch = make_orchestrator(opening_disclosure=False)
    orch._maybe_open_call()
    await drain(orch)
    orch._gemini.send_text.assert_awaited_once_with(GREETING_KICKOFF_TEXT)
    assert played_clips(orch) == []
