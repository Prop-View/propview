"""
PROP-305: Unit tests for the vocal filler player -- verifies it only
plays when the tool call actually runs past the delay threshold, and that
stop() cancels cleanly mid-clip. Uses a fake AudioSource and a short
synthetic clip (not the real ~2-4s recordings) to keep this fast.

Run: python -m pytest tests/test_vocal_filler.py -v
"""

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import vocal_filler
from vocal_filler import ACK_PREFIX, BYTES_PER_FRAME, SAMPLE_RATE_HZ, TOOL_PREFIX, VocalFillerPlayer

# 5 frames of fake "audio" -- big enough to take a few event-loop ticks to
# play out, small enough to keep tests fast.
FAKE_CLIP = b"\x01\x02" * (BYTES_PER_FRAME // 2) * 5


@pytest.fixture(autouse=True)
def fake_clips(request, monkeypatch):
    # Opt out with @pytest.mark.real_clips for the tests that are *about*
    # clip loading itself -- stubbing _get_filler_clips there would hide
    # the very thing under test.
    if request.node.get_closest_marker("real_clips"):
        return
    monkeypatch.setattr(vocal_filler, "_get_filler_clips", lambda prefix: [FAKE_CLIP])


@pytest.mark.asyncio
async def test_fast_tool_call_never_triggers_filler():
    publish_source = AsyncMock()
    filler = VocalFillerPlayer(publish_source, delay_seconds=1.0)

    filler.start()
    await filler.stop()  # simulates a tool call resolving well before the delay

    assert filler.played is False
    publish_source.capture_frame.assert_not_called()


@pytest.mark.asyncio
async def test_slow_tool_call_triggers_filler_playback():
    publish_source = AsyncMock()
    filler = VocalFillerPlayer(publish_source, delay_seconds=0.01)

    filler.start()
    await filler._task  # let it finish playing the whole (short, fake) clip

    assert filler.played is True
    assert publish_source.capture_frame.call_count == 5


@pytest.mark.asyncio
async def test_stop_mid_playback_cancels_immediately():
    publish_source = AsyncMock()

    # capture_frame "takes time" so stop() has something to interrupt --
    # side_effect must itself be a coroutine function for AsyncMock to
    # actually await it (a plain lambda returning a coroutine is just
    # used as the call's return value, never awaited).
    async def slow_capture_frame(*_args):
        await asyncio.sleep(0.05)

    publish_source.capture_frame.side_effect = slow_capture_frame
    filler = VocalFillerPlayer(publish_source, delay_seconds=0.01)

    filler.start()
    # Long enough for at least one capture_frame to *complete*: `played`
    # now flips only once a frame has actually been accepted by the
    # source, not merely when the delay timer fired. _handle_tool_call
    # keys "is there filler audio worth cutting from the playout queue?"
    # on that flag, and cutting when there is none truncates Gemini's own
    # speech instead.
    await asyncio.sleep(0.1)
    await filler.stop()

    assert filler.played is True
    assert publish_source.capture_frame.call_count < 5  # cut off before the clip finished


# --- the ack_* clip set -------------------------------------------------
#
# These exercise the real bundled WAVs, not FAKE_CLIP: the whole point of
# the ack set is that it is the *first* thing a caller hears back, so a
# missing, malformed, or wrong-rate file is a production defect that the
# fake-clip tests above would happily sail past.


@pytest.mark.parametrize("prefix", [TOOL_PREFIX, ACK_PREFIX])
def test_bundled_clips_exist_and_are_playable(prefix):
    clips = vocal_filler._load_filler_clips(prefix)
    assert clips, (
        f"no {prefix}*.wav bundled in {vocal_filler.FILLER_DIR} -- "
        "run generate_filler_clips.py"
    )
    # _load_filler_clips skips anything that is not 24kHz mono PCM16, so a
    # non-empty result already proves format; check they carry real audio.
    for clip in clips:
        assert len(clip) >= BYTES_PER_FRAME


def test_ack_clips_are_short_enough_to_be_a_bridge():
    """An ack covers the gap before Gemini speaks. If one runs long it
    stops being a bridge and starts colliding with the real answer, which
    stop() can only truncate mid-word."""
    for clip in vocal_filler._load_filler_clips(ACK_PREFIX):
        seconds = len(clip) / 2 / SAMPLE_RATE_HZ
        assert seconds < 1.5, f"ack clip is {seconds:.2f}s -- too long to bridge with"


@pytest.mark.real_clips
def test_clip_sets_are_cached_separately(monkeypatch):
    """One shared cache slot for both prefixes would serve tool_* audio
    to the ack path (or the reverse) depending purely on which fired
    first in a given process."""
    monkeypatch.setattr(vocal_filler, "_filler_clips_cache", {})
    calls = []
    monkeypatch.setattr(
        vocal_filler, "_load_filler_clips", lambda prefix: calls.append(prefix) or [prefix.encode()]
    )

    assert vocal_filler._get_filler_clips(TOOL_PREFIX) == [TOOL_PREFIX.encode()]
    assert vocal_filler._get_filler_clips(ACK_PREFIX) == [ACK_PREFIX.encode()]
    vocal_filler._get_filler_clips(TOOL_PREFIX)  # second hit must be cached

    assert calls == [TOOL_PREFIX, ACK_PREFIX]


@pytest.mark.real_clips
@pytest.mark.asyncio
async def test_player_plays_from_its_own_prefix(monkeypatch):
    monkeypatch.setattr(vocal_filler, "_filler_clips_cache", {})
    monkeypatch.setattr(vocal_filler, "_load_filler_clips", lambda prefix: [prefix.encode() * BYTES_PER_FRAME])

    publish_source = AsyncMock()
    filler = VocalFillerPlayer(publish_source, delay_seconds=0.01, prefix=ACK_PREFIX)
    filler.start()
    await filler._task

    played = b"".join(call.args[0].data for call in publish_source.capture_frame.call_args_list)
    assert played.startswith(ACK_PREFIX.encode())
