"""PV-AUTH-01 / PV-AUTH-02: TOTP MFA (RFC 6238) and session re-authentication.

TOTP uses `cryptography.hazmat.primitives.twofactor.totp.TOTP` (6 digits,
SHA-1, 30 s -- the parameters every authenticator app supports). The
per-user secret is 160 random bits, stored only as MultiFernet ciphertext
(crypto.py / ENCRYPTION_KEY). One step of clock drift either side is
accepted; an accepted step is recorded (mfa_last_used_step) so the same
code cannot be replayed inside its window.

Flow: enroll (needs a recent re-auth) -> confirm with a first code (turns
MFA on and returns 10 one-time recovery codes, shown once, stored as
SHA-256) -> from then on POST /auth/login needs `mfa_code` or
`recovery_code`. Disabling needs a recent re-auth and is refused for
owners while MFA_REQUIRED_FOR_OWNERS is on.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import time

from cryptography.hazmat.primitives.hashes import SHA1
from cryptography.hazmat.primitives.twofactor import InvalidToken
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from account_auth import verify_password
from audit import write_audit
from auth import (
    AuthPrincipal,
    mfa_required_for_owners,
    require_recent_reauth,
    require_tenant_auth,
)
from crypto import decrypt, encrypt
from db import tenant_connection
from rate_limit import (
    clear_account_failures,
    ensure_account_not_locked,
    record_account_failure,
    request_rate_limited,
)

router = APIRouter()

TOTP_DIGITS = 6
TOTP_STEP_SECONDS = 30
RECOVERY_CODE_COUNT = 10
MFA_CODE_PATTERN = r"^[0-9]{6}$"


def _totp(secret: bytes) -> TOTP:
    # RFC 6238 default, and the only hash most authenticator apps support. It is
    # used inside HMAC here, where SHA-1's collision weakness does not apply.
    return TOTP(secret, TOTP_DIGITS, SHA1(), TOTP_STEP_SECONDS)  # nosemgrep: python.cryptography.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1


def new_totp_secret() -> bytes:
    return os.urandom(20)


def secret_to_base32(secret: bytes) -> str:
    return base64.b32encode(secret).decode("ascii").rstrip("=")


def provisioning_uri(secret: bytes, account_name: str, issuer: str = "Propview") -> str:
    return _totp(secret).get_provisioning_uri(account_name, issuer)


def generate_totp(secret: bytes, at: float | None = None) -> str:
    """Used by tests to act as the authenticator app."""
    return _totp(secret).generate(int(at if at is not None else time.time())).decode("ascii")


def verify_totp(secret: bytes, code: str, last_used_step: int | None, at: float | None = None) -> int | None:
    """Return the matched time step, or None. Steps at or before
    last_used_step are refused (replay protection)."""
    now = int(at if at is not None else time.time())
    current = now // TOTP_STEP_SECONDS
    totp = _totp(secret)
    for step in (current - 1, current, current + 1):
        if last_used_step is not None and step <= last_used_step:
            continue
        try:
            totp.verify(code.encode("ascii"), step * TOTP_STEP_SECONDS)
        except InvalidToken:
            continue
        return step
    return None


def _normalize_recovery_code(code: str) -> str:
    return "".join(ch for ch in code.lower() if ch.isalnum())


def hash_recovery_code(code: str) -> str:
    return hashlib.sha256(_normalize_recovery_code(code).encode("ascii")).hexdigest()


def generate_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> list[str]:
    codes = []
    for _ in range(count):
        raw = base64.b32encode(secrets.token_bytes(10)).decode("ascii").lower()  # 80 bits
        codes.append("-".join(raw[i : i + 4] for i in range(0, 16, 4)))
    return codes


async def _store_recovery_codes(conn, tenant_id: str, user_id: int) -> list[str]:
    codes = generate_recovery_codes()
    await conn.execute(
        "DELETE FROM account_mfa_recovery_codes WHERE tenant_id = $1 AND user_id = $2",
        tenant_id,
        user_id,
    )
    await conn.executemany(
        "INSERT INTO account_mfa_recovery_codes (tenant_id, user_id, code_hash) VALUES ($1, $2, $3)",
        [(tenant_id, user_id, hash_recovery_code(code)) for code in codes],
    )
    return codes


async def verify_second_factor(
    conn,
    tenant_id: str,
    user_id: int,
    mfa_code: str | None,
    recovery_code: str | None,
) -> str | None:
    """Check a TOTP or recovery code for a user with MFA enabled. Consumes
    the code on success. Returns "totp"/"recovery_code", or None."""
    if mfa_code:
        row = await conn.fetchrow(
            """
            SELECT mfa_secret_encrypted, mfa_last_used_step FROM account_users
            WHERE tenant_id = $1 AND id = $2 AND mfa_enabled_at IS NOT NULL
            FOR UPDATE
            """,
            tenant_id,
            user_id,
        )
        if row is None or row["mfa_secret_encrypted"] is None:
            return None
        secret = base64.b64decode(decrypt(row["mfa_secret_encrypted"]))
        step = verify_totp(secret, mfa_code, row["mfa_last_used_step"])
        if step is None:
            return None
        await conn.execute(
            "UPDATE account_users SET mfa_last_used_step = $3 WHERE tenant_id = $1 AND id = $2",
            tenant_id,
            user_id,
            step,
        )
        return "totp"
    if recovery_code:
        used = await conn.fetchval(
            """
            UPDATE account_mfa_recovery_codes SET used_at = now()
            WHERE tenant_id = $1 AND user_id = $2 AND code_hash = $3 AND used_at IS NULL
            RETURNING id
            """,
            tenant_id,
            user_id,
            hash_recovery_code(recovery_code),
        )
        return "recovery_code" if used is not None else None
    return None


class MfaCodeRequest(BaseModel):
    code: str = Field(pattern=MFA_CODE_PATTERN)


class SecondFactorRequest(BaseModel):
    mfa_code: str | None = Field(default=None, pattern=MFA_CODE_PATTERN)
    recovery_code: str | None = Field(default=None, min_length=8, max_length=64)


class ReauthenticateRequest(BaseModel):
    password: str | None = Field(default=None, min_length=1, max_length=256)
    mfa_code: str | None = Field(default=None, pattern=MFA_CODE_PATTERN)
    recovery_code: str | None = Field(default=None, min_length=8, max_length=64)


def _session_principal(principal: AuthPrincipal) -> AuthPrincipal:
    if principal.auth_type != "session" or principal.user_id is None:
        raise HTTPException(status_code=403, detail="Browser session required")
    return principal


@router.get("/auth/{tenant_id}/mfa")
async def mfa_status(tenant_id: str, principal: AuthPrincipal = Depends(require_tenant_auth)):
    principal = _session_principal(principal)
    async with tenant_connection(tenant_id) as conn:
        row = await conn.fetchrow(
            """
            SELECT u.mfa_enabled_at,
                   (SELECT count(*) FROM account_mfa_recovery_codes AS c
                    WHERE c.tenant_id = u.tenant_id AND c.user_id = u.id AND c.used_at IS NULL)::int
                       AS recovery_codes_remaining
            FROM account_users AS u WHERE u.tenant_id = $1 AND u.id = $2
            """,
            tenant_id,
            principal.user_id,
        )
    return {
        "enabled": row["mfa_enabled_at"] is not None,
        "enabled_at": row["mfa_enabled_at"],
        "recovery_codes_remaining": row["recovery_codes_remaining"],
        "required": principal.role == "owner" and mfa_required_for_owners(),
    }


@router.post(
    "/auth/{tenant_id}/mfa/enroll",
    dependencies=[Depends(request_rate_limited(budget="mfa"))],
)
async def mfa_enroll(tenant_id: str, principal: AuthPrincipal = Depends(require_recent_reauth)):
    async with tenant_connection(tenant_id) as conn:
        user = await conn.fetchrow(
            "SELECT email, mfa_enabled_at FROM account_users WHERE tenant_id = $1 AND id = $2",
            tenant_id,
            principal.user_id,
        )
        if user["mfa_enabled_at"] is not None:
            raise HTTPException(status_code=409, detail="MFA is already enabled; disable it first to re-enroll")
        secret = new_totp_secret()
        await conn.execute(
            """
            UPDATE account_users SET mfa_pending_secret_encrypted = $3, updated_at = now()
            WHERE tenant_id = $1 AND id = $2
            """,
            tenant_id,
            principal.user_id,
            encrypt(base64.b64encode(secret).decode("ascii")),
        )
        await write_audit(
            conn, tenant_id, "account.mfa_enrollment_started", principal.user_id,
            "account_user", principal.user_id,
        )
    return {
        "secret": secret_to_base32(secret),
        "otpauth_uri": provisioning_uri(secret, f"{user['email']} ({tenant_id})"),
        "digits": TOTP_DIGITS,
        "period": TOTP_STEP_SECONDS,
    }


@router.post(
    "/auth/{tenant_id}/mfa/confirm",
    dependencies=[Depends(request_rate_limited(budget="mfa"))],
)
async def mfa_confirm(
    tenant_id: str,
    request: MfaCodeRequest,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    principal = _session_principal(principal)
    async with tenant_connection(tenant_id) as conn:
        row = await conn.fetchrow(
            """
            SELECT mfa_pending_secret_encrypted FROM account_users
            WHERE tenant_id = $1 AND id = $2 FOR UPDATE
            """,
            tenant_id,
            principal.user_id,
        )
        if row is None or row["mfa_pending_secret_encrypted"] is None:
            raise HTTPException(status_code=409, detail="Start MFA enrollment first")
        secret = base64.b64decode(decrypt(row["mfa_pending_secret_encrypted"]))
        step = verify_totp(secret, request.code, None)
        if step is None:
            raise HTTPException(status_code=400, detail="Invalid MFA code")
        await conn.execute(
            """
            UPDATE account_users
            SET mfa_secret_encrypted = mfa_pending_secret_encrypted,
                mfa_pending_secret_encrypted = NULL,
                mfa_enabled_at = now(), mfa_last_used_step = $3, updated_at = now()
            WHERE tenant_id = $1 AND id = $2
            """,
            tenant_id,
            principal.user_id,
            step,
        )
        codes = await _store_recovery_codes(conn, tenant_id, principal.user_id)
        await conn.execute(
            "UPDATE account_sessions SET reauthenticated_at = now() WHERE tenant_id = $1 AND token_hash = $2",
            tenant_id,
            principal.session_token_hash,
        )
        await write_audit(
            conn, tenant_id, "account.mfa_enabled", principal.user_id,
            "account_user", principal.user_id,
        )
    return {"enabled": True, "recovery_codes": codes}


@router.post(
    "/auth/{tenant_id}/mfa/recovery-codes",
    dependencies=[Depends(request_rate_limited(budget="mfa"))],
)
async def mfa_regenerate_recovery_codes(
    tenant_id: str, principal: AuthPrincipal = Depends(require_recent_reauth)
):
    async with tenant_connection(tenant_id) as conn:
        enabled = await conn.fetchval(
            "SELECT mfa_enabled_at IS NOT NULL FROM account_users WHERE tenant_id = $1 AND id = $2",
            tenant_id,
            principal.user_id,
        )
        if not enabled:
            raise HTTPException(status_code=409, detail="MFA is not enabled")
        codes = await _store_recovery_codes(conn, tenant_id, principal.user_id)
        await write_audit(
            conn, tenant_id, "account.mfa_recovery_codes_regenerated", principal.user_id,
            "account_user", principal.user_id,
        )
    return {"recovery_codes": codes}


@router.post(
    "/auth/{tenant_id}/mfa/disable",
    dependencies=[Depends(request_rate_limited(budget="mfa"))],
)
async def mfa_disable(tenant_id: str, principal: AuthPrincipal = Depends(require_recent_reauth)):
    if principal.role == "owner" and mfa_required_for_owners():
        raise HTTPException(status_code=403, detail="MFA is required for owner accounts")
    async with tenant_connection(tenant_id) as conn:
        changed = await conn.fetchval(
            """
            UPDATE account_users
            SET mfa_secret_encrypted = NULL, mfa_pending_secret_encrypted = NULL,
                mfa_enabled_at = NULL, mfa_last_used_step = NULL, updated_at = now()
            WHERE tenant_id = $1 AND id = $2 AND mfa_enabled_at IS NOT NULL
            RETURNING id
            """,
            tenant_id,
            principal.user_id,
        )
        if changed is None:
            raise HTTPException(status_code=409, detail="MFA is not enabled")
        await conn.execute(
            "DELETE FROM account_mfa_recovery_codes WHERE tenant_id = $1 AND user_id = $2",
            tenant_id,
            principal.user_id,
        )
        # Other sessions were established with MFA; end them.
        await conn.execute(
            """
            UPDATE account_sessions SET revoked_at = now()
            WHERE tenant_id = $1 AND user_id = $2 AND revoked_at IS NULL AND token_hash <> $3
            """,
            tenant_id,
            principal.user_id,
            principal.session_token_hash,
        )
        await write_audit(
            conn, tenant_id, "account.mfa_disabled", principal.user_id,
            "account_user", principal.user_id,
        )
    return {"enabled": False}


@router.post(
    "/auth/{tenant_id}/reauthenticate",
    dependencies=[Depends(request_rate_limited(budget="reauth"))],
)
async def reauthenticate(
    tenant_id: str,
    request: ReauthenticateRequest,
    principal: AuthPrincipal = Depends(require_tenant_auth),
):
    """PV-AUTH-02: refresh the session's re-authentication time. Accounts
    with MFA prove a TOTP (or recovery) code; accounts without MFA prove the
    password. Failures count toward the per-account sign-in lockout."""
    principal = _session_principal(principal)
    async with tenant_connection(tenant_id) as conn:
        user = await conn.fetchrow(
            "SELECT email, password_hash, mfa_enabled_at FROM account_users WHERE tenant_id = $1 AND id = $2",
            tenant_id,
            principal.user_id,
        )
    await ensure_account_not_locked(tenant_id, user["email"])
    method: str | None = None
    async with tenant_connection(tenant_id) as conn:
        if user["mfa_enabled_at"] is not None:
            method = await verify_second_factor(
                conn, tenant_id, principal.user_id, request.mfa_code, request.recovery_code
            )
        elif request.password is not None and verify_password(user["password_hash"], request.password):
            method = "password"
        if method is not None:
            await conn.execute(
                "UPDATE account_sessions SET reauthenticated_at = now() WHERE tenant_id = $1 AND token_hash = $2",
                tenant_id,
                principal.session_token_hash,
            )
        await write_audit(
            conn, tenant_id,
            "account.reauthenticated" if method else "account.reauthentication_failed",
            principal.user_id, "account_user", principal.user_id,
            {"method": method} if method else {},
        )
    if method is None:
        await record_account_failure(tenant_id, user["email"])
        detail = "Invalid MFA code" if user["mfa_enabled_at"] is not None else "Invalid password"
        raise HTTPException(status_code=401, detail=detail)
    await clear_account_failures(tenant_id, user["email"])
    return {"status": "reauthenticated"}
