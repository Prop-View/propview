# PROP-102: LiveKit Media Server + SIP Gateway

Deploys the LiveKit WebRTC media server and SIP bridge that terminate the
Twilio trunk from PROP-101, and wires inbound calls into LiveKit rooms.
Also deploys Caddy (PROP-108) for TLS termination on the signaling
WebSocket — see "TLS (PROP-108)" below.

## Prerequisites

- A cloud VM (Linux) with a public, static IP.
- Inbound firewall rules open for:
  - `7880/tcp` — LiveKit signaling (WebRTC) — stays open for the plain `ws://` fallback described below, even once Caddy is deployed
  - `7881/tcp` — LiveKit TCP fallback
  - `50000-60000/udp` — LiveKit RTC media
  - `5061/tcp` — SIP signaling over TLS, **only** from the provider's signaling CIDRs (PV-TEL-02; plaintext `5060` is no longer opened)
  - `10000-20000/udp` — SIP (S)RTP media, **only** from the provider's media CIDRs (Twilio: `168.86.128.0/18`)
  - `80/tcp`, `443/tcp` — Caddy: ACME HTTP-01 challenge + `wss://` (PROP-108)
- A domain name with a DNS A record pointing at the VM's static IP (for PROP-108's TLS cert — optional; skip it and `wss://` just isn't available, everything else still works over `ws://`).
- Docker + Docker Compose installed on the VM.
- [LiveKit CLI (`lk`)](https://github.com/livekit/livekit-cli) installed locally or on the VM.

## Setup

```bash
cd infra/livekit
cp livekit.yaml.example livekit.yaml
cp sip-config.yaml.example sip-config.yaml
cp .env.example .env   # fill in LIVEKIT_DOMAIN once you have one -- see "TLS" below
```

Edit both `.yaml` files:
- Pick an `api_key` / `api_secret` pair (any random secret 32+ chars), same value in both files.
- Set `use_external_ip` targets to the VM's public IP (already `true` by default; LiveKit auto-detects it).

```bash
docker compose up -d
```

## TLS (PROP-108)

LiveKit's WebRTC media transport is already encrypted by default
(DTLS-SRTP — inherent to the protocol, nothing to configure). What's
*not* encrypted without this: the signaling WebSocket itself, served
plain (`ws://`) on `:7880`. `./Caddyfile` + the `caddy` service in
`docker-compose.yml` terminate real TLS in front of it — automatic
Let's Encrypt cert + renewal, `reverse_proxy` handles the WebSocket
upgrade transparently, no extra config needed.

This needs a real domain name with DNS pointing at the VM — the one
piece that can't be built or tested without an actual deployed VM (same
category of gap as PROP-101/102 themselves). Once `LIVEKIT_DOMAIN` is
set in `.env` and DNS resolves, `docker compose up -d` picks it up and
`wss://<your-domain>` replaces `ws://<vm-ip>:7880` everywhere (`main.py`'s
`LIVEKIT_URL`, `setup_sip_routing.sh`'s `LIVEKIT_URL`, etc. — the
`livekit` SDK/CLI accept either scheme transparently). Without a domain,
skip the `caddy` service (or leave `LIVEKIT_DOMAIN` unset and just don't
start it) and everything still works over plain `ws://`, exactly as it
did before PROP-108.

**Verification status:** `docker compose config` (with a placeholder
`LIVEKIT_DOMAIN`) resolves cleanly — the compose wiring itself is
correct. Not verified against a running Caddy binary or a real cert in
this environment (no Docker daemon available here, and no real domain to
request a Let's Encrypt cert for anyway) — that needs the actual
deployed VM, same gap as the rest of PROP-101/102.

## SIP trunk security (PV-TEL-01 / PV-TEL-02, 2026-12-11)

`inbound-trunk.json` now:

- restricts `allowed_addresses` to Twilio's eight published Elastic SIP
  Trunking signaling gateways (`/30` each: Virginia, Oregon, Ireland,
  Frankfurt, Tokyo, Singapore, Sydney, São Paulo, from
  https://www.twilio.com/docs/sip-trunking/ip-addresses, read 2026-12-11).
  **Verify that list against Twilio before each production change**;
- sets `media_encryption: SIP_MEDIA_ENCRYPT_REQUIRE` (SRTP). This is the
  older top-level field, used because the pinned `livekit/sip:v1.8.0` /
  `livekit-server:v1.8.4` predate the newer `media.encryption` object;
  switch to `media.encryption` when upgrading;
- carries **no digest credentials**. Twilio Elastic SIP Trunking does not
  answer digest challenges on origination (Twilio's troubleshooting guide
  treats a 401/407 from your side as a misconfiguration), so digest auth on
  this trunk would fail every call. The Twilio leg is protected by IP
  allowlist + DID match + TLS/SRTP instead. For a provider that *does*
  support it, `setup_sip_routing.sh` merges `SIP_AUTH_USERNAME` /
  `SIP_AUTH_PASSWORD` from the environment (Secret Manager
  `sip-trunk-auth-password`) into a 0600 temp copy deleted on exit — never
  into git, never onto argv.

`setup_sip_routing.sh` refuses to create a trunk whose `allowed_addresses`
is empty or world-open unless digest credentials are supplied.

**LiveKit Cloud caveat (the trunk in use today is on LiveKit Cloud):**
LiveKit's API reference says `allowed_addresses` must be enabled for a
Cloud project by LiveKit support and **is not enforced until then**. Ask
support to enable it, then confirm with a test INVITE from a
non-allowlisted IP. The existing Cloud trunk was created before this change;
update it (console or `UpdateSIPInboundTrunk`) — re-running this script
creates a second trunk instead.

Self-hosted TLS: `sip-config.yaml.example` now has a `tls:` listener on
5061 (field names from `livekit/sip`'s `config.TLSConfig`), with the
certificate and key mounted read-only from `./tls/` (gitignored).

`local-inbound-trunk.json` (softphone testing) now allows RFC1918 sources
only, so it still works from the LAN but never from the internet; it keeps
media encryption off because common softphones lack SRTP.

Change order for the live trunk (calls fail while the two sides
disagree): switch the LiveKit trunk to required encryption + allowlist, then
immediately run `provision_sip_trunk.py --harden-trunk <TRUNK_SID>` with a
`;transport=tls` origination URI.

**Verified 2026-12-11**: `infra/livekit/tests/test_trunk_config.py`
(24 tests, no network) passes — trunk allowlist/encryption, no committed
credentials, `setup_sip_routing.sh` run against a fake `lk` (refuses an
open trunk, merges env credentials only into a deleted temp file),
origination-URI TLS validation, firewall/Terraform rules, and
`provision_vm.sh` failing closed. **Not verified**: a real INVITE from a
non-allowlisted IP being rejected, a TLS 5061 handshake, or SDP showing
`RTP/SAVP` — those need the deployed trunk.

Then wire the Twilio DID from PROP-101 to LiveKit rooms:

```bash

export LIVEKIT_URL=ws://<vm-public-ip>:7880
export LIVEKIT_API_KEY=<same as livekit.yaml>
export LIVEKIT_API_SECRET=<same as livekit.yaml>
./setup_sip_routing.sh
```

Finally, go back to PROP-101's `.env` and set:

```
LIVEKIT_SIP_ORIGINATION_URI="sip:<sip-hostname>:5061;transport=tls"
```

and re-run `provision_sip_trunk.py` (or update the trunk's Origination URL in
the Twilio console directly) so Twilio forwards inbound calls here.

## Agent dispatch (PROP-105 follow-up)

`dispatch-rule.json` now also carries a `roomConfig.agents` entry naming
`"propview-agent"` — this is what tells LiveKit to actually push a job to
`../../services/orchestrator/worker.py`'s running worker when this rule
creates a room, not just create an empty room nobody joins. The
`agentName` here **must match `worker.py`'s `AGENT_NAME` constant
exactly**, or real inbound calls will create a room with nobody dispatched
into it.

```json
"roomConfig": {
  "agents": [
    { "agentName": "propview-agent" }
  ]
}
```

One shared dispatch rule can serve multiple tenants. The worker resolves
the tenant from the inbound SIP participant's dialed-number attribute,
then looks up that number in the platform phone-number registry; it does
not trust dispatch metadata or fall back to a default tenant. Add each
tenant's E.164 DID through the platform endpoint documented in
`../../docs/AGENCY_ONBOARDING.md`.

**Not verified end-to-end against a real SIP call** — the earlier
explicit-dispatch smoke test verified worker dispatch mechanics but
provided tenant metadata, so it did not verify the Phase 2 dialed-number
lookup. `setup_sip_routing.sh` now uses the current documented positional
request-file commands: `lk sip inbound create <file>` and
`lk sip dispatch create <file>`. The `lk` executable is not installed in
this environment, so those commands and the request payloads have not
been exercised here; verify them against the installed CLI before
creating production SIP resources.

## Definition of Done (from Sprint Plan)

- [ ] `livekit-server` and `livekit-sip` running on the cloud VM.
- [ ] Inbound trunk + dispatch rule created (`setup_sip_routing.sh`).
- [ ] Twilio trunk's Origination URL points at this VM's SIP address.
- [ ] Test call to the Twilio DID creates a `call-*` room in LiveKit
      (verify via `lk room list`).
- [ ] PV-TEL-01: `allowed_addresses` enforced on the live trunk (LiveKit
      Cloud support enablement) and an INVITE from a non-Twilio IP rejected.
- [ ] PV-TEL-02: live call negotiates TLS on 5061 and SRTP (`RTP/SAVP`).
- [ ] PROP-108 (TLS on WebSockets/WebRTC): Caddy config built
      (`./Caddyfile`, wired into `docker-compose.yml`, firewall rule added
      in `../gcp/provision_vm.sh`) — not yet exercised against a real
      cert/domain, same "blocked on a real deployed VM" gap as the rest of
      this checklist. WebRTC media itself is already encrypted
      (DTLS-SRTP) regardless, per `../observability/SECURITY_AUDIT.md`.
