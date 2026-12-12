"""
PV-CALLER-01 (docs/security/02-control-matrix.csv): step-up verification of
the caller before anything account-specific is disclosed or changed.

The problem it closes: cancel/reschedule used to act on "every upcoming
appointment for the contact whose phone number is the caller ID". Caller ID
is trivially spoofable on the PSTN, so anyone who knew a person's number
could cancel or move their viewing and hear its time and property read back.
A cloned voice doesn't help either. Neither voice nor caller ID is
authentication.

The fix: a one-time code SMSed to the number the call claims to come from.
Someone spoofing a victim's number never receives that text, the victim
does. Only a caller who reads back the code holds the number, and only that
call is marked verified.

Design notes
- Scope is one call (call_id from the signed call token, PV-AUTH-04), bound
  to the exact number that was verified. A different number on the same call
  is not verified.
- Codes are 6 digits from `secrets`, stored only as a salted SHA-256, valid
  10 minutes, 5 wrong attempts and the code is burned.
- SMS-bombing guard: at most 3 codes per call and 5 per number per hour
  across all calls, so a spoofer can't use this to flood a victim with texts.
- NIST SP 800-63B treats SMS/PSTN out-of-band as RESTRICTED (SIM-swap,
  number porting). Acceptable here as transaction confirmation for a
  low-value action (moving a viewing). It is not account authentication.
  Recorded as residual risk in docs/security/01-threat-model.md (VOICE-02).
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass

from redis.asyncio import Redis

CODE_TTL_SECONDS = 10 * 60
VERIFIED_TTL_SECONDS = 4 * 60 * 60  # matches the call-context lifetime
MAX_ATTEMPTS_PER_CODE = 5
MAX_SENDS_PER_CALL = 3
MAX_SENDS_PER_NUMBER_PER_HOUR = 5
NUMBER_WINDOW_SECONDS = 60 * 60

_E164 = re.compile(r"^\+[1-9][0-9]{6,14}$")


def is_verifiable_number(phone_number: str | None) -> bool:
    """Withheld/unknown callers (orchestrator uses `unknown-<room>`) can
    never be verified -- there's no number to text."""
    return bool(phone_number) and bool(_E164.match(phone_number))


def _code_key(tenant_id: str, call_id: str) -> str:
    return f"caller_verify:code:{tenant_id}:{call_id}"


def _verified_key(tenant_id: str, call_id: str) -> str:
    return f"caller_verify:ok:{tenant_id}:{call_id}"


def _call_sends_key(tenant_id: str, call_id: str) -> str:
    return f"caller_verify:sends:{tenant_id}:{call_id}"


def _number_sends_key(tenant_id: str, phone_number: str) -> str:
    return f"caller_verify:number:{tenant_id}:{phone_number}"


def _hash(salt: str, code: str) -> str:
    return hashlib.sha256(f"{salt}:{code}".encode()).hexdigest()


async def _bump(redis: Redis, key: str, ttl: int) -> int:
    count = await redis.incr(key)
    if count == 1:
        await redis.expire(key, ttl)
    return count


@dataclass(frozen=True)
class IssueResult:
    code: str | None
    refused_reason: str | None = None


async def issue_code(redis: Redis, tenant_id: str, call_id: str, phone_number: str) -> IssueResult:
    """Create a fresh code (replacing any outstanding one) unless a limit is
    hit. The caller sends it. Limits are counted on issue, so a failed SMS
    send still costs one -- otherwise a broken provider could be retried
    without bound."""
    if not is_verifiable_number(phone_number):
        return IssueResult(None, "no_caller_number")
    if await _bump(redis, _call_sends_key(tenant_id, call_id), VERIFIED_TTL_SECONDS) > MAX_SENDS_PER_CALL:
        return IssueResult(None, "too_many_requests")
    if await _bump(redis, _number_sends_key(tenant_id, phone_number), NUMBER_WINDOW_SECONDS) > MAX_SENDS_PER_NUMBER_PER_HOUR:
        return IssueResult(None, "too_many_requests")

    code = f"{secrets.randbelow(1_000_000):06d}"
    salt = secrets.token_hex(16)
    key = _code_key(tenant_id, call_id)
    async with redis.pipeline(transaction=True) as pipe:
        pipe.delete(key)
        pipe.hset(key, mapping={"phone": phone_number, "salt": salt, "hash": _hash(salt, code), "attempts": 0})
        pipe.expire(key, CODE_TTL_SECONDS)
        await pipe.execute()
    return IssueResult(code)


@dataclass(frozen=True)
class CheckResult:
    verified: bool
    reason: str | None = None
    attempts_remaining: int | None = None


async def check_code(redis: Redis, tenant_id: str, call_id: str, phone_number: str | None, code: str) -> CheckResult:
    key = _code_key(tenant_id, call_id)
    stored = await redis.hgetall(key)
    if not stored or stored.get("phone") != phone_number:
        return CheckResult(False, "expired_or_not_sent")

    attempts = await redis.hincrby(key, "attempts", 1)
    if attempts > MAX_ATTEMPTS_PER_CODE:
        await redis.delete(key)
        return CheckResult(False, "too_many_attempts", 0)

    if not hmac.compare_digest(stored["hash"], _hash(stored["salt"], code)):
        remaining = MAX_ATTEMPTS_PER_CODE - attempts
        if remaining <= 0:
            await redis.delete(key)
            return CheckResult(False, "too_many_attempts", 0)
        return CheckResult(False, "incorrect", remaining)

    async with redis.pipeline(transaction=True) as pipe:
        pipe.delete(key)  # single use
        pipe.set(_verified_key(tenant_id, call_id), phone_number, ex=VERIFIED_TTL_SECONDS)
        await pipe.execute()
    return CheckResult(True)


async def is_caller_verified(redis: Redis, tenant_id: str, call_id: str | None, phone_number: str | None) -> bool:
    if not call_id or not is_verifiable_number(phone_number):
        return False
    return await redis.get(_verified_key(tenant_id, call_id)) == phone_number


def verification_required(action_flag: str) -> dict:
    """What cancel/reschedule return instead of acting. Deliberately says
    nothing about whether this number has any appointment at all -- that
    existence is itself account information."""
    return {
        action_flag: False,
        "verification_required": True,
        "next_step": (
            "Before changing or discussing an existing booking, verify the caller: tell them you'll "
            "text a 6-digit code to the number they're calling from, call send_verification_code, "
            "ask them to read it back, then call confirm_verification_code. If they can't receive "
            "texts on this number, offer to transfer them to a person."
        ),
    }
