"""PV-PRIV-02 (admin part, 2026-12-11): transcript knowledge uploads and
leads.notes are PII-masked before storage. Real Presidio + spaCy masking,
real Postgres; only the embedding provider call is replaced (outbound API
boundary)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import knowledge_upload  # noqa: E402
from _helpers import bearer, cleanup_tenant, new_tenant_id  # noqa: E402
from db import tenant_connection  # noqa: E402
from main import app  # noqa: E402

TRANSCRIPT = (
    "Caller: Hi, this is Maria Gonzalez, you can reach me at +1 512 555 0134 "
    "or maria.gonzalez@example.com. I want a 3 bedroom near Zilker Park."
)


@pytest.fixture
def tenant_client():
    tenant_id = new_tenant_id("test-pii")
    with TestClient(app) as client:
        provision = client.post(
            f"/admin/tenants/{tenant_id}/provision", headers=bearer(os.environ["PLATFORM_OPERATOR_TOKEN"])
        )
        client.headers.update(bearer(provision.json()["admin_api_key"]))
        yield client, tenant_id
        client.portal.call(cleanup_tenant, tenant_id)


def _fake_embeddings(monkeypatch, seen: list):
    helpers = knowledge_upload._ingestion_helpers()

    def embed(client, chunks):
        seen.extend(chunks)
        return [[0.0] * 768 for _ in chunks]

    monkeypatch.setattr(helpers, "embed_chunks", embed)
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-real-key")


async def _stored_chunks(tenant_id):
    async with tenant_connection(tenant_id) as conn:
        return [r["content"] for r in await conn.fetch(
            "SELECT content FROM knowledge_base_chunks WHERE tenant_id = $1", tenant_id
        )]


def test_transcript_upload_is_masked_before_embedding_and_storage(tenant_client, monkeypatch):
    client, tenant_id = tenant_client
    seen: list = []
    _fake_embeddings(monkeypatch, seen)
    response = client.post(
        f"/admin/tenants/{tenant_id}/knowledge-base/documents",
        files={"file": ("call.txt", TRANSCRIPT.encode(), "text/plain")},
        data={"source_type": "transcript"},
    )
    assert response.status_code == 200, response.text
    stored = " ".join(client.portal.call(_stored_chunks, tenant_id))
    for leaked in ("Maria", "Gonzalez", "555 0134", "maria.gonzalez@example.com"):
        assert leaked not in stored
        assert leaked not in " ".join(seen)
    assert "Zilker Park" in stored  # addresses/places deliberately kept


def test_non_transcript_documents_are_not_masked(tenant_client, monkeypatch):
    client, tenant_id = tenant_client
    _fake_embeddings(monkeypatch, [])
    faq = "Office manager Maria Gonzalez handles HOA questions."
    response = client.post(
        f"/admin/tenants/{tenant_id}/knowledge-base/documents",
        files={"file": ("faq.txt", faq.encode(), "text/plain")},
        data={"source_type": "faq"},
    )
    assert response.status_code == 200, response.text
    assert "Maria Gonzalez" in " ".join(client.portal.call(_stored_chunks, tenant_id))


def test_lead_notes_are_masked(tenant_client):
    client, tenant_id = tenant_client

    async def seed():
        async with tenant_connection(tenant_id) as conn:
            contact = await conn.fetchval(
                "INSERT INTO contacts (tenant_id, phone_number) VALUES ($1, '+15555550171') RETURNING id", tenant_id
            )
            return await conn.fetchval(
                "INSERT INTO leads (tenant_id, contact_id) VALUES ($1, $2) RETURNING id", tenant_id, contact
            )

    lead_id = client.portal.call(seed)
    response = client.patch(
        f"/admin/tenants/{tenant_id}/leads/{lead_id}",
        json={"notes": "Call back John Smith on +1 512 555 0177 about the Elm St condo"},
    )
    assert response.status_code == 200, response.text
    notes = response.json()["notes"]
    assert "John Smith" not in notes and "555 0177" not in notes
    assert "condo" in notes
