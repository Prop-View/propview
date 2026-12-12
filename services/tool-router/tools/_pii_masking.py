"""PV-PRIV-02 (Tool Router part): mask PII in model-authored free text
before it is persisted.

What the Tool Router writes, and why only two fields are masked:

- `contacts.full_name` (update_lead_qualification's `caller_full_name`) and
  `appointments.agent_name` (book_site_visit's `agent_name`) are the only
  strings the *model* chooses that reach Postgres. They are meant to hold a
  person's name, so PERSON is deliberately NOT masked -- that is the
  intended content of a structured contact column. What is masked is
  everything that is never part of a name: phone numbers, email addresses,
  card numbers, SSNs and bank/account-like digit runs. A caller reading a
  card number while the model is capturing their name is exactly how one
  would end up in the CRM.
- `contacts.phone_number` comes from the signed call token, not the model,
  and is the contact key: intended, not masked.
- Everything else these tools persist is typed (Literal enums, numbers,
  ids, ISO datetimes). Nothing in the Tool Router writes `leads.notes`; that
  column is written only by the Admin API.

Why not services/compliance's Presidio `mask_pii`: the Tool Router image
(services/tool-router/Dockerfile) copies only this directory and installs
requirements.lock, which has neither presidio nor spaCy. Importing it would
work in the dev venv and crash in the container. The placeholders below
match Presidio's (`<PHONE_NUMBER>`, ...) so masked data looks the same
wherever it was masked. Swapping to Presidio needs a Dockerfile/lockfile
change outside this service's ownership -- recorded as a residual.
"""

from __future__ import annotations

import re

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_SSN = re.compile(r"\b\d{3}[- ]\d{2}[- ]\d{4}\b")
# Any run of digits possibly broken by spaces, dashes, dots or brackets,
# optionally led by "+". Classified below by digit count / Luhn.
_DIGIT_RUN = re.compile(r"\+?\(?\d[\d\s().\-]{2,}\d")


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _classify(match: re.Match) -> str:
    raw = match.group(0)
    digits = re.sub(r"\D", "", raw)
    if 13 <= len(digits) <= 19 and _luhn_ok(digits):
        return "<CREDIT_CARD>"
    if len(digits) == 9:
        return "<US_SSN>"
    if 10 <= len(digits) <= 15 and (raw.startswith("+") or len(digits) in (10, 11)):
        return "<PHONE_NUMBER>"
    if len(digits) >= 6:
        return "<US_BANK_NUMBER>"
    return raw  # short numbers ("3rd", "Jr. 2") are not PII


def mask_non_name_pii(text: str | None) -> str | None:
    """Mask every non-PERSON PII entity in a name-like free-text field."""
    if not text:
        return text
    masked = _EMAIL.sub("<EMAIL_ADDRESS>", text)
    masked = _SSN.sub("<US_SSN>", masked)
    masked = _DIGIT_RUN.sub(_classify, masked)
    return masked
