"""
PV-AUTH-04 (docs/security/02-control-matrix.csv): per-call context token.

Before this, /tools/call took `tenant_id`, `caller_phone_number` and
`lead_id` straight from the JSON body, behind one shared bearer token, with
`tenant_id` silently defaulting to "default" when omitted. Anyone holding
that one token -- or any bug that let model-influenced data reach those
fields -- could act as any tenant and any caller.

Now the orchestrator signs those four values into a short-lived Ed25519 JWT
(header `X-Propview-Call-Token`) and this service derives them *only* from
the verified token. This service holds the PUBLIC key alone, so leaking
this process's environment (or the shared INTERNAL_SERVICE_TOKEN, which is
still checked as a second layer) is not enough to mint a token for some
other tenant: that needs the orchestrator's private key.

Asymmetric rather than HMAC on purpose: with an HMAC key, every verifier
can also sign, which would make this no stronger than the shared token it
sits beside.

Fails closed: an unset public key is a 500, never an open door.
"""

from __future__ import annotations

import base64
import binascii
import os
from dataclasses import dataclass

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import Header, HTTPException

ISSUER = "propview-orchestrator"
AUDIENCE = "propview-tool-router"
ALGORITHM = "EdDSA"
HEADER_NAME = "X-Propview-Call-Token"
# Tokens are minted per request with a 60s lifetime; allow a little clock
# skew between the worker VM and Cloud Run, no more.
LEEWAY_SECONDS = 5
REQUIRED_CLAIMS = ["exp", "iat", "iss", "aud", "sub", "tenant_id"]


@dataclass(frozen=True)
class CallContext:
    tenant_id: str
    call_id: str
    caller_phone_number: str | None
    lead_id: int | None


def _load_public_key() -> Ed25519PublicKey:
    raw = os.environ.get("CALL_TOKEN_PUBLIC_KEY")
    if not raw:
        raise HTTPException(status_code=500, detail="CALL_TOKEN_PUBLIC_KEY is not configured")
    try:
        return Ed25519PublicKey.from_public_bytes(base64.b64decode(raw, validate=True))
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=500, detail="CALL_TOKEN_PUBLIC_KEY is not a valid Ed25519 public key") from exc


def verify_call_token(token: str) -> CallContext:
    key = _load_public_key()
    try:
        claims = jwt.decode(
            token,
            key,
            # Pinned: never let the token's own header choose the algorithm.
            algorithms=[ALGORITHM],
            audience=AUDIENCE,
            issuer=ISSUER,
            leeway=LEEWAY_SECONDS,
            options={"require": REQUIRED_CLAIMS},
        )
    except jwt.InvalidTokenError as exc:
        # Deliberately generic: which check failed is logged nowhere the
        # caller can see, and is not useful to a legitimate orchestrator.
        raise HTTPException(status_code=401, detail="Invalid call token") from exc

    tenant_id = claims["tenant_id"]
    caller = claims.get("caller_phone_number")
    lead_id = claims.get("lead_id")
    if not isinstance(tenant_id, str) or not tenant_id:
        raise HTTPException(status_code=401, detail="Invalid call token")
    if caller is not None and not isinstance(caller, str):
        raise HTTPException(status_code=401, detail="Invalid call token")
    if lead_id is not None and (not isinstance(lead_id, int) or isinstance(lead_id, bool)):
        raise HTTPException(status_code=401, detail="Invalid call token")
    return CallContext(tenant_id=tenant_id, call_id=claims["sub"], caller_phone_number=caller, lead_id=lead_id)


async def require_call_context(
    x_propview_call_token: str | None = Header(default=None, alias=HEADER_NAME),
) -> CallContext:
    if not x_propview_call_token:
        # Check configuration first so a misconfigured service reports 500
        # rather than blaming every caller with a 401.
        _load_public_key()
        raise HTTPException(status_code=401, detail="Missing call token")
    return verify_call_token(x_propview_call_token)
