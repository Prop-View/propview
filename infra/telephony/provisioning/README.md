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

### Hardening gap — APPLIED to the live resources 2026-12-15

`allowed_addresses` was empty, so the inbound trunk accepted SIP for this
number from any source that can reach the LiveKit SIP host.
`infra/livekit/inbound-trunk.json` now lists Twilio's published signaling
ranges and requires SRTP (PV-TEL-01/02), and this script now creates
trunks with Secure Trunking on and refuses any origination URI without
`;transport=tls`.

**Applied on 2026-12-15** (CLAUDE.md §38). Live state now:

| Resource | Setting |
|---|---|
| Twilio trunk `TKb9e9366f93e3e99d66b0d04de9984cd9` | `secure=True` |
| Twilio origination URL | `sip:5wc19gnlaiu.sip.livekit.cloud;transport=tls` |
| LiveKit trunk `ST_Pb6iJp9Gr4h7` | `Encryption=REQUIRE`, Twilio's 8 CIDRs allowlisted |

The trunk was updated **in place**, so dispatch rule `SDR_NRodiwGcDJPw`
still points at `ST_Pb6iJp9Gr4h7` — a delete+recreate would have changed
the trunk ID and silently orphaned the rule. **Not yet exercised by a real
inbound call**; if a softphone call now fails to connect at all, suspect
this first.

One CLI shape trap when re-applying: `lk sip inbound create` takes
`{"trunk": {...}}`, but `lk sip inbound update` takes the trunk fields
**bare** at the top level (`proto: unknown field "trunk"` otherwise).
`--media-enc` is available as a flag; `allowed_addresses` is not and needs
the JSON.

The original procedure, kept for a fresh environment — do it in one window:

1. update the LiveKit Cloud inbound trunk to the new `allowed_addresses` +
   `SIP_MEDIA_ENCRYPT_REQUIRE` (and ask LiveKit support to enable
   `allowed_addresses` enforcement for the project);
2. set `LIVEKIT_SIP_ORIGINATION_URI="sip:<livekit sip host>;transport=tls"`
   (quoted) and run `python provision_sip_trunk.py --harden-trunk <TRUNK_SID>`
   — it sets `secure=True` on the trunk and rewrites every origination URL;
   it buys nothing;
3. place a test call. Once Secure Trunking is on, Twilio rejects any
   non-encrypted call on this trunk, so if step 1 was skipped calls fail.

The softphone test path below uses a Twilio SIP **Domain**, not this
trunk; nothing here changes it.

Verified 2026-12-11: `infra/livekit/tests/test_trunk_config.py` exercises
`require_tls_origination_uri` (TLS accepted; `udp`, `tcp`, no transport,
and `sips:` rejected) with `load_dotenv` stubbed so no real credentials
load. `trunks.create(secure=...)`, `trunks(sid).update(secure=...)` and
`origination_urls(sid).update(sip_url=...)` were checked against the
installed `twilio` 9.14.0 SDK. Not run against the real account.

### Not covered by this number

It cannot also be the human-transfer target. `PUT /admin/tenants/{id}/settings`
rejects a `broker_transfer_number` that resolves to an active tenant DID,
because transferring a caller into the agent's own inbound number drops
them back into the AI. Human handoff needs a second line — and if that
line unconditionally forwards to this DID, it loops anyway.

## Dialing the DID from outside the US (softphone test path)

Set up 2026-12-01, because the DID has to be testable from India without
international carrier charges.

A SIP softphone registers to a **Twilio SIP Domain** over the internet and
places a call that Twilio originates from its own US infrastructure. The
call then reaches the DID exactly like any PSTN call would, so this
exercises the real path — Twilio origination -> LiveKit inbound trunk ->
dispatch rule -> worker — not a shortcut around it.

```
Zoiper (Android, anywhere)
   │  SIP REGISTER + INVITE over the internet
   ▼
propview-dev-<suffix>.sip.twilio.com        (Twilio SIP Domain)
   │  voice_url returns <Dial callerId="+1737…">+1737…</Dial>
   ▼
Twilio PSTN  ──►  +1 737 234 9908  ──►  Elastic SIP Trunk origination
                                            │
                                            ▼
                                   LiveKit ST_Pb6iJp9Gr4h7
                                            │
                                   SDR_NRodiwGcDJPw -> propview-agent
```

### What exists

| Resource | Where |
|---|---|
| SIP Domain + SID | `TWILIO_SIP_DOMAIN` / `TWILIO_SIP_DOMAIN_SID` in this directory's `.env` |
| Credential list | `TWILIO_SIP_CREDENTIAL_LIST_SID` |
| Softphone login | `TWILIO_SIP_USERNAME` / `TWILIO_SIP_PASSWORD` |

All of it was created through the REST API — `client.sip.credential_lists`,
`client.sip.domains`, and the two credential-list mappings
(`auth.calls` **and** `auth.registrations`). Both mappings are required:
the first authenticates outbound calls, the second authenticates REGISTER.
A domain with only the calls mapping accepts no softphone registration.

### Two non-obvious choices

**The TwiML is served by `twimlets.com/echo`, not a TwiML Bin.** TwiML Bins
are a Console feature with no public REST API, so using one would have made
this a manual step. `twimlets.com` is Twilio's own long-standing echo
service: you pass URL-encoded TwiML in the query string and it returns it
verbatim. Verified responding before use. If it ever goes away, replace
`voice_url` with a TwiML Bin or a Twilio Function returning the same
`<Dial>`.

**`callerId` is the DID itself.** Dialing PSTN from a SIP domain requires a
caller ID that is a Twilio number on the account or a verified number, and
this account owns exactly one number. The consequence is cosmetic but
confusing if unexpected: the agent sees the call as coming *from* its own
number, so captured lead phone numbers during softphone tests are not real
caller IDs. Verifying a personal number as a Twilio caller ID would fix
that if a test ever needs a realistic `from`.

Because the TwiML is static, **whatever digits the softphone dials, the call
lands on the DID.** Dial the real number anyway so the test matches what a
caller would do.

### Onboarding a second tester: what "Not found" on all four transports means

A second tester given the same credentials hit Zoiper's "choose between the
following configurations" screen with **Not found** against all four rows
(SIP TLS, SIP TCP, SIP UDP, IAX UDP) while the first tester's phone, same
credentials, was working minutes earlier.

**Only one of those four rows is an expected no-op**: Twilio does not speak
IAX at all, so **IAX UDP** is never found, by design. The three SIP rows are
all real signal.

**`secure = False` does NOT mean TLS is unavailable** -- an earlier revision
of this section claimed it did, and that was wrong. On a Twilio SIP Domain
`secure` controls whether TLS is *enforced*; with it false, plaintext is
*also* accepted, but TLS is still offered. Verified directly 2026-12-05: TCP
connects succeed on **both** 5060 and 5061, and 5061 completes a full TLS 1.2
handshake presenting a valid `CN=*.pstn.twilio.com` DigiCert certificate.
The working phone registers over TLS, which is what this repo's own setup
instructions tell a tester to pick (TLS first, TCP as fallback, never UDP).

**Verified on the Twilio side 2026-12-05, nothing there restricts a second
device:**

| Checked | Result |
|---|---|
| `sip_registration` | `True` |
| `auth.registrations` credential-list mapping | present (`propview-softphone`) |
| `auth.calls` credential-list mapping | present (same list) |
| IP ACL mappings on the domain | **none** |
| IP ACLs anywhere on the account | **none** |
| DNS `A` for the domain | 4 Twilio edge IPs (`54.172.60.0-3`) |
| TCP 5060 (plaintext SIP) | reachable |
| TCP 5061 + TLS handshake | reachable, TLS 1.2, valid cert |

So there is no IP allow-list to add anyone to, and every transport the
instructions name is live and answering. **A wrong password cannot produce
"Not found"** either: Twilio's edge answers the probe before authenticating,
so bad credentials show as found-then-rejected, not not-found. That leaves
the tester's own device or network as the cause, not this account's
configuration.

**RESOLVED 2026-12-05: it was the tester's WiFi network.** He retried on a
different network and registered first time, same credentials, same
hostname, unchanged.

**That result corrects a heuristic stated here earlier.** The reasoning was
that a network blocking SIP usually blocks plaintext 5060 while TLS on 5061
slips through, being indistinguishable from ordinary HTTPS-shaped traffic --
so uniform failure across all three transports supposedly pointed at the
hostname never resolving. **That inference was wrong.** A restrictive WiFi
network (captive-portal guest WiFi, an office firewall, consumer routers
with SIP ALG misbehaving) can and did block TLS on 5061 as well. Do not
treat "TLS failed too" as evidence against a network block.

So when a second device fails with everything green on the Twilio side,
**try a different network first** -- it is both the most likely cause and
the cheapest thing to test. Only chase the hostname afterwards.

Remaining causes, in likelihood order:

1. **The hostname was mistyped or mangled in transit.** One wrong
   character means DNS never resolves and *every* row reads Not found --
   which is exactly the uniform pattern observed, and the only cause that
   explains TLS failing on the tester's phone while working on another.
   Zoiper's first screen takes `username@host` as one combined field, so
   the long `propview-dev-64fba3` is easy to corrupt. Watch for a trailing
   space (pasting into a mobile field adds one invisibly), a `sip:` prefix,
   a dropped `-64fba3`, or `l`/`1`/`O`/`0` confusion.
   **Zero-install discriminating test**: have the tester open
   `https://<the hostname>` in their phone browser. "Server DNS address
   could not be found" (`ERR_NAME_NOT_RESOLVED`) means the hostname is
   wrong or their DNS is filtered. Any *connection* error instead
   (refused/timed out) proves DNS is fine and the name is right, which
   moves the cause to SIP filtering.
2. **The tester's network is blocking SIP wholesale** -- the actual cause
   on 2026-12-05. Seen on guest/office WiFi and some mobile data, and it
   can take out all three transports including TLS. **Discriminating test:
   retry on a different network.** If one works and another does not, no
   configuration change on our side will fix the broken one.
3. **Zoiper's auto-detect probe is unreliable behind CGNAT**, which most
   mobile networks use. It can report Not found on a transport that works
   fine once configured by hand. **Skip the wizard** and add the account
   manually, transport set explicitly to **TLS** (TCP as fallback).

**Do not "fix" this by setting `secure = True` on the domain.** TLS already
works without it; all that flag adds is *enforcement*, which would break the
plaintext TCP and UDP paths that are currently available as fallbacks. It
buys nothing here and removes options.

**One credential is currently shared** (`propview-tester` is the only entry
in the credential list). Twilio permits several simultaneous registrations
per credential, so this does not block a second tester -- but per-tester
credentials are better hygiene and make it possible to tell who placed
which call. Add one with:

```bash
# from this directory, with .env loaded
python -c "
import os; from dotenv import load_dotenv; from twilio.rest import Client
load_dotenv()
c = Client(os.environ['TWILIO_ACCOUNT_SID'], os.environ['TWILIO_AUTH_TOKEN'])
cred = c.sip.credential_lists(os.environ['TWILIO_SIP_CREDENTIAL_LIST_SID']).credentials.create(
    username='propview-tester2', password='<a-strong-password>')
print(cred.sid, cred.username)"
```

Password rules are Twilio's: at least 12 characters, with upper, lower and
a digit.

### Costs

Roughly $0.014/min outbound plus $0.0085/min inbound — about **$0.023/min**,
billed on both legs because the call leaves and re-enters Twilio. A
ten-minute test session is a few cents.
