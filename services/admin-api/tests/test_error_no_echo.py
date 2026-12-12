"""PV-APPSEC-01 / PV-APPSEC-02 (2026-12-11): security headers, body-size
limit, and validation errors that never echo submitted values."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import http_hardening  # noqa: E402
from main import app  # noqa: E402

SECRET = "hunter2-SECRET-MARKER-should-not-echo"


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_validation_errors_do_not_echo_input(client):
    response = client.post(
        "/auth/login",
        json={"tenant_slug": "NOT A SLUG " + SECRET, "email": "not-an-email-" + SECRET, "password": SECRET, "mfa_code": SECRET},
    )
    assert response.status_code == 422
    assert SECRET not in response.text
    detail = response.json()["detail"]
    assert detail and all(set(item) == {"type", "loc", "msg"} for item in detail)
    assert {tuple(item["loc"]) for item in detail} >= {("body", "tenant_slug"), ("body", "email")}


def test_security_headers_on_api_responses(client, monkeypatch):
    response = client.get("/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert "strict-transport-security" not in response.headers
    monkeypatch.setenv("HSTS_ENABLED", "true")
    assert client.get("/health").headers["strict-transport-security"].startswith("max-age=31536000")
    # Error responses carry them too.
    assert client.get("/auth/x/me").headers["x-frame-options"] == "DENY"
    # Swagger UI needs its CDN assets: no API CSP there.
    assert "content-security-policy" not in client.get("/docs").headers


def test_body_size_limit(client):
    big = "x" * (http_hardening.DEFAULT_MAX_BODY_BYTES + 1)
    response = client.post("/auth/login", content=big, headers={"Content-Type": "application/json"})
    assert response.status_code == 413
    assert response.headers["x-content-type-options"] == "nosniff"

    def chunks():
        for _ in range(3):
            yield b"x" * (http_hardening.DEFAULT_MAX_BODY_BYTES // 2 + 1)

    chunked = client.post("/auth/login", content=chunks(), headers={"Content-Type": "application/json"})
    assert chunked.status_code == 413


def test_upload_routes_get_larger_limits():
    assert http_hardening.body_limit_for("/admin/tenants/t/knowledge-base/documents") > 10 * 1024 * 1024
    assert http_hardening.body_limit_for("/admin/tenants/t/listings/upload-csv") > 5 * 1024 * 1024
    assert http_hardening.body_limit_for("/auth/login") == 1024 * 1024
