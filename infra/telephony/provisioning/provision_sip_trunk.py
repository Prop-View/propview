"""
PROP-101: Provision Twilio SIP trunk and DID number.

Buys an inbound phone number, creates an Elastic SIP Trunk, points its
Origination URL at the LiveKit SIP gateway (PROP-102), and attaches the
number to the trunk so inbound PSTN calls route to LiveKit.

Usage:
    cp .env.example .env   # fill in TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN
    pip install -r requirements.txt
    python provision_sip_trunk.py                       # buy DID + create secure trunk
    python provision_sip_trunk.py --harden-trunk TK...  # secure an EXISTING trunk

PV-TEL-02 (2026-12-11): every trunk this script creates or hardens has
Secure Trunking on (`secure=True`: TLS signaling + SRTP media; Twilio then
rejects any non-encrypted call), and every origination URI must carry
`;transport=tls` -- the script refuses anything else. The LiveKit side must
match: infra/livekit/inbound-trunk.json requires media encryption and the
SIP host must listen for TLS on 5061 (LiveKit Cloud does; self-hosted needs
the `tls:` block in infra/livekit/sip-config.yaml.example).

PV-TEL-01: Twilio Elastic SIP Trunking does not authenticate on origination
(Twilio -> LiveKit) -- it never answers a 401/407 digest challenge, and
trunk credential lists only authenticate *termination* (you -> Twilio). So
the origination leg is protected on the LiveKit side by the IP allowlist
(Twilio's published signaling CIDRs) + DID match + TLS, not by digest auth.
This script deliberately attaches no credential list or IP ACL for
termination: with none attached, Twilio refuses termination traffic on the
trunk entirely, which is what an inbound-only deployment wants.
"""

import argparse
import os
import sys
from urllib.parse import unquote

from dotenv import load_dotenv
from twilio.rest import Client

load_dotenv()

ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID")
AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN")
NUMBER_COUNTRY = os.environ.get("TWILIO_NUMBER_COUNTRY", "US")
NUMBER_AREA_CODE = os.environ.get("TWILIO_NUMBER_AREA_CODE")
TRUNK_FRIENDLY_NAME = os.environ.get("TWILIO_TRUNK_FRIENDLY_NAME", "propview-voice-agent")
ORIGINATION_URI = os.environ.get("LIVEKIT_SIP_ORIGINATION_URI")


def require_tls_origination_uri(uri: str) -> str:
    """Return the URI unchanged if it asks Twilio for TLS, else exit.

    Twilio picks the origination transport from the `transport` URI
    parameter (default UDP). With Secure Trunking on, a non-TLS transport
    is ignored and TLS is used anyway -- but an explicit, checked value
    keeps the config honest and catches a `;transport=...` silently dropped
    by an unquoted `source .env` (see README "Two gotchas").
    """
    normalized = unquote(uri).strip()
    if not normalized.lower().startswith("sip:"):
        sys.exit(
            f"Origination URI {uri!r} must use the sip: scheme with ;transport=tls "
            "(Twilio treats sips: URIs unpredictably and recommends sip:+TLS)."
        )
    params = {
        part.split("=", 1)[0].strip().lower(): part.split("=", 1)[1].strip().lower()
        for part in normalized.split(";")[1:]
        if "=" in part
    }
    if params.get("transport") != "tls":
        sys.exit(
            f"Origination URI {uri!r} must include ';transport=tls' (PV-TEL-02). "
            "Example: sip:<livekit-sip-host>:5061;transport=tls -- and quote it in .env."
        )
    return normalized


def require_credentials() -> Client:
    if not ACCOUNT_SID or not AUTH_TOKEN:
        sys.exit(
            "Missing TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN.\n"
            "Copy .env.example to .env and fill in your Twilio credentials."
        )
    return Client(ACCOUNT_SID, AUTH_TOKEN)


def buy_phone_number(client: Client) -> str:
    search = client.available_phone_numbers(NUMBER_COUNTRY).local.list(
        area_code=NUMBER_AREA_CODE, voice_enabled=True, limit=1
    )
    if not search:
        sys.exit(
            f"No available voice-enabled numbers found for country={NUMBER_COUNTRY} "
            f"area_code={NUMBER_AREA_CODE}. Try a different area code."
        )
    candidate = search[0].phone_number
    purchased = client.incoming_phone_numbers.create(phone_number=candidate)
    print(f"Purchased DID: {purchased.phone_number} (sid={purchased.sid})")
    return purchased.sid


def create_trunk(client: Client) -> str:
    origination_uri = require_tls_origination_uri(ORIGINATION_URI) if ORIGINATION_URI else None
    # secure=True: TLS signaling + SRTP media on every call; Twilio rejects
    # non-encrypted calls on this trunk.
    trunk = client.trunking.v1.trunks.create(friendly_name=TRUNK_FRIENDLY_NAME, secure=True)
    print(f"Created SIP trunk: {trunk.friendly_name} (sid={trunk.sid}, secure={trunk.secure})")

    if origination_uri:
        trunk_ctx = client.trunking.v1.trunks(trunk.sid)
        trunk_ctx.origination_urls.create(
            friendly_name="livekit-sip-gateway",
            sip_url=origination_uri,
            weight=10,
            priority=10,
            enabled=True,
        )
        print(f"Set origination URL -> {origination_uri}")
    else:
        print(
            "LIVEKIT_SIP_ORIGINATION_URI not set — trunk created without an "
            "origination URL. Set it once PROP-102 (LiveKit SIP gateway) is live, "
            "then re-run this script or add it via the Twilio console."
        )

    return trunk.sid


def attach_number_to_trunk(client: Client, trunk_sid: str, phone_number_sid: str) -> None:
    client.trunking.v1.trunks(trunk_sid).phone_numbers.create(phone_number_sid=phone_number_sid)
    print(f"Attached phone number {phone_number_sid} to trunk {trunk_sid}")


def harden_existing_trunk(client: Client, trunk_sid: str) -> None:
    """Turn on Secure Trunking and move every origination URI to TLS.

    For a trunk provisioned before PV-TEL-02 (e.g. the 2026-12-01 trunk,
    whose origination URI used ;transport=tcp). The LiveKit inbound trunk
    must be switched to SIP_MEDIA_ENCRYPT_REQUIRE in the same change window,
    or calls fail until both sides agree.
    """
    if not ORIGINATION_URI:
        sys.exit("Set LIVEKIT_SIP_ORIGINATION_URI (with ;transport=tls) before --harden-trunk.")
    origination_uri = require_tls_origination_uri(ORIGINATION_URI)
    trunk_ctx = client.trunking.v1.trunks(trunk_sid)
    trunk = trunk_ctx.update(secure=True)
    print(f"Trunk {trunk.sid}: secure={trunk.secure}")
    existing = trunk_ctx.origination_urls.list()
    if not existing:
        trunk_ctx.origination_urls.create(
            friendly_name="livekit-sip-gateway",
            sip_url=origination_uri,
            weight=10,
            priority=10,
            enabled=True,
        )
        print(f"Created origination URL -> {origination_uri}")
    for url in existing:
        if url.sip_url != origination_uri:
            trunk_ctx.origination_urls(url.sid).update(sip_url=origination_uri)
            print(f"Origination URL {url.sid}: {url.sip_url} -> {origination_uri}")
        else:
            print(f"Origination URL {url.sid} already {origination_uri}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--harden-trunk",
        metavar="TRUNK_SID",
        help="Do not buy anything: enable Secure Trunking and force TLS origination on an existing trunk.",
    )
    args = parser.parse_args()
    if ORIGINATION_URI:
        # Fail before any purchase if the URI is not TLS.
        require_tls_origination_uri(ORIGINATION_URI)
    client = require_credentials()
    if args.harden_trunk:
        harden_existing_trunk(client, args.harden_trunk)
        return
    phone_number_sid = None
    try:
        phone_number_sid = buy_phone_number(client)
        trunk_sid = create_trunk(client)
        attach_number_to_trunk(client, trunk_sid, phone_number_sid)
    except Exception as exc:
        message = f"Error while provisioning: {exc}"
        if phone_number_sid:
            message += (
                f"\n\nIMPORTANT: phone number (sid={phone_number_sid}) was already "
                "purchased before this failure and is NOT attached to a trunk. It "
                "will keep incurring charges until you either fix the issue and "
                "re-run this script, or release it via the Twilio console / "
                f"`client.incoming_phone_numbers('{phone_number_sid}').delete()`."
            )
        sys.exit(message)

    print(
        "\nDone. Record trunk_sid and the purchased number somewhere PROP-102 "
        "(LiveKit SIP gateway setup) can read them — the gateway needs to accept "
        "inbound SIP from this trunk's termination URI."
    )


if __name__ == "__main__":
    main()
