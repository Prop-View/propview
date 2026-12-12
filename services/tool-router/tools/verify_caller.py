"""send_verification_code / confirm_verification_code (PV-CALLER-01).

The two tools Gemini uses to step a caller up before cancel_appointment or
reschedule_appointment will act. The logic and its reasoning live in
_caller_verification.py. These are the thin tool-facing wrappers plus the
SMS send.
"""

from __future__ import annotations

import sys
from pathlib import Path

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from redis_client import get_redis_client
from tools._caller_verification import check_code, issue_code
from tools._tenant_settings import get_tenant_operational_settings

sys.path.append(str(Path(__file__).resolve().parent.parent.parent / "scheduling"))  # append, not insert(0) -- see _calendar_context.py
from sms_dispatch import SmsDispatchError, send_sms  # noqa: E402
from usage_metering import record_usage_event  # noqa: E402


class SendVerificationCodeArgs(BaseModel):
    """No arguments on purpose: the code always goes to the number the call
    comes from (taken from the signed call token), never to a number the
    caller -- or the model -- names."""

    model_config = ConfigDict(extra="forbid")


class ConfirmVerificationCodeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(
        ...,
        description="The 6-digit code the caller read back, digits only.",
        pattern=r"^[0-9]{6}$",
    )


def build_verification_sms(agency_name: str, code: str) -> str:
    return (
        f"{agency_name}: your verification code is {code}. It expires in 10 minutes. "
        "If you didn't just call us, ignore this message."
    )


async def send_verification_code(
    connection: asyncpg.Connection,
    args: SendVerificationCodeArgs,
    *,
    tenant_id: str,
    call_id: str,
    caller_phone_number: str | None = None,
    lead_id: int | None = None,
) -> dict:
    issued = await issue_code(get_redis_client(), tenant_id, call_id, caller_phone_number or "")
    if issued.code is None:
        return {"code_sent": False, "reason": issued.refused_reason}

    settings = await get_tenant_operational_settings(connection, tenant_id)
    try:
        message_sid = await send_sms(
            caller_phone_number,
            build_verification_sms(settings.agency_name, issued.code),
            from_number=settings.sms_sender_number,
        )
    except SmsDispatchError:
        return {"code_sent": False, "reason": "sms_unavailable"}
    await record_usage_event(connection, tenant_id, "sms", message_sid, metadata={"purpose": "caller_verification"})
    # The code itself is never returned to the model, so it can't be read
    # out by the agent or leak into transcripts and tool logs.
    return {"code_sent": True, "expires_in_minutes": 10}


async def confirm_verification_code(
    connection: asyncpg.Connection,
    args: ConfirmVerificationCodeArgs,
    *,
    tenant_id: str,
    call_id: str,
    caller_phone_number: str | None = None,
    lead_id: int | None = None,
) -> dict:
    result = await check_code(get_redis_client(), tenant_id, call_id, caller_phone_number, args.code)
    response: dict = {"verified": result.verified}
    if not result.verified:
        response["reason"] = result.reason
        if result.attempts_remaining is not None:
            response["attempts_remaining"] = result.attempts_remaining
    return response
