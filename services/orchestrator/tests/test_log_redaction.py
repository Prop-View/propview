"""PV-PRIV-01: PII never reaches a log line.

Covers the redaction helpers, the process-wide record factory, the
structured log_event path, and the known raw-PII call sites (tool-call
logging, Fair Housing shadow log, SIP participant identity).

Synthetic numbers only.

Run: python -m pytest tests/test_log_redaction.py -v
"""

import io
import json
import logging
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "gemini-client"))

import log_redaction  # noqa: E402
from log_redaction import (  # noqa: E402
    RedactingFilter,
    hash_identifier,
    redact_payload,
    redact_text,
    safe_attributes,
    summarize_tool_args,
)

PHONE = "+15555550123"
EMAIL = "jane.doe@example.com"
CARD = "4111 1111 1111 1111"


@pytest.mark.parametrize(
    "raw,secret",
    [
        (f"caller {PHONE} asked", PHONE),
        ("call (555) 555-0123 tomorrow", "555-0123"),
        ("participant sip_+15555550123 joined", "5555550123"),
        (f"email {EMAIL}", EMAIL),
        (f"card {CARD}", "4111"),
        ("ssn 123-45-6789", "123-45-6789"),
    ],
)
def test_redact_text_removes_pii(raw, secret):
    assert secret not in redact_text(raw)


def test_phone_numbers_become_stable_keyed_hashes():
    first, second = redact_text(f"a {PHONE}"), redact_text("b +1 555 555 0123")
    token = f"<PHONE:{hash_identifier(PHONE)}>"
    assert token in first and token in second  # same caller correlates across lines
    assert hash_identifier(PHONE) != hash_identifier("+15555550124")


def test_ordinary_numbers_survive():
    text = "latency 1234.5ms at 2026-12-11T10:22:33Z, budget 650000, room call-42"
    assert redact_text(text) == text


def test_redact_payload_recurses():
    payload = {"a": PHONE, "b": [EMAIL, {"c": CARD}], "n": 3}
    redacted = json.dumps(redact_payload(payload))
    for secret in (PHONE, EMAIL, "4111"):
        assert secret not in redacted
    assert redact_payload(payload)["n"] == 3


def test_tool_args_logged_as_keys_only():
    summary = summarize_tool_args({"name": "Jane Doe", "phone": PHONE, "budget_max": 600000})
    assert summary == {"arg_keys": ["budget_max", "name", "phone"]}


def test_safe_attributes_keeps_keys_hashes_values():
    attrs = safe_attributes({"sip.phoneNumber": PHONE, "sip.trunkPhoneNumber": "+15555550100"})
    assert set(attrs) == {"sip.phoneNumber", "sip.trunkPhoneNumber"}
    assert PHONE not in json.dumps(attrs)


def _capture(logger_name: str):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger(logger_name)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    return logger, stream, handler


def test_filter_redacts_formatted_message_and_exception():
    logger, stream, handler = _capture("test_redaction_filter")
    handler.addFilter(RedactingFilter())
    try:
        raise ValueError(f"lookup failed for {EMAIL}")
    except ValueError:
        logger.exception("caller %s failed", PHONE)
    output = stream.getvalue()
    assert PHONE not in output and EMAIL not in output
    assert "<EMAIL>" in output and "Traceback" in output


def test_install_covers_every_logger_including_third_party(monkeypatch):
    original = logging.getLogRecordFactory()
    monkeypatch.setattr(log_redaction, "_installed", False)
    try:
        log_redaction.install()
        logger, stream, _ = _capture("some.third_party.library")
        logger.info("dialed %s from %s", "+15555550100", PHONE)
        assert "555555" not in stream.getvalue()
    finally:
        logging.setLogRecordFactory(original)


def test_log_event_payload_is_redacted():
    from telemetry import log_event

    logger, stream, handler = _capture("structured_events")
    try:
        log_event("x", "room", payload={"participant": f"sip_{PHONE}", "error": f"bad {EMAIL}"})
    finally:
        logger.removeHandler(handler)
    out = stream.getvalue()
    assert '"event": "x"' in out  # the line was captured, so the check below is not vacuous
    assert PHONE not in out and EMAIL not in out


# ---- the call sites that used to log raw PII ----


class FakeRoom:
    name = "log-redaction-room"


@pytest.mark.asyncio
async def test_tool_call_log_has_no_argument_values(caplog, capsys):
    from gemini_live_client import ToolCallRequest

    import orchestrator as orchestrator_module
    from orchestrator import CallOrchestrator

    gemini = MagicMock()
    gemini.send_tool_response = AsyncMock()
    orch = CallOrchestrator(room=FakeRoom(), gemini_session=gemini, opening_disclosure=False)
    orch._publish_source = MagicMock()
    orch._tool_client = MagicMock()
    orch._tool_client.call_tool = AsyncMock(return_value={"ok": True})
    player = MagicMock(start=MagicMock(), stop=AsyncMock(), played=False)
    original = orchestrator_module.VocalFillerPlayer
    orchestrator_module.VocalFillerPlayer = MagicMock(return_value=player)
    try:
        with caplog.at_level(logging.INFO):
            await orch._handle_tool_call(
                ToolCallRequest(id="1", name="update_lead_qualification", args={"name": "Jane Roe", "email": EMAIL})
            )
    finally:
        orchestrator_module.VocalFillerPlayer = original
    everything = caplog.text + capsys.readouterr().out
    assert "Jane Roe" not in everything and EMAIL not in everything
    assert "arg_keys" in everything


@pytest.mark.asyncio
async def test_fair_housing_shadow_log_has_no_utterance(caplog, capsys):
    from orchestrator import CallOrchestrator

    orch = CallOrchestrator(room=FakeRoom(), gemini_session=MagicMock(), fair_housing_enforce=False)
    utterance = "Is this a good neighborhood for Hispanic families? I'm Jane Roe"
    with caplog.at_level(logging.INFO):
        orch._screen_caller_utterance(utterance)
    everything = caplog.text + capsys.readouterr().out
    assert "Fair Housing match" in everything
    assert "Hispanic" not in everything and "Jane Roe" not in everything
