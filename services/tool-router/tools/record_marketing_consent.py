"""record_marketing_consent: the caller's spoken yes or no to follow-up
messages about properties (UAE launch, 2026-12-20).

Why it exists: a nurture message is marketing, and the follow-up scan
sends one only to a contact whose latest `marketing` consent row is
granted (../../scheduling/sms_policy.py). Nothing created such a row, so
nurture reached nobody. Meta's WhatsApp opt-in policy allows opt-in
collected on a phone call as long as it names the business; UAE Cabinet
Resolution 56/2024 (secondary sources, docs/uae/UAE_LAUNCH.md) asks for
consent before marketing contact.

UAE agencies only. US marketing texts sent by an automated system need
*written* consent under the TCPA, which a spoken yes is not, so the tool
refuses for any other market rather than create a row the US nurture
pass would treat as permission.

The evidence stored is what the agent was told to ask (a fixed, versioned
question, not the model's own wording), the channel, the agency name it
named, and the call id; the call's transcript holds what was actually
said.
"""

from __future__ import annotations

import json
from typing import Literal

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from tools._lead_context import ensure_contact_and_lead

# Bump when the question in prompts/system_prompt.py (_AE_MARKET_SECTION)
# changes, so each row says which wording the caller answered.
CONSENT_WORDING_VERSION = "ae-marketing-2026-12-20"
CONSENT_QUESTION = (
    "May {agency} send you messages on WhatsApp or by text about properties that match "
    "what you're looking for? You can ask us to stop at any time."
)


class RecordMarketingConsentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    granted: bool = Field(
        ...,
        description="true only if the caller clearly said yes to the consent question; "
        "false if they said no or anything unclear.",
    )


async def record_marketing_consent(
    connection: asyncpg.Connection,
    args: RecordMarketingConsentArgs,
    *,
    tenant_id: str,
    caller_phone_number: str | None = None,
    lead_id: int | None = None,
    call_id: str | None = None,
) -> dict:
    if not caller_phone_number:
        raise ValueError("caller_phone_number is required to identify the contact")
    settings = await connection.fetchrow(
        "SELECT market, agency_name FROM tenant_settings WHERE tenant_id = $1", tenant_id
    )
    if settings is None or settings["market"] != "AE":
        raise ValueError("marketing consent by phone is only recorded for UAE agencies")

    contact_id, lead_id = await ensure_contact_and_lead(connection, tenant_id, caller_phone_number, lead_id)
    agency = settings["agency_name"] or "the agency"
    await connection.execute(
        """
        INSERT INTO consent_records (tenant_id, contact_id, call_id, purpose, granted, capture_method, evidence)
        VALUES ($1, $2, $3, 'marketing', $4, 'verbal', $5::jsonb)
        """,
        tenant_id,
        contact_id,
        call_id,
        args.granted,
        json.dumps({
            "wording_version": CONSENT_WORDING_VERSION,
            "question": CONSENT_QUESTION.format(agency=agency),
            "channels": ["whatsapp", "sms"],
            "source": "record_marketing_consent",
        }, ensure_ascii=False),
    )
    return {"recorded": True, "granted": args.granted, "lead_id": lead_id}
