"""PV-TEL-01 / PV-TEL-02 config lint for the SIP trunk path (no network).

Run with pytest from the repo root:

    python -m pytest infra/livekit/tests -q

Asserts the committed configuration that decides who may place a call into
the agent and whether that call is encrypted:

* LiveKit inbound trunk: non-empty, non-world-open `allowed_addresses`; no
  committed digest credentials; SRTP required.
* setup_sip_routing.sh: credentials only from the environment, never argv,
  and refuses an open trunk.
* Twilio provisioning: Secure Trunking on, origination URI must be TLS.
* SIP gateway config + firewalls: TLS listener on 5061, no 0.0.0.0/0 SIP rule.

What this cannot prove (needs a deployed gateway): that an INVITE from a
non-allowlisted IP is actually rejected, and that the SDP negotiates SAVP.
"""

from __future__ import annotations

import importlib.util
import ipaddress
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
LIVEKIT = REPO / "infra" / "livekit"
TRUNK = LIVEKIT / "inbound-trunk.json"
LOCAL_TRUNK = LIVEKIT / "local-inbound-trunk.json"
SETUP = LIVEKIT / "setup_sip_routing.sh"
SIP_CONFIG = LIVEKIT / "sip-config.yaml.example"
PROVISION = REPO / "infra" / "telephony" / "provisioning" / "provision_sip_trunk.py"
MAIN_TF = REPO / "infra" / "gcp" / "main.tf"
VARIABLES_TF = REPO / "infra" / "gcp" / "variables.tf"
PROVISION_VM = REPO / "infra" / "gcp" / "provision_vm.sh"

# Twilio's published Elastic SIP Trunking *signaling* gateways
# (https://www.twilio.com/docs/sip-trunking/ip-addresses, checked
# 2026-12-11). Re-verify against Twilio before each production change.
TWILIO_SIGNALING = {
    "54.172.60.0/30",  # North America Virginia
    "54.244.51.0/30",  # North America Oregon
    "54.171.127.192/30",  # Europe Ireland
    "35.156.191.128/30",  # Europe Frankfurt
    "54.65.63.192/30",  # Asia Pacific Tokyo
    "54.169.127.128/30",  # Asia Pacific Singapore
    "54.252.254.64/30",  # Asia Pacific Sydney
    "177.71.206.192/30",  # South America Sao Paulo
}

RFC1918 = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]


def _trunk(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["trunk"]


def _networks(trunk: dict) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    return [ipaddress.ip_network(entry, strict=False) for entry in trunk.get("allowed_addresses", [])]


# --- LiveKit inbound trunk (production) -------------------------------------


def test_production_trunk_restricts_source_addresses():
    networks = _networks(_trunk(TRUNK))
    assert networks, "allowed_addresses is empty: the trunk accepts SIP from any source"
    for network in networks:
        assert network.prefixlen > 0, f"{network} is world-open"
        assert network.prefixlen >= 16, f"{network} is far broader than any provider signaling range"
        assert not network.is_private, f"{network} is private; production trunk must list provider ranges"


def test_production_trunk_matches_twilio_signaling_ranges():
    assert set(_trunk(TRUNK)["allowed_addresses"]) == TWILIO_SIGNALING


def test_production_trunk_requires_media_encryption():
    trunk = _trunk(TRUNK)
    encryption = trunk.get("media_encryption") or trunk.get("media", {}).get("encryption")
    assert encryption == "SIP_MEDIA_ENCRYPT_REQUIRE"


def test_production_trunk_is_bound_to_a_number():
    numbers = _trunk(TRUNK)["numbers"]
    assert numbers and all(re.fullmatch(r"\+[1-9]\d{6,14}", n) for n in numbers)


@pytest.mark.parametrize("path", [TRUNK, LOCAL_TRUNK], ids=["production", "local"])
def test_no_committed_digest_credentials(path):
    trunk = _trunk(path)
    assert not trunk.get("auth_password"), "digest password committed to git"
    assert not trunk.get("auth_username"), "digest username belongs in the environment, not git"


def test_local_trunk_is_lan_only():
    networks = _networks(_trunk(LOCAL_TRUNK))
    assert networks, "local trunk must not accept SIP from the internet either"
    for network in networks:
        assert any(network.subnet_of(block) for block in RFC1918), f"{network} is not an RFC1918 range"


# --- setup_sip_routing.sh ----------------------------------------------------


def test_setup_script_never_puts_credentials_on_argv():
    script = SETUP.read_text(encoding="utf-8")
    assert "--auth-pass" not in script and "--auth-user" not in script
    assert "SIP_AUTH_PASSWORD" in script  # credentials only via environment
    assert "umask 077" in script and "trap" in script  # 0600 temp file, removed on exit


def _run_setup_validation(tmp_path: Path, trunk: dict, extra_env: dict[str, str]) -> subprocess.CompletedProcess:
    """Run setup_sip_routing.sh with a fake `lk` that records the request file."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record = tmp_path / "lk-requests"
    fake_lk = bin_dir / "lk"
    fake_lk.write_text(
        f'#!/usr/bin/env bash\nfor a in "$@"; do if [ -f "$a" ]; then cat "$a" >> "{record}"; echo >> "{record}"; fi; done\n',
        encoding="utf-8",
    )
    fake_lk.chmod(0o755)
    trunk_file = tmp_path / "trunk.json"
    trunk_file.write_text(json.dumps({"trunk": trunk}), encoding="utf-8")
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "LIVEKIT_URL": "ws://127.0.0.1:7880",
        "LIVEKIT_API_KEY": "test-key",
        "LIVEKIT_API_SECRET": "test-secret",
        "SIP_INBOUND_TRUNK_FILE": str(trunk_file),
        "TMPDIR": str(tmp_path),
        **extra_env,
    }
    result = subprocess.run(["bash", str(SETUP)], env=env, capture_output=True, text=True, check=False)
    result.record = record.read_text(encoding="utf-8") if record.exists() else ""  # type: ignore[attr-defined]
    return result


def test_setup_refuses_open_trunk_without_credentials(tmp_path):
    result = _run_setup_validation(tmp_path, {"name": "t", "numbers": ["+15105550100"], "allowed_addresses": []}, {})
    assert result.returncode != 0
    assert "refusing" in result.stderr


def test_setup_refuses_world_open_cidr(tmp_path):
    result = _run_setup_validation(
        tmp_path, {"name": "t", "numbers": ["+15105550100"], "allowed_addresses": ["0.0.0.0/0"]}, {}
    )
    assert result.returncode != 0


def test_setup_merges_env_credentials_into_temp_file_only(tmp_path):
    result = _run_setup_validation(
        tmp_path,
        {"name": "t", "numbers": ["+15105550100"], "allowed_addresses": ["198.51.100.0/30"]},
        {"SIP_AUTH_USERNAME": "user-from-env", "SIP_AUTH_PASSWORD": "pw-from-env"},
    )
    assert result.returncode == 0, result.stderr
    assert '"auth_password": "pw-from-env"' in result.record  # type: ignore[attr-defined]
    leftovers = list(tmp_path.glob("propview-inbound-trunk.*"))
    assert leftovers == [], "rendered request file with credentials was not deleted"


def test_setup_rejects_half_configured_credentials(tmp_path):
    result = _run_setup_validation(
        tmp_path,
        {"name": "t", "numbers": ["+15105550100"], "allowed_addresses": ["198.51.100.0/30"]},
        {"SIP_AUTH_USERNAME": "only-user"},
    )
    assert result.returncode != 0


# --- Twilio provisioning (PV-TEL-02) ----------------------------------------


def test_provisioning_enables_secure_trunking():
    source = PROVISION.read_text(encoding="utf-8")
    assert re.search(r"trunks\.create\([^)]*secure=True", source)
    assert re.search(r"\.update\(secure=True\)", source)


@pytest.fixture
def provisioning(monkeypatch):
    pytest.importorskip("twilio")
    dotenv = pytest.importorskip("dotenv")
    # The script calls load_dotenv() at import; never pull a developer's real
    # Twilio credentials into the test process.
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    spec = importlib.util.spec_from_file_location("provision_sip_trunk", PROVISION)
    module = importlib.util.module_from_spec(spec)
    sys.modules.pop("provision_sip_trunk", None)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "uri",
    [
        "sip:gw.example.com:5061;transport=tls",
        "sip:gw.example.com;transport=TLS",
    ],
)
def test_origination_uri_accepts_tls(provisioning, uri):
    assert provisioning.require_tls_origination_uri(uri)


@pytest.mark.parametrize(
    "uri",
    [
        "sip:gw.example.com:5060",
        "sip:gw.example.com;transport=tcp",
        "sip:gw.example.com;transport=udp",
        "sips:gw.example.com",
    ],
)
def test_origination_uri_rejects_non_tls(provisioning, uri):
    with pytest.raises(SystemExit):
        provisioning.require_tls_origination_uri(uri)


def test_env_example_origination_uri_is_tls_and_quoted():
    env_example = (PROVISION.parent / ".env.example").read_text(encoding="utf-8")
    line = next(line for line in env_example.splitlines() if line.startswith("LIVEKIT_SIP_ORIGINATION_URI="))
    assert line.endswith(';transport=tls"'), line


# --- SIP gateway + firewalls --------------------------------------------------


def test_sip_config_has_tls_listener():
    yaml = pytest.importorskip("yaml")
    config = yaml.safe_load(SIP_CONFIG.read_text(encoding="utf-8"))
    tls = config.get("tls")
    assert tls and tls.get("port") == 5061
    assert tls.get("certs") and all(c.get("cert_file") and c.get("key_file") for c in tls["certs"])


def test_terraform_sip_firewall_is_tls_only_and_provider_scoped():
    main_tf = MAIN_TF.read_text(encoding="utf-8")
    block = main_tf[main_tf.index('resource "google_compute_firewall" "sip_ingress"') :]
    block = block[: block.index("\n}\n")]
    assert "var.telephony_provider_cidrs" in block
    assert '"5061"' in block and '"5060"' not in block
    media = main_tf[main_tf.index('resource "google_compute_firewall" "sip_media_ingress"') :]
    assert "var.telephony_media_cidrs" in media[: media.index("\n}\n")]


def test_terraform_rejects_world_open_telephony_cidrs():
    variables = VARIABLES_TF.read_text(encoding="utf-8")
    for name in ("telephony_provider_cidrs", "telephony_media_cidrs"):
        block = variables[variables.index(f'variable "{name}"') :]
        block = block[: block.index("\n}\n")]
        assert 'cidr != "0.0.0.0/0"' in block and "default" not in block


def test_legacy_vm_script_fails_closed(tmp_path):
    env = {"PATH": os.environ["PATH"], "GCP_PROJECT_ID": "lint-only-project"}
    result = subprocess.run(
        ["bash", str(PROVISION_VM)], env=env, capture_output=True, text=True, check=False, cwd=tmp_path
    )
    assert result.returncode != 0
    assert "SIP_SOURCE_RANGES is not set" in result.stderr
    script = PROVISION_VM.read_text(encoding="utf-8")
    assert "udp:5060,udp:10000-20000" not in script  # old world-open combined rule
