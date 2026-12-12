"""
PV-AUTH-04 (docs/security/02-control-matrix.csv): mints the per-call context
token the Tool Router requires (see ../tool-router/call_token.py, which
verifies it and explains the design).

The orchestrator is the only holder of CALL_TOKEN_PRIVATE_KEY. Every tool
request gets a fresh 60-second token binding the tenant, the call (LiveKit
room name), the caller's number and the lead row this call has created, so
the Tool Router never has to trust those values from a request body.
"""

from __future__ import annotations

import base64
import binascii
import os
import time

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ISSUER = "propview-orchestrator"
AUDIENCE = "propview-tool-router"
ALGORITHM = "EdDSA"
HEADER_NAME = "X-Propview-Call-Token"
TOKEN_LIFETIME_SECONDS = 60


class CallTokenConfigError(RuntimeError):
    """CALL_TOKEN_PRIVATE_KEY is missing or malformed."""


def load_private_key(raw: str | None = None) -> Ed25519PrivateKey:
    raw = raw if raw is not None else os.environ.get("CALL_TOKEN_PRIVATE_KEY")
    if not raw:
        raise CallTokenConfigError("CALL_TOKEN_PRIVATE_KEY is not configured")
    try:
        return Ed25519PrivateKey.from_private_bytes(base64.b64decode(raw, validate=True))
    except (binascii.Error, ValueError) as exc:
        raise CallTokenConfigError("CALL_TOKEN_PRIVATE_KEY is not a valid base64 Ed25519 private key") from exc


def mint_call_token(
    private_key: Ed25519PrivateKey,
    *,
    tenant_id: str,
    call_id: str,
    caller_phone_number: str | None,
    lead_id: int | None,
    now: float | None = None,
) -> str:
    if not tenant_id:
        raise ValueError("tenant_id is required to mint a call token")
    issued_at = int(now if now is not None else time.time())
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": call_id,
        "iat": issued_at,
        "exp": issued_at + TOKEN_LIFETIME_SECONDS,
        "tenant_id": tenant_id,
        "caller_phone_number": caller_phone_number,
        "lead_id": lead_id,
    }
    return jwt.encode(claims, private_key, algorithm=ALGORITHM)
