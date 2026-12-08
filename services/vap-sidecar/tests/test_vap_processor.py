"""
PROP-202/PROP-207: Tests for the Silero VAD speech-activity detector.

Uses a real 8s speech+silence recording (tests/fixtures/sample_speech.wav,
trimmed from silero-vad's own MIT-licensed test fixture at
https://github.com/snakers4/silero-vad/blob/master/tests/data/test.wav)
run through the real ONNX model -- not mocked, since the whole point is to
verify actual speech/silence transitions are detected, and synthetic tones
don't exercise the model's real feature space.

Run: python -m pytest tests/test_vap_processor.py -v
"""

import sys
import wave
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vap_processor import SAMPLE_RATE_HZ, SpeechActivityDetector

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "sample_speech.wav"


def _read_pcm16(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == SAMPLE_RATE_HZ
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2
        return w.readframes(w.getnframes())


def test_detects_at_least_one_speech_start_and_end_in_real_audio():
    detector = SpeechActivityDetector()
    pcm = _read_pcm16(FIXTURE)

    events = detector.process(pcm)

    kinds = [e.kind for e in events]
    assert "speech_started" in kinds
    assert "speech_ended" in kinds
    # First transition in this fixture is speech (starts near sample 0).
    assert kinds[0] == "speech_started"


def test_pure_silence_yields_no_events():
    detector = SpeechActivityDetector()
    silence = b"\x00\x00" * SAMPLE_RATE_HZ * 2  # 2s of digital silence

    events = detector.process(silence)

    assert events == []


def test_process_handles_arbitrary_chunk_sizes_not_aligned_to_window():
    # LiveKit delivers 20ms frames (640 bytes at 16kHz) -- not a multiple
    # of Silero's 512-sample/1024-byte window. Feed it that way and confirm
    # results match feeding the whole buffer at once.
    pcm = _read_pcm16(FIXTURE)

    whole = SpeechActivityDetector().process(pcm)

    chunked_detector = SpeechActivityDetector()
    chunk_size = 640
    chunked_events = []
    for i in range(0, len(pcm), chunk_size):
        chunked_events.extend(chunked_detector.process(pcm[i : i + chunk_size]))

    assert [e.kind for e in chunked_events] == [e.kind for e in whole]


def test_reset_clears_state_and_buffer():
    detector = SpeechActivityDetector()
    pcm = _read_pcm16(FIXTURE)
    detector.process(pcm[:4000])  # partial window left in the buffer

    detector.reset()

    assert detector._byte_buffer == bytearray()
    # A clean re-run after reset should reproduce the first event.
    events = detector.process(pcm)
    assert events[0].kind == "speech_started"


# --- minimum speech duration ------------------------------------------
#
# Added 2026-12-03. Silero's VADIterator triggers on the first 32ms window
# above threshold, which made barge-in fire on knocks, breaths and room
# noise: 12 of 13 predictive barge-ins on a real Tier 3 call were never
# confirmed by Gemini, and each one clipped the agent mid-word.


def _blip(duration_ms: int, speech: bytes) -> bytes:
    """A short burst of real speech surrounded by silence -- the shape of
    a cough or a knock as far as the detector is concerned."""
    burst = speech[: SAMPLE_RATE_HZ * 2 * duration_ms // 1000]
    pad = b"\x00\x00" * SAMPLE_RATE_HZ  # 1s of silence either side
    return pad + burst + pad


def test_a_short_blip_is_not_reported_as_speech():
    speech = _read_pcm16(FIXTURE)
    detector = SpeechActivityDetector(min_speech_duration_ms=200)

    events = detector.process(_blip(64, speech))

    assert events == [], f"a 64ms blip must not trigger barge-in, got {events}"


def test_sustained_speech_is_still_reported():
    speech = _read_pcm16(FIXTURE)
    detector = SpeechActivityDetector(min_speech_duration_ms=200)

    events = detector.process(speech)

    assert any(e.kind == "speech_started" for e in events)


def test_zero_duration_restores_the_raw_hair_trigger():
    """The old behaviour stays reachable, so the trade against PROP-203's
    80ms target can be measured rather than argued about."""
    speech = _read_pcm16(FIXTURE)
    detector = SpeechActivityDetector(min_speech_duration_ms=0)

    events = detector.process(_blip(64, speech))

    assert any(e.kind == "speech_started" for e in events)


def test_the_reported_onset_is_the_true_onset_not_the_decision_point():
    """Holding a start back must not shift the timestamp -- callers use it
    to reason about when the caller actually began speaking."""
    speech = _read_pcm16(FIXTURE)
    eager = SpeechActivityDetector(min_speech_duration_ms=0).process(speech)
    patient = SpeechActivityDetector(min_speech_duration_ms=200).process(speech)

    first_eager = next(e for e in eager if e.kind == "speech_started")
    first_patient = next(e for e in patient if e.kind == "speech_started")
    assert first_patient.sample_offset == first_eager.sample_offset


def test_every_reported_end_has_a_reported_start():
    """Dropping a start without dropping its end would leave the
    orchestrator with an unpaired event."""
    speech = _read_pcm16(FIXTURE)
    detector = SpeechActivityDetector(min_speech_duration_ms=200)

    open_speech = False
    for event in detector.process(speech):
        if event.kind == "speech_started":
            assert not open_speech
            open_speech = True
        else:
            assert open_speech, "speech_ended with no matching speech_started"
            open_speech = False
