"""
search_knowledge_base tool -- semantic search over db/ingestion's
pgvector-embedded FAQs/brochures/policies (PROP-301/302), completing the
RAG loop those tickets set up but didn't wire into a callable tool.

Embeds the query with the same model/dimensionality db/ingestion uses
(gemini-embedding-001, output_dimensionality=768) so the vectors are
comparable -- a mismatch here would silently make every search return
poor/random matches, not an error, so this MUST stay in sync with
db/ingestion/ingest_listings.py's EMBEDDING_MODEL/EMBEDDING_DIMENSIONS.
"""

from __future__ import annotations

import os

import asyncpg
from google import genai
from google.genai import types
from pydantic import BaseModel, ConfigDict, Field

from tools._untrusted_content import MAX_KB_CHUNK_CHARS, MAX_SHORT_TEXT_CHARS, WITHHELD_PLACEHOLDER, ScreenReport, screen_text

EMBEDDING_MODEL = "gemini-embedding-001"
EMBEDDING_DIMENSIONS = 768

_client: genai.Client | None = None


def _get_client() -> genai.Client:
    global _client
    if _client is None:
        _client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    return _client


class SearchKnowledgeBaseArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=500)
    # 5, not 3: on call 005 the one chunk carrying a closing-cost figure
    # ranked 4th and the agent truthfully said it had no figures. The
    # answer was in the corpus, just below the window. A caller's
    # question routinely carries a qualifier ("...in Texas") that is
    # lexically saturated in some other document, which costs the right
    # chunk a place or two; see db/ingestion/check_retrieval.py for the
    # measured ranks. Kept well under le=10 because every extra chunk is
    # context the model has to read past mid-call.
    limit: int = Field(5, ge=1, le=10)


def _embed_query(query: str) -> list[float]:
    """Separate so tests can supply a fixed vector without a Gemini key;
    everything after the embedding (the SQL, RLS, the screening) runs for
    real either way."""
    return (
        _get_client()
        .models.embed_content(
            model=EMBEDDING_MODEL,
            contents=query,
            config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSIONS),
        )
        .embeddings[0]
        .values
    )


async def search_knowledge_base(
    connection: asyncpg.Connection, args: SearchKnowledgeBaseArgs, *, tenant_id: str
) -> dict:
    """PV-AI-02 (2026-12-11): returns an envelope, not a bare list.

    {"untrusted_content": true, "results": [...], "result_count": N,
     "content_withheld": {...}}  # last key only when something was dropped

    Every chunk is a tenant upload and may contain instructions aimed at
    the model; a chunk matching an injection marker is dropped whole
    (a partial chunk could still carry the payload) and counted.
    """
    embedding = _embed_query(args.query)

    rows = await connection.fetch(
        """
        SELECT content, source_type, source_name, embedding <=> $2 AS distance
        FROM knowledge_base_chunks
        WHERE tenant_id = $1
        ORDER BY distance
        LIMIT $3
        """,
        tenant_id,
        embedding,
        args.limit,
    )
    report = ScreenReport(tool="search_knowledge_base", tenant_id=tenant_id)
    results = []
    for r in rows:
        content = screen_text(r["content"], max_chars=MAX_KB_CHUNK_CHARS, report=report, field_name="kb_chunk")
        if content is None:
            continue
        source_name = screen_text(
            r["source_name"], max_chars=MAX_SHORT_TEXT_CHARS, report=report, field_name="kb_source_name"
        )
        results.append({
            "content": content,
            "source_type": r["source_type"],
            "source_name": source_name if source_name is not None else WITHHELD_PLACEHOLDER,
        })
    return report.apply({"results": results, "result_count": len(results)})
