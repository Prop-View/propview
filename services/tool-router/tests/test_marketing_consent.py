"""record_marketing_consent against real Postgres with RLS, and its effect
on the follow-up scan's consent gate.

Run: python -m pytest tests/test_marketing_consent.py -v
"""

import json
import os
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.append(str(Path(__file__).resolve().parents[2] / "scheduling"))

from sms_policy import marketing_sms_allowed  # noqa: E402
from tools.record_marketing_consent import (  # noqa: E402
    CONSENT_WORDING_VERSION,
    RecordMarketingConsentArgs,
    record_marketing_consent,
)

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://propview_app:devpassword@localhost:5433/propview_dev")
PHONE = "+971501234567"


async def _tenant(market: str):
    tenant_id = f"test-consent-{uuid.uuid4().hex[:8]}"
    conn = await asyncpg.connect(DATABASE_URL)
    transaction = conn.transaction()
    await transaction.start()
    await conn.execute("SELECT set_config('app.tenant_id', $1, true)", tenant_id)
    await conn.execute(
        "INSERT INTO tenant_settings (tenant_id, agency_name, market) VALUES ($1, 'Gulf Homes', $2)", tenant_id, market
    )
    return conn, transaction, tenant_id


@pytest.mark.asyncio
async def test_yes_then_no_and_the_latest_answer_wins():
    conn, transaction, tenant_id = await _tenant("AE")
    try:
        result = await record_marketing_consent(
            conn, RecordMarketingConsentArgs(granted=True), tenant_id=tenant_id,
            caller_phone_number=PHONE, call_id="call-1",
        )
        assert result["granted"] is True
        contact_id = await conn.fetchval("SELECT id FROM contacts WHERE tenant_id = $1 AND phone_number = $2", tenant_id, PHONE)
        assert await marketing_sms_allowed(conn, tenant_id, contact_id) is True

        row = await conn.fetchrow("SELECT * FROM consent_records WHERE tenant_id = $1", tenant_id)
        assert (row["purpose"], row["capture_method"], row["call_id"]) == ("marketing", "verbal", "call-1")
        evidence = json.loads(row["evidence"])
        assert evidence["wording_version"] == CONSENT_WORDING_VERSION
        assert "Gulf Homes" in evidence["question"]

        await record_marketing_consent(
            conn, RecordMarketingConsentArgs(granted=False), tenant_id=tenant_id,
            caller_phone_number=PHONE, lead_id=result["lead_id"], call_id="call-2",
        )
        assert await marketing_sms_allowed(conn, tenant_id, contact_id) is False
    finally:
        await transaction.rollback()
        await conn.close()


@pytest.mark.asyncio
async def test_refused_outside_the_uae_market():
    conn, transaction, tenant_id = await _tenant("US")
    try:
        with pytest.raises(ValueError):
            await record_marketing_consent(
                conn, RecordMarketingConsentArgs(granted=True), tenant_id=tenant_id, caller_phone_number=PHONE
            )
        assert await conn.fetchval("SELECT count(*) FROM consent_records WHERE tenant_id = $1", tenant_id) == 0
    finally:
        await transaction.rollback()
        await conn.close()


def test_granted_must_be_given_explicitly():
    with pytest.raises(ValidationError):
        RecordMarketingConsentArgs()
    with pytest.raises(ValidationError):
        RecordMarketingConsentArgs(granted=True, tenant_id="other")
