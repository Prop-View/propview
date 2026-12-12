#!/usr/bin/env bash
# PROP-102 infra: provisions the GCP Compute Engine VM that will run
# livekit-server + livekit-sip (see ../livekit/), with a static IP and
# the firewall rules LiveKit/SIP need.
#
# Prerequisites:
#   - gcloud SDK installed and authenticated: `gcloud auth login`
#   - A GCP project with billing enabled and the Compute Engine API on:
#       gcloud services enable compute.googleapis.com --project <id>
#
# Usage:
#   cp .env.example .env   # fill in GCP_PROJECT_ID at minimum
#   set -a; source .env; set +a
#   ./provision_vm.sh

set -euo pipefail

: "${GCP_PROJECT_ID:?Set GCP_PROJECT_ID (see .env.example)}"
GCP_ZONE="${GCP_ZONE:-us-central1-a}"
GCP_REGION="${GCP_REGION:-us-central1}"
VM_NAME="${VM_NAME:-propview-livekit-vm}"
MACHINE_TYPE="${MACHINE_TYPE:-e2-medium}"
IMAGE_FAMILY="${IMAGE_FAMILY:-ubuntu-2204-lts}"
IMAGE_PROJECT="${IMAGE_PROJECT:-ubuntu-os-cloud}"
IP_NAME="${VM_NAME}-ip"
FIREWALL_TAG="livekit-sip"
# PV-TEL-01 / PV-TEL-02 (2026-12-11): the SIP firewall rules are now
# fail-closed. Both range lists are REQUIRED (comma-separated IPv4 CIDRs);
# the script exits if either is unset or contains 0.0.0.0/0. Previously an
# unset SIP_SOURCE_RANGES created the rule with no --source-ranges, which
# gcloud treats as 0.0.0.0/0 -- the whole internet could send INVITEs.
#   SIP_SOURCE_RANGES        provider SIGNALING CIDRs -> tcp:5061 (SIP over TLS)
#   SIP_MEDIA_SOURCE_RANGES  provider MEDIA CIDRs     -> udp:10000-20000 (SRTP)
# For Twilio, use the published lists (verify before each deploy):
#   https://www.twilio.com/docs/sip-trunking/ip-addresses
# Plaintext SIP (udp/tcp 5060) is no longer opened. Set
# SIP_ALLOW_PLAINTEXT=1 only for a throwaway test VM.
# The Terraform stack (main.tf) owns the same rules for the livekit-sip tag;
# prefer it -- this script is kept for the original Phase 2 single-VM path.
SIP_SOURCE_RANGES="${SIP_SOURCE_RANGES:-}"
SIP_MEDIA_SOURCE_RANGES="${SIP_MEDIA_SOURCE_RANGES:-}"
SIP_ALLOW_PLAINTEXT="${SIP_ALLOW_PLAINTEXT:-0}"

validate_ranges() {
  local name="$1" value="$2"
  if [ -z "$value" ]; then
    echo "ERROR: $name is not set. Refusing to create a SIP firewall rule open to 0.0.0.0/0." >&2
    exit 1
  fi
  local cidr
  IFS=',' read -r -a cidrs <<<"$value"
  for cidr in "${cidrs[@]}"; do
    cidr="${cidr// /}"
    case "$cidr" in
      0.0.0.0/0|0.0.0.0|::/0|"")
        echo "ERROR: $name contains '$cidr' (world-open or empty entry)." >&2
        exit 1
        ;;
    esac
  done
}
validate_ranges SIP_SOURCE_RANGES "$SIP_SOURCE_RANGES"
validate_ranges SIP_MEDIA_SOURCE_RANGES "$SIP_MEDIA_SOURCE_RANGES"

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "Reserving static external IP ($IP_NAME)..."
gcloud compute addresses create "$IP_NAME" \
  --project "$GCP_PROJECT_ID" --region "$GCP_REGION" \
  || echo "  (already exists, reusing)"

STATIC_IP=$(gcloud compute addresses describe "$IP_NAME" \
  --project "$GCP_PROJECT_ID" --region "$GCP_REGION" --format="get(address)")
echo "Static IP: $STATIC_IP"

echo "Creating firewall rules for LiveKit + SIP..."
gcloud compute firewall-rules create "${FIREWALL_TAG}-tcp" \
  --project "$GCP_PROJECT_ID" \
  --allow tcp:7880,tcp:7881 \
  --target-tags "$FIREWALL_TAG" \
  --description "LiveKit signaling (PROP-102)" \
  || echo "  (already exists)"

gcloud compute firewall-rules create "${FIREWALL_TAG}-rtc-udp" \
  --project "$GCP_PROJECT_ID" \
  --allow udp:50000-60000 \
  --target-tags "$FIREWALL_TAG" \
  --description "LiveKit RTC media (PROP-102)" \
  || echo "  (already exists)"

gcloud compute firewall-rules create "${FIREWALL_TAG}-tls" \
  --project "$GCP_PROJECT_ID" \
  --allow tcp:80,tcp:443 \
  --target-tags "$FIREWALL_TAG" \
  --description "Caddy TLS termination for LiveKit signaling (PROP-108) -- 80 is ACME HTTP-01 challenge + redirect, 443 is wss://" \
  || echo "  (already exists)"

gcloud compute firewall-rules create "${FIREWALL_TAG}-sip-tls" \
  --project "$GCP_PROJECT_ID" \
  --allow tcp:5061 \
  --target-tags "$FIREWALL_TAG" \
  --source-ranges "$SIP_SOURCE_RANGES" \
  --description "SIP signaling over TLS from the telephony provider only (PV-TEL-01/02)" \
  || echo "  (already exists)"

gcloud compute firewall-rules create "${FIREWALL_TAG}-sip-media" \
  --project "$GCP_PROJECT_ID" \
  --allow udp:10000-20000 \
  --target-tags "$FIREWALL_TAG" \
  --source-ranges "$SIP_MEDIA_SOURCE_RANGES" \
  --description "SIP (S)RTP media from the telephony provider only (PV-TEL-01/02)" \
  || echo "  (already exists)"

if [ "$SIP_ALLOW_PLAINTEXT" = "1" ]; then
  echo "WARNING: SIP_ALLOW_PLAINTEXT=1 -- opening plaintext SIP 5060 (test VMs only)." >&2
  gcloud compute firewall-rules create "${FIREWALL_TAG}-sip-plaintext" \
    --project "$GCP_PROJECT_ID" \
    --allow udp:5060,tcp:5060 \
    --target-tags "$FIREWALL_TAG" \
    --source-ranges "$SIP_SOURCE_RANGES" \
    --description "Plaintext SIP for a throwaway test VM only" \
    || echo "  (already exists)"
fi

echo "NOTE: a pre-existing '${FIREWALL_TAG}-sip' rule from an older run of this" >&2
echo "  script may still allow udp:5060 from 0.0.0.0/0. Inspect and delete it:" >&2
echo "  gcloud compute firewall-rules describe ${FIREWALL_TAG}-sip --project $GCP_PROJECT_ID" >&2

echo "Creating VM ($VM_NAME)..."
gcloud compute instances create "$VM_NAME" \
  --project "$GCP_PROJECT_ID" --zone "$GCP_ZONE" \
  --machine-type "$MACHINE_TYPE" \
  --image-family "$IMAGE_FAMILY" --image-project "$IMAGE_PROJECT" \
  --address "$STATIC_IP" \
  --tags "$FIREWALL_TAG" \
  --metadata-from-file startup-script="$script_dir/startup-script.sh"

cat <<EOF

Done.
  VM:        $VM_NAME ($GCP_ZONE)
  Static IP: $STATIC_IP

Next steps:
  1. SSH in once boot finishes (~1-2 min):
       gcloud compute ssh $VM_NAME --project $GCP_PROJECT_ID --zone $GCP_ZONE
  2. Copy infra/livekit/ onto the VM and run docker compose up -d there
     (see infra/livekit/README.md).
  3. Install a TLS cert for the SIP hostname into infra/livekit/tls/ (see
     sip-config.yaml.example), then set
     LIVEKIT_SIP_ORIGINATION_URI="sip:<sip-hostname>:5061;transport=tls" in
     infra/telephony/provisioning/.env and run
     provision_sip_trunk.py --harden-trunk <TRUNK_SID> (or create a new trunk).
EOF
