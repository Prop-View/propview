"""Shared fakes for the 2026-12-11 security-control tests.

The orchestrator's audio path is LiveKit's; these tests replace only the
AudioSource (a MagicMock recording captured frames) and the room. Redis
and Postgres are real, per CLAUDE.md section 4.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "gemini-client"))

from orchestrator import CallOrchestrator  # noqa: E402


class FakeRoom:
    def __init__(self, name: str | None = None):
        self.name = name or f"sec-test-{uuid.uuid4().hex[:8]}"
        self.handlers: dict[str, list] = {}
        self.remote_participants: dict = {}

    def on(self, event, handler=None):
        self.handlers.setdefault(event, []).append(handler)
        return handler


def make_orchestrator(**kwargs) -> CallOrchestrator:
    gemini = kwargs.pop("gemini_session", None) or MagicMock()
    if not isinstance(getattr(gemini, "send_text", None), AsyncMock):
        gemini.send_text = AsyncMock()
    gemini.send_tool_response = AsyncMock()
    room = kwargs.pop("room", None) or FakeRoom()
    orch = CallOrchestrator(room=room, gemini_session=gemini, **kwargs)
    source = MagicMock()
    source.capture_frame = AsyncMock()
    source.wait_for_playout = AsyncMock()
    orch._publish_source = source
    return orch


def with_transfer(orch: CallOrchestrator) -> CallOrchestrator:
    """Configure a working (mocked LiveKit) transfer path."""
    orch._lk_api = MagicMock()
    orch._lk_api.sip.transfer_sip_participant = AsyncMock()
    orch._broker_phone_number = "+15555550100"
    orch._caller_identity = "sip_+15555550123"
    return orch


def played_clips(orch: CallOrchestrator) -> list[str]:
    """Texts of the orchestrator recordings that played, in order."""
    import system_clips

    known = {clip.text for clip in system_clips.ALL_CLIPS}
    return [line.removeprefix("Agent: ") for line in orch._transcript_lines if line.removeprefix("Agent: ") in known]


async def drain(orch: CallOrchestrator, rounds: int = 5) -> None:
    for _ in range(rounds):
        pending = [task for task in orch._tasks if not task.done()]
        if not pending:
            return
        await asyncio.gather(*pending, return_exceptions=True)
