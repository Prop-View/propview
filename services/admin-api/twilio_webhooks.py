"""PV-TEL-03 / PV-CONS-01 (2026-12-11): signed Twilio inbound-SMS webhook.

POST /webhooks/twilio/sms is the Messaging webhook for every tenant SMS
sender number. Every request must carry a valid X-Twilio-Signature
(HMAC-SHA1 of the public URL + sorted form params, keyed with the Twilio
auth token -- validated with twilio's own RequestValidator). TLS terminates
upstream, so the URL Twilio signed is rebuilt from PUBLIC_BASE_URL rather
than from the Host/scheme this process sees. Unset TWILIO_AUTH_TOKEN or
PUBLIC_BASE_URL -> 500 (fail closed); missing/invalid signature -> 403.

Opt-out keywords (STOP, STOPALL, UNSUBSCRIBE, CANCEL, END, QUIT, plus
OPTOUT and REVOKE) append a consent_records row for the sending contact:
purpose='marketing', granted=false, capture_method='other',
evidence={"channel":"sms","keyword":...}. START/UNSTOP append granted=true.
HELP replies with help text. Contract relied on by the follow-up/SMS code:
**a contact's latest consent_records row with purpose='marketing' decides;
granted=false means no marketing/nurture SMS.**

The tenant is resolved from the To number through the existing registry
function (active tenants only); the contact from the From number under
tenant_connection(). A STOP from a number with no contact yet creates the
contact row, so the opt-out is already on file if that number later calls.

Note: with Twilio Advanced Opt-Out enabled, Twilio also replies to
STOP/HELP itself; this endpoint answers STOP/START with an empty <Response/>
so the caller never gets two confirmations, and HELP with our own text
(disable Twilio's HELP auto-reply, or ours is suppressed by Twilio).
"""

from __future__ import annotations

import json
import os
import re
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from twilio.request_validator import RequestValidator

from audit import write_audit
from db import get_pool, tenant_connection
from rate_limit import request_rate_limited

router = APIRouter()

OPT_OUT_KEYWORDS = frozenset({"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "END", "QUIT", "OPTOUT", "REVOKE"})
OPT_IN_KEYWORDS = frozenset({"START", "UNSTOP"})
HELP_KEYWORDS = frozenset({"HELP", "INFO"})
_E164 = re.compile(r"^\+[1-9][0-9]{1,14}$")
_EMPTY_TWIML = '<?xml version="1.0" encoding="UTF-8"?><Response/>'
WEBHOOK_PATH = "/webhooks/twilio/sms"


def _twiml(message: str | None = None) -> Response:
    body = _EMPTY_TWIML
    if message:
        body = (
            '<?xml version="1.0" encoding="UTF-8"?><Response><Message>'
            + escape(message)
            + "</Message></Response>"
        )
    return Response(content=body, media_type="application/xml")


def _public_url(request: Request) -> str:
    base = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if not base:
        raise HTTPException(status_code=500, detail="PUBLIC_BASE_URL is not configured")
    url = base + request.url.path
    if request.url.query:
        url += "?" + request.url.query
    return url


async def _validated_form(request: Request):
    auth_token = os.environ.get("TWILIO_AUTH_TOKEN")
    if not auth_token:
        raise HTTPException(status_code=500, detail="TWILIO_AUTH_TOKEN is not configured")
    url = _public_url(request)
    signature = request.headers.get("x-twilio-signature")
    form = await request.form()
    if not signature or not RequestValidator(auth_token).validate(url, form, signature):
        raise HTTPException(status_code=403, detail="Invalid Twilio signature")
    return form


def keyword_of(body: str | None) -> str | None:
    """Twilio's own matching: the whole message, trimmed, case-insensitive."""
    if not body:
        return None
    word = body.strip().upper()
    if word in OPT_OUT_KEYWORDS or word in OPT_IN_KEYWORDS or word in HELP_KEYWORDS:
        return word
    return None


def _help_text(agency_name: str | None) -> str:
    template = os.environ.get(
        "SMS_HELP_TEXT",
        "{agency}: appointment and follow-up texts. Reply STOP to opt out, START to opt back in. "
        "Msg & data rates may apply.",
    )
    return template.replace("{agency}", agency_name or "Propview")


@router.post(
    WEBHOOK_PATH,
    dependencies=[Depends(request_rate_limited(limit=600, budget="twilio-sms"))],
)
async def twilio_inbound_sms(request: Request):
    form = await _validated_form(request)
    keyword = keyword_of(form.get("Body"))
    from_number = (form.get("From") or "").strip()
    to_number = (form.get("To") or "").strip()
    if keyword is None or not _E164.fullmatch(from_number) or not _E164.fullmatch(to_number):
        return _twiml()

    pool = await get_pool()
    async with pool.acquire() as conn:
        tenant_id = await conn.fetchval("SELECT public.platform_resolve_tenant_by_phone($1)", to_number)
    if tenant_id is None:
        return _twiml()

    async with tenant_connection(tenant_id) as conn:
        if keyword in HELP_KEYWORDS:
            agency_name = await conn.fetchval(
                "SELECT agency_name FROM tenant_settings WHERE tenant_id = $1", tenant_id
            )
            return _twiml(_help_text(agency_name))

        contact_id = await conn.fetchval(
            """
            INSERT INTO contacts (tenant_id, phone_number)
            VALUES ($1, $2)
            ON CONFLICT (tenant_id, phone_number)
            DO UPDATE SET phone_number = EXCLUDED.phone_number
            RETURNING id
            """,
            tenant_id,
            from_number,
        )
        granted = keyword in OPT_IN_KEYWORDS
        evidence = {"channel": "sms", "keyword": keyword}
        message_sid = form.get("MessageSid")
        if message_sid and re.fullmatch(r"[A-Za-z0-9]{10,64}", message_sid):
            evidence["message_sid"] = message_sid
        await conn.execute(
            """
            INSERT INTO consent_records
                (tenant_id, contact_id, purpose, granted, capture_method, evidence)
            VALUES ($1, $2, 'marketing', $3, 'other', $4::jsonb)
            """,
            tenant_id,
            contact_id,
            granted,
            json.dumps(evidence),
        )
        await write_audit(
            conn, tenant_id, "consent.sms_opt_in" if granted else "consent.sms_opt_out",
            None, "contact", contact_id, evidence,
        )
    return _twiml()
