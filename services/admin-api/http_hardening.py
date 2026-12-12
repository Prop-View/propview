"""PV-APPSEC-01 / PV-APPSEC-02 (2026-12-11): response security headers,
a global request-body size limit, and validation errors that never echo
the submitted values.

Pure ASGI middleware (not BaseHTTPMiddleware) so streaming responses such
as the privacy export are passed through untouched.
"""

from __future__ import annotations

import os

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

DEFAULT_MAX_BODY_BYTES = int(os.environ.get("MAX_REQUEST_BODY_BYTES", str(1024 * 1024)))
# Route-specific ceilings: slightly above each handler's own file cap so the
# handler's precise 413 message still wins for an oversized file.
UPLOAD_BODY_LIMITS: tuple[tuple[str, int], ...] = (
    ("/knowledge-base/documents", 11 * 1024 * 1024),
    ("/listings/upload-csv", 6 * 1024 * 1024),
    ("/listings", 5 * 1024 * 1024),
)
API_CSP = "default-src 'none'; frame-ancestors 'none'"
# FastAPI's interactive docs load scripts/styles from a CDN; they get the
# other headers but not the API CSP. Disable docs in production instead.
_DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


def body_limit_for(path: str) -> int:
    for suffix, limit in UPLOAD_BODY_LIMITS:
        if path.endswith(suffix):
            return limit
    return DEFAULT_MAX_BODY_BYTES


def _hsts_enabled() -> bool:
    return os.environ.get("HSTS_ENABLED", "false").strip().lower() in {"1", "true", "yes"}


class SecurityHeadersMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}

                def add(name: str, value: str) -> None:
                    if name.encode() not in present:
                        headers.append((name.encode(), value.encode()))

                add("x-content-type-options", "nosniff")
                add("referrer-policy", "no-referrer")
                add("x-frame-options", "DENY")
                add("cross-origin-resource-policy", "same-site")
                add("cache-control", "no-store")
                if not path.startswith(_DOCS_PATHS):
                    add("content-security-policy", API_CSP)
                if _hsts_enabled():
                    add("strict-transport-security", "max-age=31536000; includeSubDomains")
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)


class BodySizeLimitMiddleware:
    """Rejects bodies over the route's limit with 413, by Content-Length
    up front and by counting streamed chunks for chunked uploads."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = body_limit_for(scope.get("path", ""))
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = None
                if declared is None or declared > limit:
                    return await _too_large(send, limit)
        received = 0
        response_started = False
        rejected = False

        async def limited_receive():
            # Raising here would be swallowed by FastAPI's body parser and
            # turned into a 400, so answer 413 ourselves and report a client
            # disconnect to the app; anything it sends afterwards is dropped.
            nonlocal received, rejected
            if rejected:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    rejected = True
                    if not response_started:
                        await _too_large(send, limit)
                    return {"type": "http.disconnect"}
            return message

        async def tracking_send(message):
            nonlocal response_started
            if rejected:
                return
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        await self.app(scope, limited_receive, tracking_send)


async def _too_large(send, limit: int) -> None:
    response = JSONResponse(
        status_code=413, content={"detail": f"Request body exceeds the {limit} byte limit"}
    )
    await send({"type": "http.response.start", "status": 413, "headers": response.raw_headers})
    await send({"type": "http.response.body", "body": response.body})


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI's default 422 body includes each offending `input` value
    (and pydantic `ctx`), so passwords, phone numbers or injection payloads
    are reflected back and land in any client/proxy log. Keep only where
    and what kind of error."""
    errors = [
        {"type": error.get("type"), "loc": list(error.get("loc", ())), "msg": error.get("msg")}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


def scrub_validation_errors(errors: list[dict]) -> list[dict]:
    """Same scrubbing for handlers that validate rows themselves (CSV)."""
    return [{"type": e.get("type"), "loc": list(e.get("loc", ())), "msg": e.get("msg")} for e in errors]
