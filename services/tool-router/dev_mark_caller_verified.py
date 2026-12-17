"""Dev-only: mark one call's caller as step-up verified, so cancel/reschedule
can be exercised on a test call without a real SMS round trip.

Why this exists
---------------
PV-CALLER-01 gates cancel_appointment/reschedule_appointment behind a 6-digit
code texted to the number the call claims to come from (caller ID is
spoofable; neither voice nor caller ID is authentication). That is the right
control, and it has no bypass in the product -- `verification_required()` is
unconditional.

But it makes those two tools untestable on the browser path, for two
independent reasons:
  1. a browser participant has no `sip.phoneNumber`, so the orchestrator
     falls back to `unknown-<room>`, which `is_verifiable_number()` rejects
     outright -- there is no number to text; and
  2. nothing can receive the SMS anyway.

This script writes the *same* Redis key the real `confirm_verification_code`
path writes on success, with the same TTL. It changes no product code and
weakens no control: the key lives inside Redis, which is not reachable from
outside the deployment, and production never runs this.

Usage
-----
    # 1. mint a browser token that carries a real E.164 number, so the
    #    orchestrator records a verifiable caller instead of unknown-<room>:
    lk token create --room calendar-test-002 --identity tester --join \
        --attribute sip.phoneNumber=+15125551234 --open meet --valid-for 1h

    # 2. mark that call verified (call_id IS the LiveKit room name):
    cd services/tool-router
    python dev_mark_caller_verified.py --call-id calendar-test-002 \
        --phone-number +15125551234

Both values must match what the orchestrator signs into the call token, or
`is_caller_verified()` compares against a different key and still says no.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from redis.asyncio import Redis

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tools._caller_verification import (  # noqa: E402
    VERIFIED_TTL_SECONDS,
    _verified_key,
    is_verifiable_number,
)


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--call-id", required=True, help="LiveKit room name -- what the orchestrator signs as call_id")
    parser.add_argument("--phone-number", required=True, help="E.164, must match the caller number on the call")
    parser.add_argument("--tenant-id", default=os.environ.get("TENANT_ID", "default"))
    parser.add_argument("--redis-url", default=os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
    parser.add_argument("--clear", action="store_true", help="remove the marker instead of setting it")
    args = parser.parse_args()

    if os.environ.get("ENVIRONMENT", "").strip().lower() == "production":
        print("Refusing to run with ENVIRONMENT=production -- this is a dev-only helper.", file=sys.stderr)
        return 2

    # The product applies this same check before consulting the key at all,
    # so a non-E.164 number here would write a marker that can never match.
    if not is_verifiable_number(args.phone_number):
        print(
            f"{args.phone_number!r} is not a verifiable E.164 number. A browser participant without a\n"
            f"`sip.phoneNumber` attribute is recorded as 'unknown-<room>' and can never be verified --\n"
            f"mint the token with --attribute sip.phoneNumber=+1... first (see this file's docstring).",
            file=sys.stderr,
        )
        return 2

    redis = Redis.from_url(args.redis_url, decode_responses=True)
    key = _verified_key(args.tenant_id, args.call_id)
    try:
        if args.clear:
            await redis.delete(key)
            print(f"cleared {key}")
        else:
            await redis.set(key, args.phone_number, ex=VERIFIED_TTL_SECONDS)
            print(f"set {key} = {args.phone_number} (ttl {VERIFIED_TTL_SECONDS}s)")
    finally:
        await redis.aclose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
