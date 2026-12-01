# PROP-101: SIP Trunk & DID Provisioning

Provisions the Twilio Elastic SIP Trunk and inbound phone number that Sprint 1's
voice loop depends on.

## Setup

```bash
cd infra/telephony/provisioning
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# fill in TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN from the Twilio console,
# and pick a NUMBER_AREA_CODE
python provision_sip_trunk.py
```

## What it does

1. Buys a voice-enabled local DID in the configured area code.
2. Creates an Elastic SIP Trunk (`TWILIO_TRUNK_FRIENDLY_NAME`).
3. Points the trunk's Origination URL at `LIVEKIT_SIP_ORIGINATION_URI` — the
   LiveKit SIP gateway that PROP-102 stands up. If PROP-102 isn't done yet,
   leave it as the placeholder; re-run (or set it via the Twilio console)
   once the gateway has a real address.
4. Attaches the purchased number to the trunk.

## Definition of Done (from Sprint Plan)

- [ ] Twilio (or Telnyx) SIP trunk exists with a real DID attached.
- [ ] Trunk SID + phone number recorded for PROP-102 to consume.
- [ ] Once PROP-102 is live, a test inbound call to the DID reaches the
      LiveKit SIP gateway.

## Pre-funding verification (2026-10-14)

Before running `provision_sip_trunk.py` against a real (but not yet
funded) Twilio trial account, three read-only checks confirmed what's
safe to do now vs. what needs funding first:

- **Account auth**: credentials are valid — `client.api.accounts(sid).fetch()`
  returned `status='active'`, `type='Trial'`.
- **Elastic SIP Trunking is hard-blocked on a trial account** —
  `client.trunking.v1.trunks.list()` returned a real Twilio 401
  (`code=20003`, "This feature is not available on a Trial account.
  Please upgrade your account to gain access."). This is a genuine
  Twilio account-tier restriction, not a bug or a credentials problem —
  `provision_sip_trunk.py` cannot succeed past step 1 until the account
  is funded, no matter how the script is invoked.
- **The default `TWILIO_NUMBER_AREA_CODE=512` currently has zero
  available local numbers in Twilio's inventory** —
  `available_phone_numbers("US").local.list(area_code="512", ...)`
  returns 0 results, with and without `voice_enabled`. This is
  independent of the trial restriction: an unfiltered US local search
  (no area code) returns real numbers fine, so the search API itself
  works — 512 specifically is depleted in Twilio's current stock (a
  known real-world quirk of that area code; Austin's actual overlay
  code `737` is the practical substitute). Re-check at purchase time —
  pick `737`, or drop the area-code filter, if `512` is still empty.

Buying the number (`incoming_phone_numbers.create()`) was deliberately
**not** attempted here, even though trial accounts can typically claim
one free number — doing so before the trunk-creation step is unblocked
would risk the exact orphaned-number failure mode `provision_sip_trunk.py`
already warns about (a purchased, billed number with no trunk able to
attach to it on a trial account). Wait for funding, then run the full
script in one pass.

## Provisioned 2026-12-01 (first real Twilio DID)

Trust Hub KYC approved, so `provision_sip_trunk.py` ran for real against a
funded account (`type: Full`, $21.15 balance beforehand). Results:

| Thing | Value |
|---|---|
| DID | `+1 737 234 9908` (Austin) |
| Phone number SID | `PN2eae31d2e02cb1c836e311280cb4bf75` |
| Twilio SIP trunk | `TKb9e9366f93e3e99d66b0d04de9984cd9` (`propview-voice-agent`) |
| Origination URL | `sip:5wc19gnlaiu.sip.livekit.cloud;transport=tcp` |
| LiveKit inbound trunk | `ST_Pb6iJp9Gr4h7` (`twilio-propview-trunk`) |
| LiveKit dispatch rule | `SDR_NRodiwGcDJPw`, now scoped to both `PN_PPN_Fj5zcEpctvTx` and `ST_Pb6iJp9Gr4h7` |

737 rather than 512: **512, 214 and 972 all had zero available inventory**
at purchase time — not an SMS-filter artifact, zero voice-capable numbers
at all. Only 737 (Austin overlay) and 469 (Dallas overlay) had stock, and
Austin metro is the larger share of seeded inventory (143 of 271
properties vs 128). Toll-free was rejected deliberately: 855/877 numbers
are frequently unreachable from international carriers, and the number
has to be dialable from outside the US for testing.

### Two gotchas from this run

**`LIVEKIT_SIP_ORIGINATION_URI` must be quoted if `.env` is ever
`source`d.** The value contains `;transport=tcp`, and `;` is a command
separator in sh — sourcing it unquoted assigns only
`sip:...sip.livekit.cloud` and silently drops the transport parameter,
leaving Twilio to default to UDP. That happened on this run and was
repaired through the API afterwards. `provision_sip_trunk.py` itself reads
the value via `os.environ` and is fine; the hazard is purely in how the
file gets loaded. Keep the quotes.

**`infra/livekit/inbound-trunk.json` carries no `auth_username` /
`auth_password`.** The placeholders that used to be there were for the
TwiML Bin path. Twilio Elastic SIP Trunking does **not** authenticate on
*origination* (Twilio -> LiveKit) — LiveKit matches the inbound trunk on
the dialed number instead. Setting credentials here would make LiveKit
challenge a call Twilio never answers, failing every inbound call with a
401.

### Known hardening gap

`allowed_addresses` is empty, so the inbound trunk accepts SIP for this
number from any source that can reach the LiveKit SIP host. Restricting
it to Twilio's published origination IP ranges is the right production
move; left open for the first test calls.

### Not covered by this number

It cannot also be the human-transfer target. `PUT /admin/tenants/{id}/settings`
rejects a `broker_transfer_number` that resolves to an active tenant DID,
because transferring a caller into the agent's own inbound number drops
them back into the AI. Human handoff needs a second line — and if that
line unconditionally forwards to this DID, it loops anyway.
