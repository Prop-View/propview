"""
PROP-504: Builds the pre-transfer context SMS sent to the human broker
before the call is bridged to them -- the plan's demo scenario: "dispatches
SMS context to Sarah, and bridges the call to her cell phone."

Pulled out as a pure function (no orchestrator/DB/network dependency) so
it's trivially unit-testable -- the actual data comes from what the
orchestrator already has in memory (no extra DB round trip): the most
recent update_lead_qualification result.

PV-PRIV-09 (2026-12-11): the SMS no longer carries any transcript text.
It used to include the caller's last three lines verbatim, unmasked --
whatever the caller said (names, addresses, an email, a card number) was
copied into an SMS on the broker's personal phone, outside every
retention and access control this system has. Now it carries the
caller's number (the broker needs it to call back if the transfer
drops), the reason the transfer was requested (redacted: phones, emails
and card numbers masked, length-capped), and the structured lead fields.
The full, PII-masked transcript stays in the dashboard's call detail.
"""

from __future__ import annotations

from log_redaction import redact_text

MAX_SMS_BODY_CHARS = 1500  # keep it well under typical carrier segment limits
MAX_REASON_CHARS = 200


def build_pre_transfer_summary(
    caller_phone_number: str | None,
    reason: str | None,
    lead_snapshot: dict | None,
) -> str:
    lines = [f"Incoming transfer -- caller: {caller_phone_number or 'unknown'}"]

    if reason:
        # Model-written free text: it can quote the caller.
        lines.append(f"Reason: {redact_text(reason)[:MAX_REASON_CHARS]}")

    if lead_snapshot:
        parts = []
        if lead_snapshot.get("intent"):
            parts.append(f"intent={lead_snapshot['intent']}")
        budget_min, budget_max = lead_snapshot.get("budget_min"), lead_snapshot.get("budget_max")
        if budget_min is not None or budget_max is not None:
            parts.append(f"budget={budget_min or '?'}-{budget_max or '?'}")
        if lead_snapshot.get("timeline"):
            parts.append(f"timeline={lead_snapshot['timeline']}")
        if lead_snapshot.get("priority"):
            parts.append(f"priority={lead_snapshot['priority']}")
        if parts:
            lines.append("Lead: " + ", ".join(parts))

    return "\n".join(lines)[:MAX_SMS_BODY_CHARS]
