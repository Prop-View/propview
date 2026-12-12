"""
PV-AUTH-04, orchestrator side: ToolRouterClient signs a per-call context
token and never puts tenant/caller/lead in the request body.

The round-trip test loads the Tool Router's *real* verifier from
../tool-router/call_token.py, so a drift between the two services' claim
names, issuer, audience or algorithm fails here, not in production.
"""

import base64
import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from call_token import CallTokenConfigError, mint_call_token  # noqa: E402
from tool_client import ToolRouterClient  # noqa: E402

_ROUTER_CALL_TOKEN = Path(__file__).resolve().parents[2] / "tool-router" / "call_token.py"


def _router_verifier():
    spec = importlib.util.spec_from_file_location("tool_router_call_token", _ROUTER_CALL_TOKEN)
    module = importlib.util.module_from_spec(spec)
    # @dataclass resolves its module via sys.modules, so register first.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _keypair():
    key = Ed25519PrivateKey.generate()
    private_b64 = base64.b64encode(
        key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    ).decode()
    public_b64 = base64.b64encode(
        key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    ).decode()
    return key, private_b64, public_b64


def test_minted_token_verifies_with_the_tool_routers_own_verifier(monkeypatch):
    key, _, public_b64 = _keypair()
    monkeypatch.setenv("CALL_TOKEN_PUBLIC_KEY", public_b64)
    token = mint_call_token(key, tenant_id="acme", call_id="room-1", caller_phone_number="+15125550123", lead_id=7)

    context = _router_verifier().verify_call_token(token)

    assert context.tenant_id == "acme"
    assert context.call_id == "room-1"
    assert context.caller_phone_number == "+15125550123"
    assert context.lead_id == 7


def test_mint_refuses_empty_tenant():
    key, _, _ = _keypair()
    with pytest.raises(ValueError):
        mint_call_token(key, tenant_id="", call_id="r", caller_phone_number=None, lead_id=None)


def test_client_requires_tenant():
    with pytest.raises(ValueError):
        ToolRouterClient(tenant_id="", call_id="r")


async def test_client_sends_context_only_in_signed_header(monkeypatch):
    key, private_b64, public_b64 = _keypair()
    monkeypatch.setenv("CALL_TOKEN_PUBLIC_KEY", public_b64)
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        seen["token"] = request.headers.get("X-Propview-Call-Token")
        seen["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"name": "search_properties", "result": {"ok": True}})

    client = ToolRouterClient(
        tenant_id="acme", call_id="room-9", internal_token="svc-token", call_token_private_key=private_b64
    )
    client._client = httpx.AsyncClient(
        base_url="http://tool-router", transport=httpx.MockTransport(handler),
        headers={"Authorization": "Bearer svc-token"},
    )

    result = await client.call_tool("search_properties", {"city": "Austin"}, caller_phone_number="+15125550123", lead_id=3)

    assert result == {"ok": True}
    assert seen["body"] == {"name": "search_properties", "args": {"city": "Austin"}}
    assert seen["auth"] == "Bearer svc-token"
    context = _router_verifier().verify_call_token(seen["token"])
    assert (context.tenant_id, context.call_id, context.caller_phone_number, context.lead_id) == (
        "acme", "room-9", "+15125550123", 3,
    )
    await client.aclose()


async def test_missing_private_key_fails_closed_before_sending(monkeypatch):
    monkeypatch.delenv("CALL_TOKEN_PRIVATE_KEY", raising=False)
    sent = []
    client = ToolRouterClient(tenant_id="acme", call_id="room-1")
    client._client = httpx.AsyncClient(
        base_url="http://tool-router", transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200)),
    )
    with pytest.raises(CallTokenConfigError):
        await client.call_tool("search_properties", {})
    assert sent == []  # nothing unsigned ever left the process
    await client.aclose()


async def test_malformed_private_key_fails_closed():
    client = ToolRouterClient(tenant_id="acme", call_id="room-1", call_token_private_key="not base64!")
    with pytest.raises(CallTokenConfigError):
        await client.call_tool("search_properties", {})
    await client.aclose()
