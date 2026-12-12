"""Test-only: step a caller up through the REAL PV-CALLER-01 flow
(send_verification_code -> read the code out of the mocked SMS ->
confirm_verification_code), so tests exercising cancel/reschedule go through
the same gate production does instead of writing Redis state behind its back.
"""

from __future__ import annotations

import os
import re
import uuid
from unittest.mock import MagicMock, patch

import redis

import _call_token_helper as call_tokens
from tools._caller_verification import _number_sends_key


def reset_number_limit(tenant_id: str, phone_number: str) -> None:
    """The per-number hourly SMS cap is real and outlives a test run, so
    suites that verify the same synthetic number many times clear it."""
    client = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379"))
    try:
        client.delete(_number_sends_key(tenant_id, phone_number))
    finally:
        client.close()


def send_code(client, tenant_id: str, phone_number: str, call_id: str):
    """Returns (response, code_or_None, twilio_mock)."""
    twilio = MagicMock()
    twilio.messages.create.return_value = MagicMock(sid=f"SM_verify_{uuid.uuid4().hex[:10]}")
    with patch("sms_dispatch.Client", return_value=twilio):
        resp = client.post(
            "/tools/call",
            json={"name": "send_verification_code", "args": {}},
            headers=call_tokens.headers(tenant_id, phone_number, call_id=call_id),
        )
    code = None
    if twilio.messages.create.called:
        match = re.search(r"\b(\d{6})\b", twilio.messages.create.call_args.kwargs["body"])
        code = match.group(1) if match else None
    return resp, code, twilio


def confirm(client, tenant_id: str, phone_number: str, call_id: str, code: str):
    return client.post(
        "/tools/call",
        json={"name": "confirm_verification_code", "args": {"code": code}},
        headers=call_tokens.headers(tenant_id, phone_number, call_id=call_id),
    )


def verify(client, tenant_id: str, phone_number: str, call_id: str) -> None:
    reset_number_limit(tenant_id, phone_number)
    resp, code, _ = send_code(client, tenant_id, phone_number, call_id)
    assert resp.status_code == 200 and resp.json()["result"]["code_sent"] is True, resp.text
    assert code is not None
    resp = confirm(client, tenant_id, phone_number, call_id, code)
    assert resp.json()["result"] == {"verified": True}, resp.text
