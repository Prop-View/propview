#!/usr/bin/env bash
# Wires the Twilio DID (PROP-101) to LiveKit rooms via the LiveKit CLI.
# Run once, after livekit-server and livekit-sip are up.
#
# Requires: `lk` CLI (https://github.com/livekit/livekit-cli), python3,
# LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET env vars set.
#
# PV-TEL-01 / PV-TEL-02 (2026-12-11):
#   * The trunk file must carry a non-empty `allowed_addresses` (provider
#     signaling CIDRs) and `media_encryption: SIP_MEDIA_ENCRYPT_REQUIRE`.
#     This script refuses to create a trunk that accepts SIP from anywhere
#     unless digest credentials are supplied instead.
#   * Optional SIP digest credentials come ONLY from the environment
#     (SIP_AUTH_USERNAME / SIP_AUTH_PASSWORD, e.g. pulled from Secret Manager
#     secret `sip-trunk-auth-password`). They are merged into a temporary
#     0600 copy of the request file that is deleted on exit -- never written
#     to the committed JSON and never passed on argv (visible in `ps`).
#   * Do NOT set SIP_AUTH_* for the Twilio Elastic SIP Trunking path:
#     Twilio does not answer digest challenges on origination, so every
#     inbound call would fail with 401/407. For Twilio the controls are the
#     IP allowlist + DID match + TLS/SRTP. See infra/livekit/README.md.
#
# Override the trunk file with SIP_INBOUND_TRUNK_FILE (e.g. the local
# softphone variant local-inbound-trunk.json).

set -euo pipefail

: "${LIVEKIT_URL:?Set LIVEKIT_URL, e.g. wss://<livekit-domain>}"
: "${LIVEKIT_API_KEY:?Set LIVEKIT_API_KEY (must match livekit.yaml)}"
: "${LIVEKIT_API_SECRET:?Set LIVEKIT_API_SECRET (must match livekit.yaml)}"

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
trunk_file="${SIP_INBOUND_TRUNK_FILE:-$script_dir/inbound-trunk.json}"

if [ -n "${SIP_AUTH_USERNAME:-}" ] && [ -z "${SIP_AUTH_PASSWORD:-}" ]; then
  echo "SIP_AUTH_USERNAME is set but SIP_AUTH_PASSWORD is not -- set both or neither." >&2
  exit 1
fi
if [ -z "${SIP_AUTH_USERNAME:-}" ] && [ -n "${SIP_AUTH_PASSWORD:-}" ]; then
  echo "SIP_AUTH_PASSWORD is set but SIP_AUTH_USERNAME is not -- set both or neither." >&2
  exit 1
fi

umask 077
rendered="$(mktemp "${TMPDIR:-/tmp}/propview-inbound-trunk.XXXXXX")"
trap 'rm -f "$rendered"' EXIT

# Validate the request file and (optionally) merge digest credentials from
# the environment. Credentials are read from os.environ inside python, so
# they never appear on any command line.
python3 - "$trunk_file" "$rendered" <<'PY'
import ipaddress
import json
import os
import sys

source, target = sys.argv[1], sys.argv[2]
with open(source, encoding="utf-8") as handle:
    request = json.load(handle)
trunk = request["trunk"]

for forbidden in ("auth_username", "auth_password"):
    if trunk.get(forbidden):
        sys.exit(f"{source}: '{forbidden}' must not be committed in the trunk file; supply SIP_AUTH_* via the environment.")

addresses = trunk.get("allowed_addresses") or []
for entry in addresses:
    network = ipaddress.ip_network(entry, strict=False)
    if network.prefixlen == 0:
        sys.exit(f"{source}: allowed_addresses entry {entry!r} opens the trunk to every address.")

username = os.environ.get("SIP_AUTH_USERNAME", "")
password = os.environ.get("SIP_AUTH_PASSWORD", "")
if not addresses and not (username and password):
    sys.exit(
        f"{source}: refusing to create a trunk with empty allowed_addresses and no digest "
        "credentials -- it would accept SIP INVITEs from any source (toll fraud / cost abuse)."
    )
if username and password:
    trunk["auth_username"] = username
    trunk["auth_password"] = password

with open(target, "w", encoding="utf-8") as handle:
    json.dump(request, handle)
PY

echo "Creating inbound SIP trunk from $(basename "$trunk_file")..."
lk sip inbound create "$rendered"

echo "Creating dispatch rule (one room per call, prefix 'call-')..."
lk sip dispatch create "$script_dir/dispatch-rule.json"

echo "Done. Inbound calls to the trunk's DID now land in a LiveKit room named call-<id>."
echo "Point the Twilio origination URI at this SIP host with ';transport=tls' (port 5061)."
