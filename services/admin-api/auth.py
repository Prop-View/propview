"""
Closes infra/observability/SECURITY_AUDIT.md section 3's "no
service-to-service authentication" finding for this service: admin-api is
tenant-facing (one real caller per tenant, per the audit's own
recommendation), so this is per-tenant API keys, not a single shared
secret -- a shared secret would let any tenant's caller act as any other
tenant, since RLS only isolates tenants from each other, not
unauthenticated (or cross-tenant) callers from a tenant's data.

Keys are high-entropy random tokens (`generate_api_key`), so a fast
SHA-256 digest (`hash_key`) is the right hash here -- bcrypt/scrypt/argon2
exist to slow down brute-forcing a low-entropy *human* password, which
doesn't apply to a 256-bit random value. Only the hash is ever stored
(`tenant_settings.admin_api_key_hash`, see
../../db/migrations/006_admin_api_auth.sql); the plaintext key is shown
to the caller exactly once, at provisioning time, same as GitHub/Stripe
API tokens.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Depends, Header, HTTPException, Request

from db import tenant_connection


def _bounded_int(name: str, default: int, low: int, high: int) -> int:
    value = int(os.environ.get(name, str(default)))
    if not low <= value <= high:
        raise RuntimeError(f"{name} must be between {low} and {high}")
    return value


# PV-AUTH-02: idle timeout on top of the absolute SESSION_TTL_SECONDS
# (accounts.py). A session unused for this long is rejected exactly like an
# expired one.
SESSION_IDLE_MINUTES = _bounded_int("SESSION_IDLE_MINUTES", 30, 5, 480)
# Sensitive actions need a password/TOTP proof this recent (login counts).
REAUTH_WINDOW_MINUTES = _bounded_int("REAUTH_WINDOW_MINUTES", 10, 1, 60)
# last_seen_at is refreshed at most this often, so a busy dashboard is not
# one UPDATE per request.
_LAST_SEEN_REFRESH = timedelta(seconds=60)


def mfa_required_for_owners() -> bool:
    """PV-AUTH-01 policy knob, read per request so it can be flipped without
    a code change. Default false: turning it on forces every owner without
    MFA into enrollment-only mode at their next request."""
    return os.environ.get("MFA_REQUIRED_FOR_OWNERS", "false").strip().lower() in {"1", "true", "yes"}


@dataclass(frozen=True)
class AuthPrincipal:
    tenant_id: str
    user_id: int | None
    role: str | None
    auth_type: str
    session_token_hash: str | None = None
    reauthenticated_at: datetime | None = None
    mfa_enabled: bool = False


def generate_api_key() -> str:
    return secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


async def require_platform_token(authorization: str | None = Header(default=None)) -> None:
    """Gates tenant provisioning -- a platform-operator-only action (the
    real-world equivalent: whoever's running this SaaS platform onboards
    a new agency, see docs/AGENCY_ONBOARDING.md Stage 1). Deliberately a
    single shared secret, unlike per-tenant auth below: there is exactly
    one legitimate caller class here (platform ops tooling), not one per
    tenant."""
    expected = os.environ.get("PLATFORM_OPERATOR_TOKEN")
    if not expected:
        # Fail closed, not open -- an unconfigured token must not silently
        # grant provisioning access to anyone who can reach this port.
        raise HTTPException(status_code=500, detail="PLATFORM_OPERATOR_TOKEN is not configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or malformed Authorization header")
    token = authorization.removeprefix("Bearer ")
    if not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Invalid platform operator token")


# Routes an owner may still reach while MFA_REQUIRED_FOR_OWNERS forces
# enrollment: enough to enroll, re-authenticate, see who they are, sign out.
_MFA_ENROLLMENT_ROUTES = ("/mfa", "/me", "/logout", "/reauthenticate")


async def require_tenant_auth(
    tenant_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
) -> AuthPrincipal:
    """Gates every tenant-scoped admin-api route. The token must both be
    valid AND belong to *this* tenant_id -- a key provisioned for one
    tenant must not authenticate requests for another, which is the
    entire point of this being per-tenant rather than a shared secret."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or malformed Authorization header")
    token = authorization.removeprefix("Bearer ")
    token_hash = hashlib.sha256(token.encode()).hexdigest()

    async with tenant_connection(tenant_id) as conn:
        session = await conn.fetchrow(
            """
            SELECT s.id, s.user_id, u.role, s.last_seen_at, s.reauthenticated_at,
                   u.mfa_enabled_at
            FROM account_sessions AS s
            JOIN account_users AS u
              ON u.id = s.user_id AND u.tenant_id = s.tenant_id
            WHERE s.tenant_id = $1 AND s.token_hash = $2
              AND s.revoked_at IS NULL AND s.expires_at > now()
              AND s.last_seen_at > now() - make_interval(mins => $3)
              AND u.is_active AND u.email_verified_at IS NOT NULL
            """,
            tenant_id,
            token_hash,
            SESSION_IDLE_MINUTES,
        )
        if session is not None:
            if datetime.now(timezone.utc) - session["last_seen_at"] >= _LAST_SEEN_REFRESH:
                await conn.execute(
                    "UPDATE account_sessions SET last_seen_at = now() WHERE tenant_id = $1 AND id = $2",
                    tenant_id,
                    session["id"],
                )
            principal = AuthPrincipal(
                tenant_id=tenant_id,
                user_id=session["user_id"],
                role=session["role"],
                auth_type="session",
                session_token_hash=token_hash,
                reauthenticated_at=session["reauthenticated_at"],
                mfa_enabled=session["mfa_enabled_at"] is not None,
            )
            if (
                principal.role == "owner"
                and not principal.mfa_enabled
                and mfa_required_for_owners()
            ):
                allowed_prefix = f"/auth/{tenant_id}"
                path = request.url.path
                if not any(path.startswith(allowed_prefix + route) for route in _MFA_ENROLLMENT_ROUTES):
                    raise HTTPException(status_code=403, detail="mfa_enrollment_required")
            return principal
        row = await conn.fetchrow(
            "SELECT admin_api_key_hash FROM tenant_settings WHERE tenant_id = $1", tenant_id
        )
    # Same 401 either way (no provisioned key vs. wrong key) -- a 404-style
    # "tenant not found" here would let an attacker enumerate which
    # tenant_ids have been provisioned.
    if row is None or row["admin_api_key_hash"] is None:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not hmac.compare_digest(hash_key(token), row["admin_api_key_hash"]):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    return AuthPrincipal(tenant_id=tenant_id, user_id=None, role=None, auth_type="api_key")


async def require_owner(principal: AuthPrincipal = Depends(require_tenant_auth)) -> AuthPrincipal:
    """Require an authenticated human owner for account administration."""
    if principal.auth_type != "session" or principal.role != "owner":
        raise HTTPException(status_code=403, detail="Owner session required")
    return principal


async def require_machine_api_key(
    principal: AuthPrincipal = Depends(require_tenant_auth),
) -> AuthPrincipal:
    """Keep long-lived API keys off browser-only credential read routes."""
    if principal.auth_type != "api_key":
        raise HTTPException(status_code=403, detail="Machine API key required")
    return principal


async def require_owner_or_machine(
    principal: AuthPrincipal = Depends(require_tenant_auth),
) -> AuthPrincipal:
    """Allow an agency owner or machine integration, but not an agent session."""
    if principal.auth_type == "api_key":
        return principal
    if principal.role != "owner":
        raise HTTPException(status_code=403, detail="Owner session required")
    return principal


def _has_recent_reauth(principal: AuthPrincipal) -> bool:
    if principal.reauthenticated_at is None:
        return False
    age = datetime.now(timezone.utc) - principal.reauthenticated_at
    return age <= timedelta(minutes=REAUTH_WINDOW_MINUTES)


def _reauth_required() -> HTTPException:
    # Stable machine-readable detail: the dashboard prompts for the
    # password (or TOTP code), calls POST /auth/{tenant}/reauthenticate,
    # then retries the original request.
    return HTTPException(status_code=403, detail="reauth_required")


async def require_recent_reauth(
    principal: AuthPrincipal = Depends(require_tenant_auth),
) -> AuthPrincipal:
    """PV-AUTH-02: a browser session that proved the password or a TOTP
    code within REAUTH_WINDOW_MINUTES (signing in counts)."""
    if principal.auth_type != "session":
        raise HTTPException(status_code=403, detail="Browser session required")
    if not _has_recent_reauth(principal):
        raise _reauth_required()
    return principal


async def require_owner_recent_reauth(
    principal: AuthPrincipal = Depends(require_owner),
) -> AuthPrincipal:
    if not _has_recent_reauth(principal):
        raise _reauth_required()
    return principal


async def require_owner_recent_reauth_or_machine(
    principal: AuthPrincipal = Depends(require_owner_or_machine),
) -> AuthPrincipal:
    """Machine API keys cannot re-authenticate interactively; they keep
    access (a separate, platform-issued credential). Owner browser
    sessions must have re-authenticated recently."""
    if principal.auth_type == "api_key":
        return principal
    if not _has_recent_reauth(principal):
        raise _reauth_required()
    return principal
