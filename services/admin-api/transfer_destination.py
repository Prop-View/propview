"""PV-TEL-04 (2026-12-11): toll-fraud controls on the human-transfer number.

broker_transfer_number is passed straight to the SIP REFER/transfer
(services/orchestrator/human_transfer.py), so whatever a tenant -- or
anyone holding a tenant credential -- stores here is a number the
platform's Twilio account dials and pays for. Rules:

* NANP E.164 only: +1 NPA NXX XXXX, with NPA and NXX each [2-9]XX.
* No premium / non-geographic special-rate codes: NPA 900 (premium),
  NPA 500/521-533/544/566/577/588 (personal communications services, which
  can carry carrier surcharges), NPA 700 (carrier-specific services), and
  the 976 exchange (legacy premium information lines). Toll-free
  (800/833/844/855/866/877/888) is allowed: free to the caller of record.
* N11 codes (211..911) as NPA or NXX are not routable numbers.
* NANP is not one country: the Caribbean NANP members (e.g. 809/829/849
  Dominican Republic, 876 Jamaica) are billed as international and are the
  classic "one-ring"/IRSF destinations; Canadian NPAs are international
  too. Both are refused unless their country is listed in
  TRANSFER_ALLOWED_COUNTRIES (default "US"; US territories 340, 670, 671,
  684, 787, 939 count as US).
* Non-+1 numbers are refused unless their country calling code is listed
  in TRANSFER_ALLOWED_INTERNATIONAL_PREFIXES (e.g. "+44,+61").

NPA lists are as of 2026-12 and need periodic review (new overlays).
Platform side: Twilio Voice Geo Permissions should also be locked to US
(console setting, outside this repo).
"""

from __future__ import annotations

import os
import re

_NANP = re.compile(r"^\+1([2-9]\d{2})([2-9]\d{2})(\d{4})$")
# UAE landlines and mobiles only: leaves out +971 900 (premium), 700/600
# (shared cost) and 800 (freephone, often unreachable from abroad).
_UAE = re.compile(r"^\+971(?:[234679]\d{7}|5\d{8})$")
_E164 = re.compile(r"^\+[1-9]\d{1,14}$")

PREMIUM_OR_SPECIAL_NPAS = frozenset(
    {"900", "700", "500", "521", "522", "523", "524", "525", "526", "527", "528", "529",
     "530", "531", "532", "533", "544", "566", "577", "588"}
)
PREMIUM_NXX = frozenset({"976"})
N11 = frozenset({f"{d}11" for d in range(2, 10)})

CARIBBEAN_NPAS = frozenset(
    {"242", "246", "264", "268", "284", "345", "441", "473", "649", "658", "664", "721",
     "758", "767", "784", "809", "829", "849", "868", "869", "876"}
)
CANADA_NPAS = frozenset(
    {"204", "226", "236", "249", "250", "257", "263", "273", "289", "306", "343", "354",
     "365", "367", "368", "382", "387", "403", "416", "418", "428", "431", "437", "438",
     "450", "460", "468", "474", "506", "514", "519", "548", "579", "581", "584", "587",
     "600", "604", "613", "622", "639", "647", "672", "683", "705", "709", "742", "753",
     "778", "780", "782", "807", "819", "825", "867", "873", "879", "902", "905", "942"}
)


def _allowed_countries() -> set[str]:
    raw = os.environ.get("TRANSFER_ALLOWED_COUNTRIES", "US")
    return {item.strip().upper() for item in raw.split(",") if item.strip()}


def _allowed_international_prefixes() -> list[str]:
    raw = os.environ.get("TRANSFER_ALLOWED_INTERNATIONAL_PREFIXES", "")
    prefixes = []
    for item in raw.split(","):
        item = item.strip()
        if re.fullmatch(r"\+[2-9]\d{0,3}", item):
            prefixes.append(item)
    return prefixes


def validate_transfer_destination(number: str) -> str:
    if not _E164.fullmatch(number):
        raise ValueError("broker_transfer_number must be an E.164 number like +15125550111")
    if not number.startswith("+1"):
        if any(number.startswith(prefix) for prefix in _allowed_international_prefixes()):
            if number.startswith("+971") and not _UAE.fullmatch(number):
                raise ValueError("broker_transfer_number must be a UAE landline or mobile number")
            return number
        raise ValueError(
            "broker_transfer_number must be a US number; international transfer "
            "destinations are disabled for this platform"
        )
    match = _NANP.fullmatch(number)
    if match is None:
        raise ValueError("broker_transfer_number must be a valid North American number (+1 NPA NXX XXXX)")
    npa, nxx, _ = match.groups()
    if npa in N11 or nxx in N11:
        raise ValueError("broker_transfer_number is not a routable phone number")
    if npa in PREMIUM_OR_SPECIAL_NPAS or nxx in PREMIUM_NXX:
        raise ValueError("broker_transfer_number may not be a premium-rate or special-service number")
    country = "CA" if npa in CANADA_NPAS else "CARIBBEAN" if npa in CARIBBEAN_NPAS else "US"
    if country not in _allowed_countries():
        raise ValueError(
            "broker_transfer_number is outside the allowed transfer countries "
            "(international-rate North American destinations are blocked)"
        )
    return number
