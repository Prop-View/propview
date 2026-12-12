"""PV-PRIV-07 (2026-12-11): per-data-subject access and erasure (DSAR).

The tenant (agency) is the controller and verifies the requester's
identity; these endpoints execute the request for exactly one contact,
identified by phone number (E.164) or email. Owner browser session with a
recent re-auth only (PV-AUTH-02) -- not machine API keys -- and audited
with ids and counts, never the identifier itself.

Data located per subject (FK graph from contacts):
  contacts -> leads (contact_id) -> appointments, follow_ups (lead_id)
  interactions (contact_id | lead_id) -> call_id
  call_analytics (call_id | lead_id)
  conversation_turns, tool_invocations, compliance_events (call_id)
  consent_records (contact_id)
  Redis: caller_verify:number:{tenant}:{phone} (raw phone in the key),
         caller_verify:{code,ok,sends}:{tenant}:{call_id},
         call_context:{call_id} (live transcript window).

Erasure keeps two things, both NEEDS LEGAL REVIEW:
  * usage_events rows (billing records, keyed by call id only, no content);
  * an SMS opt-out: if the contact's latest marketing consent is
    granted=false, the contact row is kept as a suppression stub (phone
    only; name/email cleared) with its marketing consent rows, so the
    number is never texted again. Everything else is deleted.
Not reached: events in the agency's Google Calendar
(appointments.calendar_event_id) -- returned as a count for the agency to
remove; email/webhook outboxes hold ids only, no subject PII.
"""

from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, model_validator
from redis.exceptions import RedisError

from audit import write_audit
from auth import AuthPrincipal, require_owner_recent_reauth
from db import tenant_connection
from rate_limit import rate_limited
from redis_client import get_redis_client

router = APIRouter()
_E164 = re.compile(r"^\+[1-9][0-9]{1,14}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_JSON_FIELDS = {"tools_used", "input_params", "output_result", "evidence", "metadata"}


class SubjectRequest(BaseModel):
    phone_number: str | None = Field(default=None, max_length=16)
    email: str | None = Field(default=None, max_length=320)

    @model_validator(mode="after")
    def exactly_one(self):
        if (self.phone_number is None) == (self.email is None):
            raise ValueError("Provide exactly one of phone_number or email")
        if self.phone_number is not None and not _E164.fullmatch(self.phone_number):
            raise ValueError("phone_number must be E.164")
        if self.email is not None:
            self.email = self.email.strip().lower()
            if not _EMAIL.fullmatch(self.email):
                raise ValueError("email is not valid")
        return self


class SubjectDeleteRequest(SubjectRequest):
    confirm: bool = False


def _rows(rows) -> list[dict]:
    out = []
    for row in rows:
        item = dict(row)
        item.pop("embedding", None)  # derived vector, not subject data
        for key in _JSON_FIELDS & item.keys():
            if isinstance(item[key], str):
                item[key] = json.loads(item[key])
        out.append(item)
    return out


async def _locate(conn, tenant_id: str, request: SubjectRequest) -> dict:
    contacts = await conn.fetch(
        """
        SELECT id, full_name, phone_number, email, created_at FROM contacts
        WHERE tenant_id = $1 AND (phone_number = $2 OR lower(email) = $3)
        """,
        tenant_id,
        request.phone_number,
        request.email,
    )
    contact_ids = [r["id"] for r in contacts]
    leads = await conn.fetch(
        "SELECT * FROM leads WHERE tenant_id = $1 AND contact_id = ANY($2::bigint[])", tenant_id, contact_ids
    )
    lead_ids = [r["id"] for r in leads]
    interactions = await conn.fetch(
        """
        SELECT * FROM interactions WHERE tenant_id = $1
          AND (contact_id = ANY($2::bigint[]) OR lead_id = ANY($3::bigint[]))
        """,
        tenant_id, contact_ids, lead_ids,
    )
    analytics = await conn.fetch(
        """
        SELECT * FROM call_analytics WHERE tenant_id = $1
          AND (lead_id = ANY($2::bigint[]) OR call_id = ANY($3::text[]))
        """,
        tenant_id, lead_ids, [r["call_id"] for r in interactions if r["call_id"]],
    )
    call_ids = sorted({r["call_id"] for r in [*interactions, *analytics] if r["call_id"]})
    return {
        "contacts": contacts,
        "contact_ids": contact_ids,
        "leads": leads,
        "lead_ids": lead_ids,
        "interactions": interactions,
        "call_analytics": analytics,
        "call_ids": call_ids,
    }


async def _related(conn, tenant_id: str, found: dict) -> dict:
    lead_ids, call_ids, contact_ids = found["lead_ids"], found["call_ids"], found["contact_ids"]
    q = {
        "appointments": ("SELECT * FROM appointments WHERE tenant_id = $1 AND lead_id = ANY($2::bigint[])", lead_ids),
        "follow_ups": ("SELECT * FROM follow_ups WHERE tenant_id = $1 AND lead_id = ANY($2::bigint[])", lead_ids),
        "conversation_turns": ("SELECT * FROM conversation_turns WHERE tenant_id = $1 AND call_id = ANY($2::text[]) ORDER BY call_id, turn_index", call_ids),
        "tool_invocations": ("SELECT * FROM tool_invocations WHERE tenant_id = $1 AND call_id = ANY($2::text[]) ORDER BY id", call_ids),
        "compliance_events": ("SELECT * FROM compliance_events WHERE tenant_id = $1 AND call_id = ANY($2::text[]) ORDER BY id", call_ids),
        "consent_records": ("SELECT * FROM consent_records WHERE tenant_id = $1 AND contact_id = ANY($2::bigint[]) ORDER BY id", contact_ids),
        "usage_events": ("SELECT * FROM usage_events WHERE tenant_id = $1 AND source_id = ANY($2::text[]) ORDER BY id", call_ids),
    }
    return {name: await conn.fetch(sql, tenant_id, arg) for name, (sql, arg) in q.items()}


@router.post(
    "/admin/tenants/{tenant_id}/privacy/subjects/export",
    dependencies=[Depends(rate_limited(budget="privacy-subject"))],
)
async def export_subject(
    tenant_id: str,
    request: SubjectRequest,
    principal: AuthPrincipal = Depends(require_owner_recent_reauth),
):
    async with tenant_connection(tenant_id) as conn:
        found = await _locate(conn, tenant_id, request)
        if not found["contact_ids"]:
            raise HTTPException(status_code=404, detail="No contact matches that identifier")
        related = await _related(conn, tenant_id, found)
        await write_audit(
            conn, tenant_id, "privacy.subject_exported", principal.user_id, "contact",
            ",".join(str(i) for i in found["contact_ids"]),
            {"contact_ids": found["contact_ids"], "call_count": len(found["call_ids"])},
        )
    data = {
        "contacts": _rows(found["contacts"]),
        "leads": _rows(found["leads"]),
        "interactions": _rows(found["interactions"]),
        "call_analytics": _rows(found["call_analytics"]),
        **{name: _rows(rows) for name, rows in related.items()},
    }
    return jsonable_encoder({"tenant_id": tenant_id, "data": data})


@router.post(
    "/admin/tenants/{tenant_id}/privacy/subjects/delete",
    dependencies=[Depends(rate_limited(budget="privacy-subject"))],
)
async def delete_subject(
    tenant_id: str,
    request: SubjectDeleteRequest,
    principal: AuthPrincipal = Depends(require_owner_recent_reauth),
):
    if not request.confirm:
        raise HTTPException(status_code=400, detail="Set confirm=true to erase this data subject")
    counts: dict[str, int] = {}
    async with tenant_connection(tenant_id) as conn:
        found = await _locate(conn, tenant_id, request)
        if not found["contact_ids"]:
            raise HTTPException(status_code=404, detail="No contact matches that identifier")
        contact_ids, lead_ids, call_ids = found["contact_ids"], found["lead_ids"], found["call_ids"]
        phones = [r["phone_number"] for r in found["contacts"]]
        counts["calendar_events_not_deleted"] = await conn.fetchval(
            """
            SELECT count(*) FROM appointments WHERE tenant_id = $1
              AND lead_id = ANY($2::bigint[]) AND calendar_event_id IS NOT NULL
            """,
            tenant_id, lead_ids,
        )

        async def delete(name: str, sql: str, *args) -> None:
            counts[name] = await conn.fetchval(
                f"WITH d AS ({sql} RETURNING 1) SELECT count(*) FROM d", tenant_id, *args
            )

        await delete("conversation_turns", "DELETE FROM conversation_turns WHERE tenant_id = $1 AND call_id = ANY($2::text[])", call_ids)
        await delete("tool_invocations", "DELETE FROM tool_invocations WHERE tenant_id = $1 AND call_id = ANY($2::text[])", call_ids)
        await delete("compliance_events", "DELETE FROM compliance_events WHERE tenant_id = $1 AND call_id = ANY($2::text[])", call_ids)
        await delete(
            "call_analytics",
            "DELETE FROM call_analytics WHERE tenant_id = $1 AND (call_id = ANY($2::text[]) OR lead_id = ANY($3::bigint[]))",
            call_ids, lead_ids,
        )
        await delete("follow_ups", "DELETE FROM follow_ups WHERE tenant_id = $1 AND lead_id = ANY($2::bigint[])", lead_ids)
        await delete("appointments", "DELETE FROM appointments WHERE tenant_id = $1 AND lead_id = ANY($2::bigint[])", lead_ids)
        await delete(
            "interactions",
            "DELETE FROM interactions WHERE tenant_id = $1 AND (contact_id = ANY($2::bigint[]) OR lead_id = ANY($3::bigint[]) OR call_id = ANY($4::text[]))",
            contact_ids, lead_ids, call_ids,
        )
        await delete("leads", "DELETE FROM leads WHERE tenant_id = $1 AND id = ANY($2::bigint[])", lead_ids)

        # Opt-out suppression stubs (see module docstring).
        suppressed = [
            r["contact_id"] for r in await conn.fetch(
                """
                SELECT DISTINCT ON (contact_id) contact_id, granted FROM consent_records
                WHERE tenant_id = $1 AND contact_id = ANY($2::bigint[]) AND purpose = 'marketing'
                ORDER BY contact_id, captured_at DESC, id DESC
                """,
                tenant_id, contact_ids,
            ) if r["granted"] is False
        ]
        await delete(
            "consent_records",
            """DELETE FROM consent_records WHERE tenant_id = $1 AND contact_id = ANY($2::bigint[])
               AND NOT (contact_id = ANY($3::bigint[]) AND purpose = 'marketing')""",
            contact_ids, suppressed,
        )
        await delete(
            "contacts",
            "DELETE FROM contacts WHERE tenant_id = $1 AND id = ANY($2::bigint[]) AND NOT (id = ANY($3::bigint[]))",
            contact_ids, suppressed,
        )
        await conn.execute(
            "UPDATE contacts SET full_name = NULL, email = NULL WHERE tenant_id = $1 AND id = ANY($2::bigint[])",
            tenant_id, suppressed,
        )
        counts["contacts_kept_as_sms_suppression"] = len(suppressed)

        redis_keys = [f"caller_verify:number:{tenant_id}:{phone}" for phone in phones]
        for call_id in call_ids:
            redis_keys += [
                f"call_context:{call_id}",
                f"caller_verify:code:{tenant_id}:{call_id}",
                f"caller_verify:ok:{tenant_id}:{call_id}",
                f"caller_verify:sends:{tenant_id}:{call_id}",
            ]
        try:
            counts["redis_keys"] = await get_redis_client().delete(*redis_keys) if redis_keys else 0
        except RedisError as exc:
            # Roll the whole erasure back rather than leave live copies behind.
            raise HTTPException(status_code=503, detail="Live data store unavailable; nothing was erased") from exc

        await write_audit(
            conn, tenant_id, "privacy.subject_erased", principal.user_id, "contact",
            ",".join(str(i) for i in contact_ids),
            {"contact_ids": contact_ids, "deleted_counts": counts},
        )
    return {"tenant_id": tenant_id, "deleted_counts": counts}
