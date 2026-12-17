"""
Wires the orchestrator to the Tool Router (../tool-router/): builds Gemini
FunctionDeclarations from its /tools/schema endpoint (single source of
truth -- the Pydantic models in tool-router already define the schema,
this doesn't hand-duplicate them), and executes calls against /tools/call.
"""

from __future__ import annotations

import asyncio
import datetime
import os

import httpx
from google.genai import types

from call_token import HEADER_NAME as CALL_TOKEN_HEADER
from call_token import load_private_key, mint_call_token

# PV-INFRA-02: Cloud Run IAM invoker check. When TOOL_ROUTER_ID_TOKEN_AUDIENCE
# is set (Terraform sets it to the Tool Router URL together with
# tool_router_require_iam_invoker=true), every request also carries a Google
# ID token for the worker's service account. It goes in
# X-Serverless-Authorization because Authorization already carries
# INTERNAL_SERVICE_TOKEN; Cloud Run checks and strips that header.
SERVERLESS_AUTH_HEADER = "X-Serverless-Authorization"
_ID_TOKEN_REFRESH_MARGIN = datetime.timedelta(minutes=5)


class GoogleIdTokenProvider:
    """Fetches and caches a Google-signed ID token from the environment
    (metadata server on GCE/Cloud Run), via google-auth -- not hand-rolled.
    Fails closed: an error fetching the token raises, so the tool call fails
    loudly rather than going out without it."""

    def __init__(self, audience: str, *, credentials_factory=None):
        if not audience:
            raise ValueError("audience is required")
        self._audience = audience
        self._factory = credentials_factory
        self._credentials = None
        self._lock = asyncio.Lock()

    def _refresh_sync(self) -> None:
        import google.auth.transport.requests
        import google.oauth2.id_token

        request = google.auth.transport.requests.Request()
        if self._credentials is None:
            factory = self._factory or google.oauth2.id_token.fetch_id_token_credentials
            self._credentials = factory(self._audience, request=request)
        self._credentials.refresh(request)

    def _fresh(self) -> bool:
        creds = self._credentials
        if creds is None or not getattr(creds, "token", None):
            return False
        expiry = getattr(creds, "expiry", None)
        if expiry is None:
            return False
        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        if expiry.tzinfo is not None:
            expiry = expiry.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return expiry - now > _ID_TOKEN_REFRESH_MARGIN

    async def token(self) -> str:
        async with self._lock:
            if not self._fresh():
                await asyncio.to_thread(self._refresh_sync)
            return self._credentials.token


class ToolRouterClient:
    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        *,
        tenant_id: str,
        call_id: str,
        internal_token: str | None = None,
        call_token_private_key: str | None = None,
        id_token_provider: GoogleIdTokenProvider | None = None,
    ):
        # PV-AUTH-04: no "default" tenant any more -- a client that doesn't
        # know whose call it is must not be able to make tool calls at all.
        if not tenant_id:
            raise ValueError("tenant_id is required")
        self._tenant_id = tenant_id
        self._call_id = call_id
        # Loaded lazily on first tool call, so fetching the schema at call
        # setup doesn't need it -- but a missing key then fails that first
        # call loudly (CallTokenConfigError) rather than sending anything
        # unsigned.
        self._call_token_private_key_raw = call_token_private_key
        self._call_token_private_key = None
        # Defaults from the environment so every existing call site (main.py,
        # test harnesses, latency_benchmark.py, ...) picks this up correctly
        # just from having the right .env loaded, with no code changes.
        # None here (unset) means every request gets a 401 from tool-router's
        # own auth.require_internal_token -- a loud, immediate failure, not
        # a silent bypass, which is the right fail-closed behavior for a
        # missing credential.
        token = internal_token if internal_token is not None else os.environ.get("INTERNAL_SERVICE_TOKEN")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._client = httpx.AsyncClient(base_url=base_url, timeout=10.0, headers=headers)
        if id_token_provider is None:
            audience = os.environ.get("TOOL_ROUTER_ID_TOKEN_AUDIENCE")
            id_token_provider = GoogleIdTokenProvider(audience) if audience else None
        self._id_token_provider = id_token_provider

    async def _iam_headers(self) -> dict:
        if self._id_token_provider is None:
            return {}
        return {SERVERLESS_AUTH_HEADER: f"Bearer {await self._id_token_provider.token()}"}

    async def fetch_gemini_tools(self) -> list[types.Tool]:
        resp = await self._client.get("/tools/schema", headers=await self._iam_headers())
        resp.raise_for_status()
        schemas = resp.json()

        declarations = [
            types.FunctionDeclaration(name=name, parameters_json_schema=schema)
            for name, schema in schemas.items()
        ]
        return [types.Tool(function_declarations=declarations)]

    async def call_tool(
        self, name: str, args: dict, caller_phone_number: str | None = None, lead_id: int | None = None
    ) -> dict:
        """`caller_phone_number`/`lead_id` are call-scoped context, not
        something Gemini supplies -- like `tenant_id`, they're bound at the
        orchestrator layer (see orchestrator.py's _handle_tool_call).

        PV-AUTH-04: they travel only inside a freshly minted, signed call
        token, never in the request body, so the Tool Router can't be told
        a different tenant or caller by anything that reaches the body."""
        if self._call_token_private_key is None:
            self._call_token_private_key = load_private_key(self._call_token_private_key_raw)
        token = mint_call_token(
            self._call_token_private_key,
            tenant_id=self._tenant_id,
            call_id=self._call_id,
            caller_phone_number=caller_phone_number,
            lead_id=lead_id,
        )
        resp = await self._client.post(
            "/tools/call",
            json={"name": name, "args": args},
            headers={CALL_TOKEN_HEADER: token, **(await self._iam_headers())},
        )
        resp.raise_for_status()
        return resp.json()["result"]

    async def aclose(self) -> None:
        await self._client.aclose()
