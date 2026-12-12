"""Google Calendar OAuth connect flow with one-time, tenant-bound state.

PV-AUTH-05 (2026-12-11):
* PKCE (RFC 7636, S256) on every flow: a fresh 86-char code_verifier per
  connect, stored only encrypted (tenant_settings.
  google_oauth_code_verifier_encrypted) and sent at token exchange, so an
  intercepted authorization code is useless without it. Google supports
  PKCE for web-server clients alongside the client secret.
* Browser binding (opt-in, GOOGLE_OAUTH_BROWSER_BINDING=true): connect also
  sets an HttpOnly, SameSite=Lax cookie scoped to the callback path whose
  hash is stored with the state; the callback then refuses a state that
  arrives without that cookie (login-CSRF / state-replay from another
  browser). Off by default because the dashboard calls /connect with
  fetch() and must send it with credentials: 'include' for the cookie to be
  stored -- enable after that dashboard change.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Cookie, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, RedirectResponse

from account_auth import hash_token
from audit import write_audit
from auth import AuthPrincipal, require_owner
from crypto import decrypt, encrypt
from db import tenant_connection
from rate_limit import rate_limited, request_rate_limited

router = APIRouter()
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
_GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
# Two scopes, space-separated, because the two halves of the booking flow
# need different authority and calendar.events alone silently covers only
# one of them: it authorizes events().insert (book_event) but NOT
# freebusy().query (find_open_slots), which Google's reference lists as
# accepting calendar.readonly, calendar, or calendar.events.freebusy only.
# With events-only, connecting succeeds and every availability check then
# 403s with "insufficient authentication scopes" -- a failure that reads
# like a broken credential rather than a missing scope.
# calendar.events.freebusy is the narrowest addition that works; granting
# calendar or calendar.readonly would also hand us read access to the
# agent's event *contents*, which this product has no reason to see.
# NOTE: changing this does not upgrade already-issued tokens -- any tenant
# connected before this change must re-run the connect flow.
_CALENDAR_SCOPE = (
    "https://www.googleapis.com/auth/calendar.events"
    " https://www.googleapis.com/auth/calendar.events.freebusy"
)


@router.get(
    "/admin/tenants/{tenant_id}/calendar/google/status",
    dependencies=[Depends(require_owner), Depends(rate_limited(budget="calendar-oauth"))],
)
async def google_calendar_status(tenant_id: str):
    async with tenant_connection(tenant_id) as conn:
        row = await conn.fetchrow(
            "SELECT calendar_provider, encrypted_calendar_credentials IS NOT NULL AS connected FROM tenant_settings WHERE tenant_id = $1",
            tenant_id,
        )
    return {
        "provider": row["calendar_provider"] if row else None,
        "connected": bool(row and row["connected"]),
    }


def _oauth_config() -> tuple[str, str, str]:
    client_id = os.environ.get("GOOGLE_OAUTH_CLIENT_ID")
    client_secret = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET")
    redirect_uri = os.environ.get("GOOGLE_OAUTH_REDIRECT_URI")
    if not client_id or not client_secret or not redirect_uri:
        raise HTTPException(status_code=503, detail="Google Calendar OAuth is not configured")
    return client_id, client_secret, redirect_uri


def _state_secret() -> bytes:
    secret = os.environ.get("GOOGLE_OAUTH_STATE_SECRET")
    if not secret:
        raise HTTPException(status_code=503, detail="Google OAuth state signing is not configured")
    return secret.encode("utf-8")


def _make_state(tenant_id: str, expires_at: int) -> str:
    payload = f"{tenant_id}.{expires_at}.{hashlib.sha256(os.urandom(32)).hexdigest()}"
    signature = hmac.new(_state_secret(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def _read_state(state: str) -> tuple[str, int]:
    try:
        tenant_id, expiry, nonce, signature = state.split(".", maxsplit=3)
        expires_at = int(expiry)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid OAuth state") from exc
    payload = f"{tenant_id}.{expiry}.{nonce}"
    expected = hmac.new(_state_secret(), payload.encode(), hashlib.sha256).hexdigest()
    if (
        not _SLUG_RE.fullmatch(tenant_id)
        or expires_at < int(time.time())
        or not hmac.compare_digest(signature, expected)
    ):
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")
    return tenant_id, expires_at


BINDING_COOKIE = "pv_gcal_oauth_bind"
CALLBACK_PATH = "/auth/calendar/google/callback"


def _browser_binding_enabled() -> bool:
    return os.environ.get("GOOGLE_OAUTH_BROWSER_BINDING", "false").strip().lower() in {"1", "true", "yes"}


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


@router.get(
    "/admin/tenants/{tenant_id}/calendar/google/connect",
    dependencies=[Depends(require_owner), Depends(rate_limited(budget="calendar-oauth"))],
)
async def start_google_calendar_connect(
    tenant_id: str,
    principal: AuthPrincipal = Depends(require_owner),
):
    client_id, _, redirect_uri = _oauth_config()
    expires_at = int(time.time()) + 600
    state = _make_state(tenant_id, expires_at)
    code_verifier = secrets.token_urlsafe(64)
    binding_nonce = secrets.token_urlsafe(32) if _browser_binding_enabled() else None
    async with tenant_connection(tenant_id) as conn:
        await conn.execute(
            """
            INSERT INTO tenant_settings
                (tenant_id, google_oauth_state_hash, google_oauth_state_expires_at,
                 google_oauth_code_verifier_encrypted, google_oauth_binding_hash, updated_at)
            VALUES ($1, $2, to_timestamp($3), $4, $5, now())
            ON CONFLICT (tenant_id) DO UPDATE SET
                google_oauth_state_hash = EXCLUDED.google_oauth_state_hash,
                google_oauth_state_expires_at = EXCLUDED.google_oauth_state_expires_at,
                google_oauth_code_verifier_encrypted = EXCLUDED.google_oauth_code_verifier_encrypted,
                google_oauth_binding_hash = EXCLUDED.google_oauth_binding_hash,
                updated_at = now()
            """,
            tenant_id,
            hash_token(state),
            expires_at,
            encrypt(code_verifier),
            hash_token(binding_nonce) if binding_nonce else None,
        )
        await write_audit(
            conn, tenant_id, "calendar.oauth_started", principal.user_id,
            "tenant_settings", tenant_id,
        )

    authorization_url = _GOOGLE_AUTH_ENDPOINT + "?" + urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": _CALENDAR_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
            "code_challenge": pkce_challenge(code_verifier),
            "code_challenge_method": "S256",
        }
    )
    response = JSONResponse({"authorization_url": authorization_url})
    if binding_nonce:
        response.set_cookie(
            BINDING_COOKIE, binding_nonce, max_age=600, path=CALLBACK_PATH,
            httponly=True, secure=True, samesite="lax",
        )
    return response


@router.get(
    "/auth/calendar/google/callback",
    dependencies=[Depends(request_rate_limited(budget="calendar-oauth-callback"))],
)
async def google_calendar_callback(
    state: str = Query(min_length=30, max_length=512),
    code: str | None = Query(default=None, max_length=4096),
    error: str | None = Query(default=None, max_length=256),
    binding_cookie: str | None = Cookie(default=None, alias=BINDING_COOKIE, max_length=128),
):
    tenant_id, expires_at = _read_state(state)
    if error:
        raise HTTPException(status_code=400, detail="Google Calendar authorization was not completed")
    if not code:
        raise HTTPException(status_code=400, detail="Google did not return an authorization code")

    async with tenant_connection(tenant_id) as conn:
        consumed = await conn.fetchrow(
            """
            UPDATE tenant_settings
            SET google_oauth_state_hash = NULL,
                google_oauth_state_expires_at = NULL,
                google_oauth_code_verifier_encrypted = NULL,
                google_oauth_binding_hash = NULL,
                updated_at = now()
            WHERE tenant_id = $1 AND google_oauth_state_hash = $2
              AND google_oauth_state_expires_at > now()
              AND google_oauth_state_expires_at <= to_timestamp($3)
              AND (google_oauth_binding_hash IS NULL OR google_oauth_binding_hash = $4)
            -- The sub-select reads the pre-UPDATE snapshot, so it returns the
            -- verifier this statement is clearing (single use).
            RETURNING tenant_id, (SELECT s.google_oauth_code_verifier_encrypted FROM tenant_settings AS s
                       WHERE s.tenant_id = tenant_settings.tenant_id) AS verifier
            """,
            tenant_id,
            hash_token(state),
            expires_at,
            hash_token(binding_cookie) if binding_cookie else "",
        )
    if consumed is None:
        raise HTTPException(status_code=400, detail="OAuth state was already used, expired, or started in another browser")
    code_verifier = decrypt(consumed["verifier"]) if consumed["verifier"] else None

    client_id, client_secret, redirect_uri = _oauth_config()
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            response = await client.post(
                _GOOGLE_TOKEN_ENDPOINT,
                data={
                    "code": code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                    **({"code_verifier": code_verifier} if code_verifier else {}),
                },
                headers={"Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=502, detail="Google OAuth token exchange timed out") from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail="Google OAuth token exchange failed") from exc
    if response.is_error:
        raise HTTPException(status_code=502, detail="Google rejected the OAuth token exchange")
    try:
        credentials = response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Google returned an invalid token response") from exc
    if not isinstance(credentials, dict) or not credentials.get("refresh_token"):
        raise HTTPException(
            status_code=400,
            detail="Google did not return a refresh token; reconnect and grant offline access",
        )

    # Google's token response carries access_token/refresh_token/scope/
    # expires_in but NOT client_id/client_secret -- those are this app's
    # own credentials, so Google has no reason to echo them back. The
    # consumer needs all three: google.oauth2.credentials.Credentials
    # cannot refresh an access token from a refresh_token alone (see
    # scheduling/calendar_client.py, whose docstring documents the stored
    # blob as {refresh_token, client_id, client_secret}). Storing only
    # Google's raw response left every OAuth-connected tenant raising
    # KeyError: 'client_id' on the first real calendar call, while the
    # manual PUT /calendar-credentials path -- where a human pastes a
    # blob already containing all three -- worked fine. Merged here so the
    # stored credential is self-contained and both paths agree.
    credentials = {**credentials, "client_id": client_id, "client_secret": client_secret}
    encrypted_credentials = encrypt(json.dumps(credentials))
    async with tenant_connection(tenant_id) as conn:
        await conn.execute(
            """
            INSERT INTO tenant_settings
                (tenant_id, calendar_provider, encrypted_calendar_credentials, updated_at)
            VALUES ($1, 'google_calendar', $2, now())
            ON CONFLICT (tenant_id) DO UPDATE SET
                calendar_provider = EXCLUDED.calendar_provider,
                encrypted_calendar_credentials = EXCLUDED.encrypted_calendar_credentials,
                updated_at = now()
            """,
            tenant_id,
            encrypted_credentials,
        )
        await write_audit(
            conn, tenant_id, "calendar.oauth_connected", None,
            "tenant_settings", tenant_id, {"provider": "google_calendar"},
        )

    dashboard = os.environ.get("DASHBOARD_BASE_URL", "http://localhost:5173").rstrip("/")
    return RedirectResponse(f"{dashboard}/settings?calendar=connected", status_code=303)
