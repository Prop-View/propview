"""PV-CONS-01 (sending side): when an outbound SMS may be sent at all.

**NEEDS LEGAL REVIEW (TCPA / CTIA).** This encodes an engineering reading
of the rules, not legal advice. Two decisions here change who receives
texts and should be confirmed by counsel before production:

1. **Marketing (nurture) texts need affirmative consent.** A contact's
   latest `consent_records` row (migration 015) with `purpose='marketing'`
   decides: only `granted = true` allows a nurture SMS. No row means *no*
   nurture SMS. Nothing in the call flow captures marketing consent yet,
   so from 2026-12-11 the nurture pass sends to nobody until consent
   capture exists. That is deliberate: the previous behaviour (nurture
   everyone who called and didn't book) has no consent basis.

2. **Transactional texts** -- booking confirmations and the no-show
   re-contact -- relate to something the caller themselves asked for, and
   are sent without a consent row. They are blocked only when the
   contact's latest marketing row is `granted = false`, which is how an
   opt-out (STOP) is recorded under the current schema. Limitation: the
   schema cannot tell "declined marketing, still wants confirmations" from
   "STOP everything", so a declined-marketing contact also stops getting
   confirmations. That is the conservative side of the ambiguity; a
   dedicated purpose (e.g. `sms_opt_out`) would separate them. Whether a
   no-show re-contact ("still interested? call us to rebook") is really
   transactional rather than marketing is itself a legal question.

**Quiet hours.** Follow-up texts (no-show, nurture) go out only between
08:00 and 21:00 in the recipient's local time. We hold no per-contact time
zone (contacts has no such column, and area codes are not a reliable
location under number portability), so the tenant's own
`tenant_settings.time_zone` stands in for the recipient's: the agency
serves a local market. A text outside the window is *deferred*, not
dropped -- the follow-up scan writes no ledger row, so the next run inside
the window sends it. Booking confirmations and verification codes are sent
during or straight after the caller's own call and are not subject to the
window.

STOP/HELP webhook handling (writing the opt-out row) is the Admin API's
side of PV-CONS-01 and is not in this module.
"""

from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

import asyncpg

QUIET_HOURS_END = time(8, 0)  # sending allowed from 08:00 ...
QUIET_HOURS_START = time(21, 0)  # ... until 21:00, recipient local time


def within_sending_hours(now: datetime, time_zone: str) -> bool:
    """True when `now`, in `time_zone`, is inside 08:00-21:00 local."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(ZoneInfo(time_zone)).time()
    return QUIET_HOURS_END <= local < QUIET_HOURS_START


async def latest_marketing_consent(connection: asyncpg.Connection, tenant_id: str, contact_id: int) -> bool | None:
    """The contact's most recent marketing decision: True, False, or None
    (never recorded). Runs on a tenant_connection, so RLS scopes it too."""
    return await connection.fetchval(
        """
        SELECT granted FROM consent_records
        WHERE tenant_id = $1 AND contact_id = $2 AND purpose = 'marketing'
        ORDER BY captured_at DESC, id DESC
        LIMIT 1
        """,
        tenant_id,
        contact_id,
    )


async def marketing_sms_allowed(connection: asyncpg.Connection, tenant_id: str, contact_id: int) -> bool:
    return await latest_marketing_consent(connection, tenant_id, contact_id) is True


async def transactional_sms_allowed(connection: asyncpg.Connection, tenant_id: str, contact_id: int) -> bool:
    return await latest_marketing_consent(connection, tenant_id, contact_id) is not False


# UAE (market AE): Cabinet Resolution 56/2024 limits marketing contact to
# 09:00-18:00 and covers marketing SMS and messages "through social media
# applications". Read from secondary sources only -- the official text was
# not retrievable on 2026-12-20; see docs/uae/UAE_LAUNCH.md. The nurture
# message is marketing; a booking confirmation and the no-show re-contact
# are treated as service messages and keep the general window above.
AE_MARKETING_START = time(9, 0)
AE_MARKETING_END = time(18, 0)


def within_marketing_hours(now: datetime, time_zone: str, market: str = "US") -> bool:
    """The window for a marketing (nurture) message in `market`."""
    if market != "AE":
        return within_sending_hours(now, time_zone)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(ZoneInfo(time_zone)).time()
    return AE_MARKETING_START <= local < AE_MARKETING_END
