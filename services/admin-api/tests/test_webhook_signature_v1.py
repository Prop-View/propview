"""PV-APPSEC-03 (2026-12-11): timestamped webhook signature and IP pinning.

The pinning check runs a real HTTPS request through httpx to a real public
host (example.com) with the connection pinned to its resolved IP, proving
TLS verification still uses the hostname (SNI)."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import event_dispatcher  # noqa: E402


def test_timestamped_signature_matches_documented_scheme():
    headers = event_dispatcher.sign_webhook("s3cret", b'{"a":1}', 1765400000)
    t, v1 = (part.split("=", 1)[1] for part in headers["X-Propview-Webhook-Signature"].split(","))
    assert t == "1765400000" == headers["X-Propview-Timestamp"]
    assert v1 == hmac.new(b"s3cret", b'1765400000.{"a":1}', hashlib.sha256).hexdigest()
    assert headers["X-Propview-Signature"] == "sha256=" + hmac.new(b"s3cret", b'{"a":1}', hashlib.sha256).hexdigest()
    # Different timestamp -> different v1 (a replayed body with a new t fails).
    assert event_dispatcher.sign_webhook("s3cret", b'{"a":1}', 1765400001)["X-Propview-Webhook-Signature"] != headers["X-Propview-Webhook-Signature"]


def test_pinned_request_shape(monkeypatch):
    monkeypatch.setattr(event_dispatcher, "resolve_webhook_addresses", lambda url: [ipaddress.ip_address("93.184.215.14")])
    url, headers, ext = event_dispatcher.pinned_request("https://hooks.example.com:8443/p?q=1")
    assert url == "https://93.184.215.14:8443/p?q=1"
    assert headers == {"Host": "hooks.example.com:8443"} and ext == {"sni_hostname": "hooks.example.com"}
    monkeypatch.setattr(event_dispatcher, "resolve_webhook_addresses", lambda url: [ipaddress.ip_address("2606:2800:21f:cb07:6820:80da:af6b:8b2c")])
    assert event_dispatcher.pinned_request("https://h.example.com/x")[0] == "https://[2606:2800:21f:cb07:6820:80da:af6b:8b2c]/x"


def test_private_targets_still_refused():
    with pytest.raises(ValueError):
        event_dispatcher.pinned_request("https://127.0.0.1/hook")


@pytest.mark.asyncio
async def test_pinned_https_request_verifies_certificate_by_hostname():
    try:
        url, headers, ext = event_dispatcher.pinned_request("https://example.com/")
    except ValueError:
        pytest.skip("no DNS in this environment")
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        try:
            response = await client.get(url, headers=headers, extensions=ext)
        except httpx.ConnectError as exc:
            if "CERTIFICATE" in str(exc).upper():
                raise
            pytest.skip(f"no outbound network: {exc}")
    assert response.status_code < 500
