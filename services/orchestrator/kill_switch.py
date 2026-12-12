"""
PV-DISC-04: runtime kill switch for the AI agent, orchestrator side.

Contract (the Admin API writes these; this module only reads them):

- Redis key `propview:killswitch:global` -- present = AI disabled for
  every tenant.
- Redis key `propview:killswitch:tenant:{tenant_id}` -- present = AI
  disabled for that tenant.
- Value: a JSON string {"reason": str, "set_by": str, "set_at": iso8601}.
  Presence alone decides; an unparseable value still disables.
- Env var `AI_KILL_SWITCH=1` (also "true"/"yes") = global off without
  Redis, for when Redis itself is the thing that is broken.

Checked at dispatch, before a Gemini session is opened, and polled
mid-call (call_session.py / orchestrator.py). When disabled, the caller
hears a fixed notice and is transferred to the tenant's broker number if
one is configured, otherwise the call ends politely.

Fail-OPEN on a Redis error, deliberately: a Redis outage must not take
every call down with it, and the env var still works without Redis. The
failure is logged at ERROR on every check so it cannot go unnoticed.
"""

from __future__ import annotations

import json
import logging
import os

logger = logging.getLogger("kill_switch")

GLOBAL_KEY = "propview:killswitch:global"
TENANT_KEY_PREFIX = "propview:killswitch:tenant:"
ENV_VAR = "AI_KILL_SWITCH"
DEFAULT_POLL_SECONDS = 5.0


def tenant_key(tenant_id: str) -> str:
    return f"{TENANT_KEY_PREFIX}{tenant_id}"


def env_kill_switch_on() -> bool:
    return os.environ.get(ENV_VAR, "").strip().lower() in {"1", "true", "yes", "on"}


def _reason_from_value(raw) -> str:
    if isinstance(raw, bytes):
        raw = raw.decode(errors="replace")
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return "unspecified"
    if isinstance(value, dict) and isinstance(value.get("reason"), str) and value["reason"]:
        return value["reason"]
    return "unspecified"


async def is_ai_disabled(redis, tenant_id: str) -> tuple[bool, str]:
    """(disabled, reason). `redis` is a redis.asyncio client or None.

    Never raises: an unreachable Redis returns (False, "redis_unavailable")
    after logging an ERROR -- availability wins over the switch, and the
    env var remains the Redis-independent off switch."""
    if env_kill_switch_on():
        return True, f"env:{ENV_VAR}"
    if redis is None:
        return False, ""
    try:
        global_value, tenant_value = await redis.mget(GLOBAL_KEY, tenant_key(tenant_id))
    except Exception:  # noqa: BLE001 -- any client/connection failure is the same outcome
        logger.error(
            "KILL SWITCH CHECK FAILED: Redis unreachable; proceeding with the AI agent "
            "ENABLED for tenant %r (fail-open). Set %s=1 to disable without Redis.",
            tenant_id,
            ENV_VAR,
            exc_info=True,
        )
        return False, "redis_unavailable"
    if global_value is not None:
        return True, f"global:{_reason_from_value(global_value)}"
    if tenant_value is not None:
        return True, f"tenant:{_reason_from_value(tenant_value)}"
    return False, ""
