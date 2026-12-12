"""PV-DISC-04 (2026-12-11): runtime AI kill switch -- operator/owner API.

Contract (read by the orchestrator at dispatch and mid-call):
  Redis key  propview:killswitch:global              -> AI disabled for every tenant
  Redis key  propview:killswitch:tenant:{tenant_id}  -> AI disabled for one tenant
  Presence of the key = disabled. Value = JSON {"reason", "set_by", "set_at"}
  (set_at ISO-8601 UTC; set_by "platform_operator" or "user:<id>" -- never
  an email or name). No TTL: a switch stays on until explicitly cleared.

Who may do what:
  * Platform operator (PLATFORM_OPERATOR_TOKEN): set/clear global and any tenant.
  * Tenant owner (browser session + recent re-auth, PV-AUTH-02): set/clear
    their own tenant -- but cannot clear a switch the platform set.
  * Any authenticated tenant principal: read status.
Every change is written to audit_log (tenant changes under the tenant;
global changes under the reserved audit tenant "_platform").
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from redis.exceptions import RedisError

from audit import write_audit
from auth import AuthPrincipal, require_owner_recent_reauth, require_platform_token, require_tenant_auth
from db import tenant_connection
from rate_limit import PROVISION_LIMIT, platform_rate_limited, rate_limited
from redis_client import get_redis_client

router = APIRouter()

GLOBAL_KEY = "propview:killswitch:global"
PLATFORM_AUDIT_TENANT = "_platform"
PLATFORM_ACTOR = "platform_operator"
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def tenant_key(tenant_id: str) -> str:
    return f"propview:killswitch:tenant:{tenant_id}"


class KillSwitchRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def single_line(cls, value: str) -> str:
        value = value.strip()
        if not value or any(unicodedata.category(ch).startswith("C") for ch in value):
            raise ValueError("reason must be a non-blank single line of printable text")
        return value


def _valid_tenant(tenant_id: str) -> str:
    if not _SLUG_RE.fullmatch(tenant_id):
        raise HTTPException(status_code=422, detail="Invalid tenant id")
    return tenant_id


async def _read(key: str) -> dict | None:
    try:
        raw = await get_redis_client().get(key)
    except RedisError as exc:
        raise HTTPException(status_code=503, detail="Kill-switch store is unavailable") from exc
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        value = {"reason": "unparseable value", "set_by": "unknown", "set_at": None}
    return {"active": True, **value}


async def _set(key: str, reason: str, set_by: str) -> dict:
    value = {"reason": reason, "set_by": set_by, "set_at": datetime.now(timezone.utc).isoformat()}
    try:
        await get_redis_client().set(key, json.dumps(value))
    except RedisError as exc:
        raise HTTPException(status_code=503, detail="Kill-switch store is unavailable") from exc
    return {"active": True, **value}


async def _clear(key: str) -> bool:
    try:
        return bool(await get_redis_client().delete(key))
    except RedisError as exc:
        raise HTTPException(status_code=503, detail="Kill-switch store is unavailable") from exc


def _status(value: dict | None) -> dict:
    return value if value is not None else {"active": False}


async def _audit(tenant_id: str, action: str, actor_user_id: int | None, metadata: dict) -> None:
    async with tenant_connection(tenant_id) as conn:
        await write_audit(conn, tenant_id, action, actor_user_id, "kill_switch", tenant_id, metadata)


_PLATFORM_READ = [Depends(require_platform_token), Depends(platform_rate_limited(budget="platform-read"))]
_PLATFORM_WRITE = [
    Depends(require_platform_token),
    Depends(platform_rate_limited(PROVISION_LIMIT, budget="platform-write")),
]


@router.get("/admin/platform/kill-switch", dependencies=_PLATFORM_READ)
async def platform_global_status():
    return {"global": _status(await _read(GLOBAL_KEY))}


@router.put("/admin/platform/kill-switch", dependencies=_PLATFORM_WRITE)
async def platform_global_set(request: KillSwitchRequest):
    value = await _set(GLOBAL_KEY, request.reason, PLATFORM_ACTOR)
    await _audit(PLATFORM_AUDIT_TENANT, "kill_switch.global_enabled", None, {"reason": request.reason, "set_by": PLATFORM_ACTOR})
    return {"global": value}


@router.delete("/admin/platform/kill-switch", dependencies=_PLATFORM_WRITE)
async def platform_global_clear():
    cleared = await _clear(GLOBAL_KEY)
    await _audit(PLATFORM_AUDIT_TENANT, "kill_switch.global_cleared", None, {"was_active": cleared, "set_by": PLATFORM_ACTOR})
    return {"global": {"active": False}, "cleared": cleared}


@router.get("/admin/platform/tenants/{tenant_id}/kill-switch", dependencies=_PLATFORM_READ)
async def platform_tenant_status(tenant_id: str):
    _valid_tenant(tenant_id)
    return {"global": _status(await _read(GLOBAL_KEY)), "tenant": _status(await _read(tenant_key(tenant_id)))}


@router.put("/admin/platform/tenants/{tenant_id}/kill-switch", dependencies=_PLATFORM_WRITE)
async def platform_tenant_set(tenant_id: str, request: KillSwitchRequest):
    _valid_tenant(tenant_id)
    value = await _set(tenant_key(tenant_id), request.reason, PLATFORM_ACTOR)
    await _audit(tenant_id, "kill_switch.tenant_enabled", None, {"reason": request.reason, "set_by": PLATFORM_ACTOR})
    return {"tenant": value}


@router.delete("/admin/platform/tenants/{tenant_id}/kill-switch", dependencies=_PLATFORM_WRITE)
async def platform_tenant_clear(tenant_id: str):
    _valid_tenant(tenant_id)
    cleared = await _clear(tenant_key(tenant_id))
    await _audit(tenant_id, "kill_switch.tenant_cleared", None, {"was_active": cleared, "set_by": PLATFORM_ACTOR})
    return {"tenant": {"active": False}, "cleared": cleared}


@router.get(
    "/admin/tenants/{tenant_id}/kill-switch",
    dependencies=[Depends(require_tenant_auth), Depends(rate_limited(budget="kill-switch"))],
)
async def tenant_status(tenant_id: str):
    return {"global": _status(await _read(GLOBAL_KEY)), "tenant": _status(await _read(tenant_key(tenant_id)))}


@router.put(
    "/admin/tenants/{tenant_id}/kill-switch",
    dependencies=[Depends(rate_limited(budget="kill-switch"))],
)
async def tenant_set(
    tenant_id: str,
    request: KillSwitchRequest,
    principal: AuthPrincipal = Depends(require_owner_recent_reauth),
):
    existing = await _read(tenant_key(tenant_id))
    if existing is not None and existing.get("set_by") == PLATFORM_ACTOR:
        raise HTTPException(status_code=409, detail="The platform has disabled AI for this tenant")
    set_by = f"user:{principal.user_id}"
    value = await _set(tenant_key(tenant_id), request.reason, set_by)
    await _audit(tenant_id, "kill_switch.tenant_enabled", principal.user_id, {"reason": request.reason, "set_by": set_by})
    return {"tenant": value}


@router.delete(
    "/admin/tenants/{tenant_id}/kill-switch",
    dependencies=[Depends(rate_limited(budget="kill-switch"))],
)
async def tenant_clear(
    tenant_id: str,
    principal: AuthPrincipal = Depends(require_owner_recent_reauth),
):
    existing = await _read(tenant_key(tenant_id))
    if existing is not None and existing.get("set_by") == PLATFORM_ACTOR:
        raise HTTPException(status_code=409, detail="Only the platform operator can clear this switch")
    cleared = await _clear(tenant_key(tenant_id))
    await _audit(
        tenant_id, "kill_switch.tenant_cleared", principal.user_id,
        {"was_active": cleared, "set_by": f"user:{principal.user_id}"},
    )
    return {"tenant": {"active": False}, "cleared": cleared}
