"""Shared helpers for the 2026-12-11 security-control tests.

Real local Postgres and Redis; only outbound SMTP is replaced (at the
send_email boundary), same convention as test_phase3_product_api.py.
"""

from __future__ import annotations

import os
import re
import uuid
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import asyncpg

import accounts
from conftest import purge_test_audit_rows
from db import tenant_connection

PASSWORD = "a-secure-test-password"

_CLEANUP_TABLES = (
    "account_mfa_recovery_codes",
    "account_sessions",
    "account_tokens",
    "email_outbox",
    "webhook_deliveries",
    "tenant_webhooks",
    "follow_ups",
    "compliance_events",
    "consent_records",
    "call_analytics",
    "tool_invocations",
    "conversation_turns",
    "appointments",
    "interactions",
    "leads",
    "contacts",
    "knowledge_base_chunks",
    "localities",
    "properties",
    "projects",
    "tenant_data_retention",
    "usage_events",
    "billing_webhook_events",
    "billing_subscriptions",
    "account_users",
    "tenant_settings",
)


def new_tenant_id(prefix: str = "test-sec") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


async def cleanup_tenant(tenant_id: str) -> None:
    await purge_test_audit_rows(tenant_id)
    async with tenant_connection(tenant_id) as conn:
        for table in _CLEANUP_TABLES:
            await conn.execute(f"DELETE FROM {table} WHERE tenant_id = $1", tenant_id)
    platform = await asyncpg.connect(os.environ["PLATFORM_DATABASE_URL"])
    try:
        numbers = await platform.fetch(
            "SELECT phone_number FROM public.platform_list_tenant_phone_numbers() WHERE tenant_id = $1",
            tenant_id,
        )
        for row in numbers:
            await platform.execute("SELECT public.platform_remove_tenant_phone_number($1)", row["phone_number"])
    finally:
        await platform.close()


def fake_email(monkeypatch, sent: list[dict[str, str]]) -> None:
    async def send(recipient: str, subject: str, body: str) -> None:
        sent.append({"recipient": recipient, "subject": subject, "body": body})

    monkeypatch.setattr(accounts, "send_email", send)


def token_from_email(message: dict[str, str]) -> str:
    match = re.search(r"https?://\S+", message["body"])
    assert match is not None
    return parse_qs(urlsplit(match.group(0)).query)["token"][0]


def signup_and_login(client, tenants: list[str], monkeypatch, sent: list | None = None) -> tuple[str, str, str]:
    """Create a verified owner; return (tenant_id, session_token, email)."""
    tenant_id = new_tenant_id()
    tenants.append(tenant_id)
    sent = sent if sent is not None else []
    fake_email(monkeypatch, sent)
    email = f"owner-{tenant_id}@example.com"
    signup = client.post(
        "/auth/signup",
        json={
            "tenant_slug": tenant_id,
            "tenant_name": "Test Agency",
            "owner_name": "Test Owner",
            "email": email,
            "password": PASSWORD,
        },
    )
    assert signup.status_code == 200, signup.text
    verification = client.post(
        f"/auth/{tenant_id}/verify-email", json={"token": token_from_email(sent[-1])}
    )
    assert verification.status_code == 200, verification.text
    login = client.post(
        "/auth/login", json={"tenant_slug": tenant_id, "email": email, "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    return tenant_id, login.json()["access_token"], email


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def age_session(tenant_id: str, *, reauth_by: timedelta | None = None, idle_by: timedelta | None = None) -> None:
    """Move every session of a tenant back in time (simulated clock)."""
    async with tenant_connection(tenant_id) as conn:
        if reauth_by is not None:
            await conn.execute(
                "UPDATE account_sessions SET reauthenticated_at = reauthenticated_at - $2::interval WHERE tenant_id = $1",
                tenant_id,
                reauth_by,
            )
        if idle_by is not None:
            await conn.execute(
                "UPDATE account_sessions SET last_seen_at = last_seen_at - $2::interval WHERE tenant_id = $1",
                tenant_id,
                idle_by,
            )
