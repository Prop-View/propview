"""PV-INFRA-02 (2026-12-11): the orchestrator sends a Google ID token in
X-Serverless-Authorization when TOOL_ROUTER_ID_TOKEN_AUDIENCE is set, so the
Tool Router's Cloud Run invoker can be the worker service account only
(infra/gcp: tool_router_require_iam_invoker=true).

The google-auth credentials object is replaced at its factory boundary (no
GCP metadata server exists here); the HTTP exchange uses httpx's
MockTransport so the exact outgoing headers are asserted.

Run: python -m pytest tests/test_tool_client_iam.py -v
"""

import datetime
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tool_client  # noqa: E402
from tool_client import SERVERLESS_AUTH_HEADER, GoogleIdTokenProvider, ToolRouterClient  # noqa: E402


class FakeIdCreds:
    def __init__(self, lifetime_minutes: int = 60):
        self.token = None
        self.expiry = None
        self.refreshes = 0
        self._lifetime = lifetime_minutes

    def refresh(self, request):
        self.refreshes += 1
        self.token = f"id-token-{self.refreshes}"
        self.expiry = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(
            minutes=self._lifetime
        )


def _provider(creds: FakeIdCreds, seen_audiences: list) -> GoogleIdTokenProvider:
    def factory(audience, request=None):
        seen_audiences.append(audience)
        return creds

    return GoogleIdTokenProvider("https://tool-router.example.run.app", credentials_factory=factory)


def _client(provider, captured: list) -> ToolRouterClient:
    client = ToolRouterClient(
        "http://tool-router.test",
        tenant_id="iam-tenant",
        call_id="iam-call",
        internal_token="internal",
        id_token_provider=provider,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.path == "/tools/schema":
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"result": {"ok": True}})

    client._client = httpx.AsyncClient(
        base_url="http://tool-router.test",
        transport=httpx.MockTransport(handler),
        headers={"Authorization": "Bearer internal"},
    )
    return client


@pytest.fixture
def signing_key(monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, NoEncryption
    import base64

    raw = Ed25519PrivateKey.generate().private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    monkeypatch.setenv("CALL_TOKEN_PRIVATE_KEY", base64.b64encode(raw).decode())


@pytest.mark.asyncio
async def test_id_token_sent_on_schema_and_tool_calls_alongside_internal_token(signing_key):
    creds, audiences, captured = FakeIdCreds(), [], []
    client = _client(_provider(creds, audiences), captured)
    await client.fetch_gemini_tools()
    await client.call_tool("search_properties", {})
    await client.aclose()

    assert audiences == ["https://tool-router.example.run.app"]
    for request in captured:
        assert request.headers[SERVERLESS_AUTH_HEADER] == "Bearer id-token-1"
        assert request.headers["Authorization"] == "Bearer internal"  # layers stay separate


@pytest.mark.asyncio
async def test_token_cached_until_near_expiry():
    creds = FakeIdCreds(lifetime_minutes=60)
    provider = _provider(creds, [])
    assert await provider.token() == "id-token-1"
    assert await provider.token() == "id-token-1"
    assert creds.refreshes == 1

    creds.expiry = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(minutes=2)
    assert await provider.token() == "id-token-2"  # inside the 5-minute margin -> refreshed


@pytest.mark.asyncio
async def test_fetch_failure_fails_closed(signing_key):
    def broken_factory(audience, request=None):
        raise RuntimeError("no metadata server")

    provider = GoogleIdTokenProvider("https://tool-router.example.run.app", credentials_factory=broken_factory)
    captured = []
    client = _client(provider, captured)
    with pytest.raises(RuntimeError):
        await client.call_tool("search_properties", {})
    await client.aclose()
    assert captured == []  # nothing went out without the token


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("TOOL_ROUTER_ID_TOKEN_AUDIENCE", raising=False)
    client = ToolRouterClient("http://x", tenant_id="t", call_id="c", internal_token="i")
    assert client._id_token_provider is None


def test_env_enables_provider(monkeypatch):
    monkeypatch.setenv("TOOL_ROUTER_ID_TOKEN_AUDIENCE", "https://tool-router.example.run.app")
    client = ToolRouterClient("http://x", tenant_id="t", call_id="c", internal_token="i")
    assert isinstance(client._id_token_provider, tool_client.GoogleIdTokenProvider)
