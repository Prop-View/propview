"""Test-only signer for the PV-AUTH-04 call token (see ../call_token.py).

Generates a throwaway Ed25519 keypair per test session and installs its
public half as CALL_TOKEN_PUBLIC_KEY, so the Tool Router under test verifies
exactly what these tests sign. Overrides (not setdefault) any value a local
.env might carry: the tests must hold the matching private key.
"""

from __future__ import annotations

import base64
import os
import time
import uuid

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

PRIVATE_KEY = Ed25519PrivateKey.generate()
os.environ["CALL_TOKEN_PUBLIC_KEY"] = base64.b64encode(
    PRIVATE_KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
).decode()

HEADER = "X-Propview-Call-Token"


def mint(
    tenant_id: str,
    caller_phone_number: str | None = None,
    lead_id: int | None = None,
    call_id: str | None = None,
    *,
    key: Ed25519PrivateKey | None = None,
    issued_at: int | None = None,
    lifetime: int = 60,
    **claim_overrides,
) -> str:
    # PV-AI-05: per-call tool budgets are keyed by call_id, so a shared
    # default would make unrelated requests (and re-runs within the budget
    # TTL) eat each other's budget. Unspecified = a fresh call every time;
    # tests that model one call across requests pass call_id explicitly.
    if call_id is None:
        call_id = f"test-call-{uuid.uuid4().hex[:12]}"
    now = int(issued_at if issued_at is not None else time.time())
    claims = {
        "iss": "propview-orchestrator",
        "aud": "propview-tool-router",
        "sub": call_id,
        "iat": now,
        "exp": now + lifetime,
        "tenant_id": tenant_id,
        "caller_phone_number": caller_phone_number,
        "lead_id": lead_id,
    }
    claims.update(claim_overrides)
    return jwt.encode(claims, key or PRIVATE_KEY, algorithm="EdDSA")


def headers(
    tenant_id: str,
    caller_phone_number: str | None = None,
    lead_id: int | None = None,
    call_id: str | None = None,
) -> dict:
    return {HEADER: mint(tenant_id, caller_phone_number, lead_id, call_id)}
