"""PV-TEL-04 (2026-12-11): broker/transfer number toll-fraud controls."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _helpers import bearer, cleanup_tenant, new_tenant_id  # noqa: E402
from main import app  # noqa: E402
from transfer_destination import validate_transfer_destination  # noqa: E402

ALLOWED = [
    "+15125550111",  # Austin, synthetic 555-01xx range
    "+15555550123",
    "+18005550123",  # toll-free
    "+17875550123",  # Puerto Rico (US territory)
    "+13405550123",  # USVI
]
REJECTED = [
    "+19005550123",  # 900 premium
    "+15129765012",  # 976 exchange
    "+17005550123",  # 700 carrier services
    "+15005550123",  # 500 PCS
    "+15335550123",  # 533 PCS
    "+18095550123",  # Dominican Republic (NANP, international rate)
    "+18765550123",  # Jamaica
    "+14165550123",  # Toronto (Canada not allowlisted by default)
    "+441632960123",  # UK
    "+15121115012",  # N11 exchange
    "+19115550123",  # N11 NPA
    "+11235550123",  # NPA starting with 1
    "+15120555012",  # NXX starting with 0
    "5125550111",  # not E.164
]


@pytest.mark.parametrize("number", ALLOWED)
def test_allowed_destinations(number):
    assert validate_transfer_destination(number) == number


@pytest.mark.parametrize("number", REJECTED)
def test_rejected_destinations(number):
    with pytest.raises(ValueError):
        validate_transfer_destination(number)


def test_allowlists_open_specific_countries(monkeypatch):
    monkeypatch.setenv("TRANSFER_ALLOWED_COUNTRIES", "US,CA")
    assert validate_transfer_destination("+14165550123")
    with pytest.raises(ValueError):
        validate_transfer_destination("+18095550123")  # still blocked
    monkeypatch.setenv("TRANSFER_ALLOWED_INTERNATIONAL_PREFIXES", "+44")
    assert validate_transfer_destination("+441632960123")
    with pytest.raises(ValueError):
        validate_transfer_destination("+61255501234")
    with pytest.raises(ValueError):
        validate_transfer_destination("+19005550123")  # premium never allowlisted


def test_settings_endpoint_rejects_premium_destination(monkeypatch):
    tenant_id = new_tenant_id("test-transfer")
    with TestClient(app) as client:
        provision = client.post(
            f"/admin/tenants/{tenant_id}/provision", headers=bearer(os.environ["PLATFORM_OPERATOR_TOKEN"])
        )
        headers = bearer(provision.json()["admin_api_key"])
        try:
            bad = client.put(
                f"/admin/tenants/{tenant_id}/settings",
                json={"broker_transfer_number": "+19005550123"},
                headers=headers,
            )
            assert bad.status_code == 422
            assert "+19005550123" not in bad.text
            ok = client.put(
                f"/admin/tenants/{tenant_id}/settings",
                json={"broker_transfer_number": "+15125550111"},
                headers=headers,
            )
            assert ok.status_code == 200, ok.text
        finally:
            client.portal.call(cleanup_tenant, tenant_id)
