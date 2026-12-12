"""
PV-AUTH-04: the Tool Router takes tenant / caller / lead only from a signed,
short-lived call token, never from the request body.

Positive and negative cases against the real app (real Postgres + Redis,
per this repo's testing convention -- see CLAUDE.md section 4).
"""

import os
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DATABASE_URL", "postgresql://propview_app:devpassword@localhost:5433/propview_dev")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379")
os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "test-internal-token")

import _call_token_helper as call_tokens  # noqa: E402  (installs CALL_TOKEN_PUBLIC_KEY)
import jwt  # noqa: E402
import pytest  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from main import app  # noqa: E402

TENANT = f"test-call-token-{uuid.uuid4().hex[:8]}"
BODY = {"name": "search_properties", "args": {"city": "Nowhere"}}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        c.headers["Authorization"] = f"Bearer {os.environ['INTERNAL_SERVICE_TOKEN']}"
        yield c


def post(client, token=None, body=BODY, **kwargs):
    headers = {call_tokens.HEADER: token} if token is not None else {}
    return client.post("/tools/call", json=body, headers=headers, **kwargs)


# --- positive -------------------------------------------------------------

def test_valid_token_is_accepted(client):
    resp = post(client, call_tokens.mint(TENANT))
    assert resp.status_code == 200, resp.text
    assert resp.json()["name"] == "search_properties"


def test_clock_skew_within_leeway_is_accepted(client):
    # iat a few seconds in the future (worker clock ahead of Cloud Run).
    resp = post(client, call_tokens.mint(TENANT, issued_at=int(time.time()) + 3))
    assert resp.status_code == 200, resp.text


# --- negative: the token itself --------------------------------------------

def test_missing_token_is_401(client):
    assert post(client).status_code == 401


def test_garbage_token_is_401(client):
    assert post(client, "not-a-jwt").status_code == 401


def test_token_signed_by_another_key_is_401(client):
    rogue = Ed25519PrivateKey.generate()
    assert post(client, call_tokens.mint(TENANT, key=rogue)).status_code == 401


def test_expired_token_is_401(client):
    old = int(time.time()) - 600
    assert post(client, call_tokens.mint(TENANT, issued_at=old)).status_code == 401


@pytest.mark.parametrize("claim,value", [("aud", "someone-else"), ("iss", "someone-else")])
def test_wrong_audience_or_issuer_is_401(client, claim, value):
    assert post(client, call_tokens.mint(TENANT, **{claim: value})).status_code == 401


def _resigned(**changes):
    """A correctly signed token whose claims were edited -- isolates the
    claim checks from the signature check."""
    claims = jwt.decode(call_tokens.mint(TENANT), options={"verify_signature": False})
    for name, value in changes.items():
        if value is _DELETE:
            del claims[name]
        else:
            claims[name] = value
    return jwt.encode(claims, call_tokens.PRIVATE_KEY, algorithm="EdDSA")


_DELETE = object()


def test_missing_tenant_claim_is_401(client):
    assert post(client, _resigned(tenant_id=_DELETE)).status_code == 401


@pytest.mark.parametrize("bad", ["", 123, None])
def test_empty_or_non_string_tenant_is_401(client, bad):
    assert post(client, _resigned(tenant_id=bad)).status_code == 401


def test_boolean_lead_id_is_401(client):
    assert post(client, call_tokens.mint(TENANT, lead_id=True)).status_code == 401


def test_unsigned_alg_none_token_is_401(client):
    claims = jwt.decode(call_tokens.mint(TENANT), options={"verify_signature": False})
    unsigned = jwt.encode(claims, key=None, algorithm="none")
    assert post(client, unsigned).status_code == 401


def test_hmac_alg_confusion_with_public_key_is_401(client):
    """Classic alg-confusion: sign HS256 using the (public) verification key
    as the HMAC secret. Must fail because algorithms are pinned to EdDSA."""
    claims = jwt.decode(call_tokens.mint(TENANT), options={"verify_signature": False})
    public_b64 = os.environ["CALL_TOKEN_PUBLIC_KEY"].encode()
    forged = jwt.encode(claims, public_b64 * 2, algorithm="HS256")
    assert post(client, forged).status_code == 401


# --- negative: the body can no longer carry context ------------------------

@pytest.mark.parametrize("field,value", [
    ("tenant_id", "some-other-tenant"),
    ("caller_phone_number", "+15125550111"),
    ("lead_id", 1),
])
def test_body_context_fields_are_rejected(client, field, value):
    """Old-style clients that still put context in the body fail loudly
    (422) instead of having it silently ignored -- or, worse, honoured."""
    resp = post(client, call_tokens.mint(TENANT), body={**BODY, field: value})
    assert resp.status_code == 422


def test_internal_service_token_is_still_required(client):
    """Defence in depth: a valid call token alone is not enough."""
    resp = client.post(
        "/tools/call",
        json=BODY,
        headers={call_tokens.HEADER: call_tokens.mint(TENANT), "Authorization": "Bearer wrong"},
    )
    assert resp.status_code == 401


def test_unconfigured_public_key_fails_closed(client, monkeypatch):
    monkeypatch.delenv("CALL_TOKEN_PUBLIC_KEY")
    assert post(client, call_tokens.mint(TENANT)).status_code == 500
    assert post(client).status_code == 500  # even with no token: config error, not 401


def test_malformed_public_key_fails_closed(client, monkeypatch):
    monkeypatch.setenv("CALL_TOKEN_PUBLIC_KEY", "not base64!")
    assert post(client, call_tokens.mint(TENANT)).status_code == 500
