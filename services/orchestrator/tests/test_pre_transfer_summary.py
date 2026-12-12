"""
PROP-504: Unit tests for the pre-transfer SMS summary builder -- pure
function, no DB/network needed.

Run: python -m pytest tests/test_pre_transfer_summary.py -v
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pre_transfer_summary import MAX_REASON_CHARS, MAX_SMS_BODY_CHARS, build_pre_transfer_summary


def test_includes_caller_phone_and_reason():
    body = build_pre_transfer_summary("+15555550123", "asked for a human", None)
    assert "+15555550123" in body
    assert "asked for a human" in body


def test_missing_phone_number_shows_unknown():
    body = build_pre_transfer_summary(None, None, None)
    assert "unknown" in body


def test_includes_lead_snapshot_fields():
    lead = {"intent": "buy", "budget_min": 500000, "budget_max": 600000, "timeline": "immediate", "priority": "high"}
    body = build_pre_transfer_summary("+15555550123", None, lead)
    assert "intent=buy" in body
    assert "budget=500000-600000" in body
    assert "timeline=immediate" in body
    assert "priority=high" in body


def test_omits_lead_line_when_snapshot_has_no_useful_fields():
    body = build_pre_transfer_summary("+15555550123", None, {"intent": None, "priority": None})
    assert "Lead:" not in body


def test_never_includes_transcript_text():
    """PV-PRIV-09: no caller words reach the broker's phone. The builder
    no longer even accepts a transcript."""
    import inspect

    assert "transcript_lines" not in inspect.signature(build_pre_transfer_summary).parameters
    body = build_pre_transfer_summary("+15555550123", "caller asked for a human", {"intent": "buy"})
    assert "Recent" not in body
    assert "Caller:" not in body


def test_reason_is_redacted_and_capped():
    """The reason is model-written and can quote the caller."""
    body = build_pre_transfer_summary(
        "+15555550123",
        "wants a call back on +15555550199 or jane@example.com, card 4111 1111 1111 1111 " + "x" * 500,
        None,
    )
    reason_line = next(line for line in body.splitlines() if line.startswith("Reason:"))
    assert "+15555550199" not in reason_line
    assert "jane@example.com" not in reason_line
    assert "4111" not in reason_line
    assert len(reason_line) <= len("Reason: ") + MAX_REASON_CHARS


def test_truncates_to_max_length():
    body = build_pre_transfer_summary("+15555550123", "reason " * 400, {"intent": "buy"})
    assert len(body) <= MAX_SMS_BODY_CHARS
