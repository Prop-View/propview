"""
PROP-303: FastAPI Tool Router -- dispatches S2S function-call payloads
(tool name + args, matching Gemini's tool-calling protocol) to the right
handler and returns a JSON-serializable result.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from dotenv import load_dotenv
import asyncpg

load_dotenv()  # real gap found 2026-09-09: this was never called, so a
# .env file here was always silently ignored -- every env var (including
# ones read lazily by imported modules like crypto.py/sms_dispatch.py)
# had to be exported into the shell by hand instead. Must run before the
# tools.* imports below, since search_knowledge_base.py reads
# GEMINI_API_KEY at call time but tools.book_site_visit's own module-level
# code (sys.path wiring) still runs at import time regardless.

from startup_guard import enforce_production_config
from fastapi import Depends, FastAPI, HTTPException  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from pydantic import BaseModel, ConfigDict, ValidationError  # noqa: E402
from redis.exceptions import RedisError  # noqa: E402

from auth import require_internal_token  # noqa: E402
from call_token import CallContext, require_call_context  # noqa: E402
from db import close_pool, get_pool, tenant_connection  # noqa: E402
from rate_limit import enforce_rate_limit  # noqa: E402
from redis_client import close_redis_client, get_redis_client  # noqa: E402
import tool_budget  # noqa: E402
from tools.book_site_visit import BookSiteVisitArgs, book_site_visit  # noqa: E402
from tools.cancel_appointment import CancelAppointmentArgs, cancel_appointment  # noqa: E402
from tools.check_calendar_slots import CheckCalendarSlotsArgs, check_calendar_slots  # noqa: E402
from tools.reschedule_appointment import (  # noqa: E402
    RescheduleAppointmentArgs,
    reschedule_appointment,
)
from tools.get_commute_times import GetCommuteTimesArgs, get_commute_times  # noqa: E402
from tools.get_nearby_places import GetNearbyPlacesArgs, get_nearby_places  # noqa: E402
from tools.get_property_details import GetPropertyDetailsArgs, get_property_details  # noqa: E402
from tools.record_marketing_consent import RecordMarketingConsentArgs, record_marketing_consent  # noqa: E402
from tools.search_knowledge_base import SearchKnowledgeBaseArgs, search_knowledge_base  # noqa: E402
from tools.search_properties import SearchPropertiesArgs, search_properties  # noqa: E402
from tools.update_lead_qualification import UpdateLeadQualificationArgs, update_lead_qualification  # noqa: E402
from tools.verify_caller import (  # noqa: E402
    ConfirmVerificationCodeArgs,
    SendVerificationCodeArgs,
    confirm_verification_code,
    send_verification_code,
)

TOOLS: dict[str, tuple[type[BaseModel], Any]] = {
    "search_properties": (SearchPropertiesArgs, search_properties),
    "get_property_details": (GetPropertyDetailsArgs, get_property_details),
    "search_knowledge_base": (SearchKnowledgeBaseArgs, search_knowledge_base),
    "get_commute_times": (GetCommuteTimesArgs, get_commute_times),
    "get_nearby_places": (GetNearbyPlacesArgs, get_nearby_places),
    "update_lead_qualification": (UpdateLeadQualificationArgs, update_lead_qualification),
    "check_calendar_slots": (CheckCalendarSlotsArgs, check_calendar_slots),
    "book_site_visit": (BookSiteVisitArgs, book_site_visit),
    "reschedule_appointment": (RescheduleAppointmentArgs, reschedule_appointment),
    "cancel_appointment": (CancelAppointmentArgs, cancel_appointment),
    "send_verification_code": (SendVerificationCodeArgs, send_verification_code),
    "confirm_verification_code": (ConfirmVerificationCodeArgs, confirm_verification_code),
    "record_marketing_consent": (RecordMarketingConsentArgs, record_marketing_consent),
}

# Tools needing call-scoped context beyond tenant_id (who's calling, which
# lead row this call has already created) -- never exposed to Gemini's
# function schema, since Gemini has no reliable way to know either. A
# special case here rather than generic kwarg-forwarding plumbing for
# every tool. Cancelling and rescheduling need it for a second reason
# beyond convenience: the caller's own lead is what scopes *which*
# appointments they may touch, so a tool taking an appointment id from
# Gemini alone could change somebody else's booking.
CONTEXT_ARG_TOOLS = {
    "update_lead_qualification",
    "book_site_visit",
    "reschedule_appointment",
    "cancel_appointment",
    "send_verification_code",
    "confirm_verification_code",
    "record_marketing_consent",
}

# PV-CALLER-01: tools whose authorisation is scoped to *this call* (caller
# step-up verification state is keyed by the signed token's call_id).
CALL_SCOPED_TOOLS = {
    # Not for authorisation: the consent row records which call it came from.
    "record_marketing_consent",
    "reschedule_appointment",
    "cancel_appointment",
    "send_verification_code",
    "confirm_verification_code",
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    enforce_production_config()  # PV-SEC-01 / PV-CRYPTO-01: fail closed before serving
    await get_pool()
    yield
    await close_pool()
    await close_redis_client()


app = FastAPI(title="Propview Tool Router", lifespan=lifespan)


class ToolCallRequest(BaseModel):
    """Only what the model chose: which tool, with which args.

    tenant_id / caller_phone_number / lead_id used to live here, trusted
    as sent, with tenant_id defaulting to "default". They now come only
    from the verified call token (call_token.py, PV-AUTH-04). extra="forbid"
    makes an old-style client that still sends them fail loudly with a 422
    instead of having its values silently ignored.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    args: dict[str, Any] = {}


@app.post("/tools/call", dependencies=[Depends(require_internal_token)])
async def call_tool(request: ToolCallRequest, context: CallContext = Depends(require_call_context)):
    # PROP-606 follow-up (SECURITY_AUDIT.md section 4): per-tenant, not
    # per-caller -- the caller is always the same authenticated
    # orchestrator, what this actually protects is one tenant's calls
    # from monopolizing shared Postgres/Redis that every other tenant's
    # calls also depend on.
    await enforce_rate_limit(get_redis_client(), key=context.tenant_id)

    if request.name not in TOOLS:
        raise HTTPException(status_code=404, detail=f"Unknown tool: {request.name}")

    args_model, handler = TOOLS[request.name]
    try:
        args = args_model(**request.args)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc

    # PV-AI-05: per-call, per-tool budget, after validation (a malformed
    # call costs nothing) and before any side effect.
    redis_client = get_redis_client()
    budget = await tool_budget.reserve(redis_client, context.tenant_id, context.call_id, request.name)
    if budget is False:
        return {"name": request.name, "result": tool_budget.budget_exceeded_result(request.name, tool_budget.TOOL_BUDGETS[request.name])}

    extra_kwargs = {}
    if request.name in CONTEXT_ARG_TOOLS:
        extra_kwargs = {"caller_phone_number": context.caller_phone_number, "lead_id": context.lead_id}
    if request.name in CALL_SCOPED_TOOLS:
        extra_kwargs["call_id"] = context.call_id

    try:
        async with tenant_connection(context.tenant_id) as connection:
            try:
                result = await handler(connection, args, tenant_id=context.tenant_id, **extra_kwargs)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BaseException:
        # Nothing happened (or the transaction rolled back), so a
        # refundable budget gets its unit back.
        if budget and budget.refund_when_not_acted:
            await tool_budget.refund(redis_client, context.tenant_id, context.call_id, budget)
        raise
    if budget and budget.refund_when_not_acted and not tool_budget.acted(result):
        await tool_budget.refund(redis_client, context.tenant_id, context.call_id, budget)
    return {"name": request.name, "result": result}


@app.get("/tools/schema", dependencies=[Depends(require_internal_token)])
async def tools_schema():
    """JSON schemas for each tool's args -- the source for the Gemini
    FunctionDeclaration configs the orchestrator will register (Sprint 3/4
    wiring, not built yet)."""
    return {name: model.model_json_schema() for name, (model, _) in TOOLS.items()}


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/ready")
async def readiness():
    dependencies = {"postgres": "connected", "redis": "connected"}
    try:
        pool = await get_pool()
        async with pool.acquire() as connection:
            await connection.fetchval("SELECT 1")
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
        dependencies["postgres"] = "offline"
    try:
        await get_redis_client().ping()
    except (RedisError, OSError, TimeoutError):
        dependencies["redis"] = "offline"

    ready = all(value == "connected" for value in dependencies.values())
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "not_ready",
            "service": "tool-router",
            "dependencies": dependencies,
        },
    )
