"""PV-AI-05: per-call, per-tool budgets.

The per-tenant rate limit (rate_limit.py, 120 requests / 10 s) protects
shared infrastructure from one tenant. It does nothing about one *call*
doing something many times: a model talked (or injected) into a loop can
cancel and re-book every appointment a caller has, or hammer the knowledge
base for the length of the call. These caps are per call (keyed by the
signed token's call_id, PV-AUTH-04) and per tool group.

What is counted:

- Read tools (search, details, slots, knowledge base) count every call.
- Write tools that can come back without acting -- verification_required,
  needs_disambiguation, confirmation_required, or an error such as "that
  slot has gone" -- are *refunded* when they don't act. Their budget is a
  cap on changes that actually happened, so the normal
  try -> verify -> disambiguate -> confirm sequence does not use up the
  allowance before the caller has changed anything.

The counter is reserved atomically (INCR) before the handler runs, so two
concurrent calls cannot both squeeze under the limit.

Over budget is a 200 with a structured result, not a 4xx/5xx: the
orchestrator turns HTTP errors into an exception string, and the model
needs a stable, named signal it has been told how to handle (the system
prompt's `tool_budget_exceeded` rule).

send_verification_code / confirm_verification_code are not listed: they
already carry their own per-call and per-number caps
(tools/_caller_verification.py).
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from redis.asyncio import Redis

logger = logging.getLogger("tool_router.tool_budget")

# A call that outlives this is an outlier; the key only has to survive
# the call it belongs to.
BUDGET_TTL_SECONDS = 6 * 60 * 60


@dataclass(frozen=True)
class Budget:
    group: str
    limit: int
    refund_when_not_acted: bool = False


def _limit(name: str, default: int) -> int:
    return int(os.environ.get(f"TOOL_BUDGET_{name.upper()}", str(default)))


# cancel + reschedule share one budget: moving a visit four times is as
# suspicious as cancelling four.
_APPOINTMENT_CHANGE = Budget("appointment_change", _limit("appointment_change", 3), refund_when_not_acted=True)

TOOL_BUDGETS: dict[str, Budget] = {
    "cancel_appointment": _APPOINTMENT_CHANGE,
    "reschedule_appointment": _APPOINTMENT_CHANGE,
    "book_site_visit": Budget("book_site_visit", _limit("book_site_visit", 3), refund_when_not_acted=True),
    "update_lead_qualification": Budget("update_lead_qualification", _limit("update_lead_qualification", 20)),
    "search_properties": Budget("search_properties", _limit("search_properties", 30)),
    "get_property_details": Budget("get_property_details", _limit("get_property_details", 30)),
    "search_knowledge_base": Budget("search_knowledge_base", _limit("search_knowledge_base", 30)),
    "check_calendar_slots": Budget("check_calendar_slots", _limit("check_calendar_slots", 30)),
    # Each of these is a paid Google Maps call (several, for nearby places).
    "get_commute_times": Budget("get_commute_times", _limit("get_commute_times", 10)),
    "get_nearby_places": Budget("get_nearby_places", _limit("get_nearby_places", 8)),
    # Asked once per call; a few retries at most.
    "record_marketing_consent": Budget("record_marketing_consent", _limit("record_marketing_consent", 3)),
}

_NOT_ACTED_FLAGS = ("verification_required", "needs_disambiguation", "confirmation_required")


def budget_key(tenant_id: str, call_id: str, group: str) -> str:
    return f"toolbudget:{tenant_id}:{call_id}:{group}"


def budget_exceeded_result(tool: str, budget: Budget) -> dict:
    return {
        "error": "tool_budget_exceeded",
        "tool": tool,
        "limit": budget.limit,
        "message": (
            f"{tool} has reached its limit of {budget.limit} for this call. Do not retry; "
            "offer to have someone follow up or transfer the caller to a person."
        ),
    }


async def reserve(redis: Redis, tenant_id: str, call_id: str, tool: str) -> Budget | None | bool:
    """Reserve one unit of `tool`'s budget for this call.

    Returns the Budget when reserved, None when the tool has no budget,
    and False when the call is over budget (nothing is held in that case).
    """
    budget = TOOL_BUDGETS.get(tool)
    if budget is None:
        return None
    key = budget_key(tenant_id, call_id, budget.group)
    count = await redis.incr(key)
    if count == 1:
        await redis.expire(key, BUDGET_TTL_SECONDS)
    if count > budget.limit:
        await redis.decr(key)
        # Identifiers only -- no args, no caller number.
        logger.warning(
            "tool_budget_exceeded tenant_id=%s call_id=%s tool=%s group=%s limit=%d",
            tenant_id,
            call_id,
            tool,
            budget.group,
            budget.limit,
        )
        return False
    return budget


def acted(result: object) -> bool:
    """False for the documented "did nothing yet" shapes."""
    if isinstance(result, dict):
        return not any(result.get(flag) is True for flag in _NOT_ACTED_FLAGS)
    return True


async def refund(redis: Redis, tenant_id: str, call_id: str, budget: Budget) -> None:
    await redis.decr(budget_key(tenant_id, call_id, budget.group))
