"""
Closes infra/observability/SECURITY_AUDIT.md section 4's "no rate
limiting anywhere" finding for this service. Rate limited per tenant_id
(from the URL path -- trivially available to a FastAPI dependency here,
unlike ../tool-router/rate_limit.py where tenant_id lives in the request
body instead), so one tenant's traffic -- or a single leaked/misused
tenant API key -- can't monopolize shared Postgres that every other
tenant's calls also depend on.

Same fixed-window-via-Redis-INCR/EXPIRE design and tradeoff as
../tool-router/rate_limit.py -- see that module's docstring. Duplicated
rather than imported across the service boundary, same as db.py/auth.py.

The budget is per-tenant across *all* routes sharing a given `limit`
(the key is the selected budget plus `tenant_id`, not the route) -- deliberate:
what this protects against is one tenant's overall traffic monopolizing
shared Postgres, not any single endpoint in isolation. Provisioning gets
its own, much tighter, separate budget (`PROVISION_LIMIT`), and dashboard
reads have a larger independent budget so normal staff refreshes do not
consume the write/API budget.
"""

from __future__ import annotations

import hashlib
import os
import time

from fastapi import HTTPException, Request
from redis.asyncio import Redis

from redis_client import get_redis_client

DEFAULT_LIMIT = int(os.environ.get("RATE_LIMIT_ADMIN_REQUESTS_PER_WINDOW", "30"))
# Provisioning mints/rotates a tenant's admin API key -- far rarer and
# more sensitive than a listing upload, so a much tighter ceiling.
PROVISION_LIMIT = int(os.environ.get("RATE_LIMIT_PROVISION_REQUESTS_PER_WINDOW", "5"))
DASHBOARD_LIMIT = int(os.environ.get("RATE_LIMIT_DASHBOARD_REQUESTS_PER_WINDOW", "300"))
DEFAULT_WINDOW_SECONDS = int(os.environ.get("RATE_LIMIT_WINDOW_SECONDS", "60"))
AUTH_LIMIT = int(os.environ.get("RATE_LIMIT_AUTH_REQUESTS_PER_WINDOW", "30"))
# PV-AUTH-01: per-account sign-in throttle, independent of the per-IP
# budget above (a distributed credential-stuffing run rotates IPs; a
# targeted guess at one account does not need to).
LOGIN_ACCOUNT_MAX_FAILURES = int(os.environ.get("LOGIN_ACCOUNT_MAX_FAILURES", "10"))
LOGIN_ACCOUNT_WINDOW_SECONDS = int(os.environ.get("LOGIN_ACCOUNT_WINDOW_SECONDS", "900"))


def client_ip(request: Request) -> str:
    """The client address used for every IP-scoped budget.

    Never parses X-Forwarded-For itself. When the API sits behind a proxy
    (Cloud Run front end, nginx), forwarded headers are honoured only if
    TRUSTED_PROXY_IPS is set -- main.py then installs uvicorn's
    ProxyHeadersMiddleware restricted to those proxy addresses, which
    rewrites request.client before this runs. Unset (the default), a
    client-supplied X-Forwarded-For has no effect on rate limiting.
    Run uvicorn with --forwarded-allow-ips matching TRUSTED_PROXY_IPS (or
    --no-proxy-headers) so the server and the app agree.
    """
    return request.client.host if request.client else "unknown"


def _account_key(tenant_id: str, email: str) -> str:
    digest = hashlib.sha256(f"{tenant_id}:{email.lower()}".encode()).hexdigest()
    return f"lockout:admin-api:login:{digest}"


async def ensure_account_not_locked(tenant_id: str, email: str) -> None:
    """Same 429 whether or not the account exists (no enumeration)."""
    count = await get_redis_client().get(_account_key(tenant_id, email))
    if count is not None and int(count) >= LOGIN_ACCOUNT_MAX_FAILURES:
        raise HTTPException(
            status_code=429,
            detail="Too many failed sign-in attempts for this account; try again later",
        )


async def record_account_failure(tenant_id: str, email: str) -> None:
    redis_client = get_redis_client()
    key = _account_key(tenant_id, email)
    count = await redis_client.incr(key)
    if count == 1:
        await redis_client.expire(key, LOGIN_ACCOUNT_WINDOW_SECONDS)


async def clear_account_failures(tenant_id: str, email: str) -> None:
    await get_redis_client().delete(_account_key(tenant_id, email))


async def _enforce(
    redis_client: Redis,
    key: str,
    limit: int,
    window_seconds: int,
    budget: str,
) -> None:
    bucket = int(time.time()) // window_seconds
    redis_key = f"ratelimit:admin-api:{budget}:{key}:{bucket}"
    count = await redis_client.incr(redis_key)
    if count == 1:
        await redis_client.expire(redis_key, window_seconds)
    if count > limit:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded: {limit} requests per {window_seconds}s for tenant {key!r}",
        )


def rate_limited(
    limit: int = DEFAULT_LIMIT,
    window_seconds: int = DEFAULT_WINDOW_SECONDS,
    budget: str = "tenant",
):
    """Build a rate-limit dependency for one per-tenant budget."""

    async def dependency(tenant_id: str) -> None:
        await _enforce(
            get_redis_client(),
            key=tenant_id,
            limit=limit,
            window_seconds=window_seconds,
            budget=budget,
        )

    return dependency


def platform_rate_limited(
    limit: int = DEFAULT_LIMIT,
    window_seconds: int = DEFAULT_WINDOW_SECONDS,
    budget: str = "platform",
):
    """Build a rate-limit dependency for platform-operator registry routes."""

    async def dependency() -> None:
        await _enforce(
            get_redis_client(),
            key="platform-operator",
            limit=limit,
            window_seconds=window_seconds,
            budget=budget,
        )

    return dependency


def request_rate_limited(
    limit: int = AUTH_LIMIT,
    window_seconds: int = DEFAULT_WINDOW_SECONDS,
    budget: str = "auth",
):
    """Build an IP-scoped limiter for routes without a tenant path yet."""

    async def dependency(request: Request) -> None:
        await _enforce(
            get_redis_client(),
            key=client_ip(request),
            limit=limit,
            window_seconds=window_seconds,
            budget=budget,
        )

    return dependency
