"""
PV-PRIV-01: PII redaction before anything reaches a log line.

Before this existed, tool arguments (caller name, phone, email, budget),
Fair Housing utterances and whole SIP attribute dumps (caller number,
dialed number) went to stdout verbatim, and from there to whatever log
pipeline the worker runs under. Logs are retained, copied and read far
more widely than the database, and none of it is RLS-scoped.

Three layers, cheapest first:

1. Call sites stop logging raw values in the first place: tool calls log
   the tool name plus argument *keys*, Fair Housing logs a match and a
   length, SIP dumps log attribute keys. See `summarize_tool_args` and
   `safe_attributes`.
2. `log_event` (telemetry.py) passes every structured payload through
   `redact_payload` before serialising it.
3. `install()` sets a logging record factory that redacts the fully
   formatted message (and any exception text) of *every* record created
   in the process, including third-party libraries' records -- so a site
   nobody remembered to fix is still covered.

Regex-only on purpose. Presidio (services/compliance/pii_masking.py) is
right for persisted transcripts, but spaCy NER on every log record would
put tens of milliseconds of CPU on the real-time audio event loop. What
regex cannot do is recognise a bare name -- that gap is why layer 1
exists rather than relying on this module alone.

Phone numbers are not just masked but replaced by a keyed hash
(`<PHONE:1a2b3c4d>`), so one caller's activity can still be correlated
across log lines without the number itself being recoverable. The key is
`LOG_HASH_KEY`; if unset, a random per-process key is used (hashes then
correlate within one worker process only). A plain unkeyed hash would
not be enough: the space of phone numbers is small enough to brute-force.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "compliance"))
from guardrails import CARD_PLACEHOLDER, mask_card_numbers  # noqa: E402

_HASH_KEY = (os.environ.get("LOG_HASH_KEY") or "").encode() or secrets.token_bytes(32)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# E.164 (+ then 8-15 digits, optional single separators) or a NANP-shaped
# 10/11-digit number. Lookarounds on digits only, so "sip_+15555550123"
# (a SIP participant identity) is still caught.
PHONE_RE = re.compile(
    r"(?<!\d)(?:\+\d(?:[\s.-]?\d){7,14}|(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4})(?!\d)"
)
SSN_RE = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
# Any 13-19 digit run, Luhn-valid or not: over-masking a log is cheap.
LONG_DIGITS_RE = re.compile(r"(?<!\d)(?:\d[\s-]?){12,18}\d(?!\d)")


def hash_identifier(value: str | None) -> str:
    """Stable, non-reversible short token for a phone number or similar."""
    if not value:
        return "none"
    normalized = re.sub(r"[^\d+]", "", value) or value
    return hmac.new(_HASH_KEY, normalized.encode(), hashlib.sha256).hexdigest()[:10]


def redact_text(text: str) -> str:
    if not text:
        return text
    text, _ = mask_card_numbers(text)
    text = LONG_DIGITS_RE.sub(CARD_PLACEHOLDER, text)
    text = EMAIL_RE.sub("<EMAIL>", text)
    text = SSN_RE.sub("<SSN>", text)
    text = PHONE_RE.sub(lambda match: f"<PHONE:{hash_identifier(match.group(0))}>", text)
    return text


def redact_payload(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {key: redact_payload(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_payload(item) for item in value]
    return value


def summarize_tool_args(args: dict | None) -> dict:
    """What a log line may say about a tool call's arguments: their keys."""
    return {"arg_keys": sorted((args or {}).keys())}


def safe_attributes(attributes: dict | None) -> dict:
    """A SIP participant's attributes with every value hashed. Keeps the
    diagnostic point of an attribute dump (which keys exist) without
    writing caller or dialed numbers to the log."""
    return {key: f"<{hash_identifier(str(value))}>" for key, value in (attributes or {}).items()}


class RedactingFilter(logging.Filter):
    """Handler- or logger-level filter. `install()` is the process-wide
    path; this class exists for handlers configured elsewhere."""

    def filter(self, record: logging.LogRecord) -> bool:
        _redact_record(record)
        return True


def _redact_record(record: logging.LogRecord) -> None:
    if getattr(record, "_pv_redacted", False):
        return
    try:
        message = record.getMessage()
    except Exception:  # noqa: BLE001 -- a malformed format string must not lose the record
        message = str(record.msg)
    record.msg = redact_text(message)
    record.args = None
    if record.exc_info and not record.exc_text:
        record.exc_text = redact_text(logging.Formatter().formatException(record.exc_info))
    elif record.exc_text:
        record.exc_text = redact_text(record.exc_text)
    record._pv_redacted = True


_installed = False


def install() -> None:
    """Redact every log record created in this process from now on.
    Idempotent."""
    global _installed
    if _installed:
        return
    previous_factory = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = previous_factory(*args, **kwargs)
        _redact_record(record)
        return record

    logging.setLogRecordFactory(factory)
    _installed = True
