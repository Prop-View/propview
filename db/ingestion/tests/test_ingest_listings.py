"""
PROP-302: Tests for the listing ingestion script against real Postgres
and the real Gemini embeddings API (needs GEMINI_API_KEY).

Run: DATABASE_URL=postgresql://propview_app:devpassword@localhost:5433/propview_dev \
     GEMINI_API_KEY=... python -m pytest tests/ -v
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncpg
import pytest
import pytest_asyncio

from ingest_listings import _document_title, chunk_text, ingest_directory, split_sections

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://propview_app:devpassword@localhost:5433/propview_dev")
TEST_TENANT = "test-ingestion"


def test_chunk_text_collapses_whitespace_and_respects_size():
    text = "word " * 300  # 1500 chars
    chunks = chunk_text(text, size=500, overlap=50)
    assert all(len(c) <= 500 for c in chunks)
    assert len(chunks) > 1


def test_chunk_text_empty_input_returns_no_chunks():
    assert chunk_text("   \n\n  ") == []


def test_chunk_text_never_splits_a_word():
    """The blind slicer this replaced cut mid-word, so a chunk opened
    with a fragment like "e buyer what range is realistic". That
    fragment is embedded along with everything else and dilutes the
    match -- it is the mechanism behind call 005's missed retrieval."""
    text = "# Doc\n\n## Section\n\n" + "alpha bravo charlie delta echo " * 40
    for chunk in chunk_text(text, size=200, overlap=30, title="Doc"):
        body = chunk.split(" -- ", 1)[1]
        assert all(word in {"alpha", "bravo", "charlie", "delta", "echo"} for word in body.split())


SAMPLE = """# Buyer questions

## What are closing costs?

Lender fees and title insurance. A frequently cited range is 2-5%.

## How long does it take?

Around 30-45 days for a financed purchase.
"""


def test_split_sections_keeps_siblings_separate():
    """An H2 must replace the previous H2 in the heading path, not nest
    under it -- otherwise every section inherits its predecessor's
    heading and the prefix stops identifying the section."""
    assert [path for path, _ in split_sections(SAMPLE)] == [
        ["What are closing costs?"],
        ["How long does it take?"],
    ]


def test_split_sections_nests_subheadings():
    text = "# T\n\n## Financing\n\nBody one.\n\n### Appraisal\n\nBody two.\n"
    assert [path for path, _ in split_sections(text)] == [["Financing"], ["Financing", "Appraisal"]]


def test_chunk_text_prefixes_every_chunk_with_title_and_heading():
    chunks = chunk_text(SAMPLE, title="Buyer questions")
    assert len(chunks) == 2
    assert chunks[0].startswith("Buyer questions > What are closing costs? -- ")
    assert chunks[1].startswith("Buyer questions > How long does it take? -- ")
    # The whole point: the section's own answer travels with its heading
    # rather than with the tail of the section before it.
    assert "2-5%" in chunks[0]
    assert "2-5%" not in chunks[1]


def test_chunk_text_prefix_counts_against_the_size_budget():
    """A long prefix must shorten the body, not push the chunk past
    `size` -- the embedding model and the caller both assume the bound
    holds."""
    text = "# T\n\n## " + ("Heading word " * 6) + "\n\n" + ("body word " * 100)
    for chunk in chunk_text(text, size=300, overlap=30, title="A fairly long document title"):
        assert len(chunk) <= 300


def test_chunk_text_without_headings_still_works():
    """PDFs and plain .txt have no markdown structure; they must keep
    chunking as one section rather than returning nothing."""
    chunks = chunk_text("Just some prose. " * 80, size=300, overlap=30, title="Brochure")
    assert len(chunks) > 1
    assert all(c.startswith("Brochure -- ") for c in chunks)


def test_document_title_prefers_the_h1_then_falls_back_to_the_filename():
    assert _document_title(SAMPLE, "buyer-faq") == "Buyer questions"
    assert _document_title("No headings here at all.", "buyer-faq") == "Buyer faq"


@pytest_asyncio.fixture
async def cleanup():
    yield
    conn = await asyncpg.connect(DATABASE_URL)
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
    await conn.execute("DELETE FROM knowledge_base_chunks WHERE tenant_id = $1", TEST_TENANT)
    await conn.close()


@pytest.mark.asyncio
@pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="needs a real Gemini API key")
async def test_ingest_directory_embeds_and_stores_real_chunks(tmp_path, cleanup):
    (tmp_path / "faq.txt").write_text(
        "What is the HOA fee? The HOA fee for this property is $200 per month, "
        "covering landscaping, pool maintenance, and community security."
    )

    total = await ingest_directory(
        directory=tmp_path,
        source_type="faq",
        tenant_id=TEST_TENANT,
        project_id=None,
        property_id=None,
        database_url=DATABASE_URL,
    )
    assert total == 1

    conn = await asyncpg.connect(DATABASE_URL)
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
    row = await conn.fetchrow("SELECT source_type, source_name, content FROM knowledge_base_chunks WHERE tenant_id = $1", TEST_TENANT)
    await conn.close()

    assert row["source_type"] == "faq"
    assert row["source_name"] == "faq.txt"
    assert "HOA fee" in row["content"]


@pytest.mark.asyncio
@pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="needs a real Gemini API key")
async def test_semantic_search_finds_differently_worded_query(tmp_path, cleanup):
    """The real point of embeddings: a query with no words in common should
    still retrieve the right chunk via semantic similarity."""
    (tmp_path / "faq.txt").write_text(
        "What is the HOA fee? The HOA fee for this property is $200 per month."
    )
    await ingest_directory(tmp_path, "faq", TEST_TENANT, None, None, DATABASE_URL)

    from google import genai
    from google.genai import types
    from pgvector.asyncpg import register_vector

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    query_embedding = client.models.embed_content(
        model="gemini-embedding-001",
        contents="How much are the monthly homeowners association dues?",
        config=types.EmbedContentConfig(output_dimensionality=768),
    ).embeddings[0].values

    conn = await asyncpg.connect(DATABASE_URL)
    await register_vector(conn)
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", TEST_TENANT)
    row = await conn.fetchrow(
        "SELECT content, embedding <=> $1 AS distance FROM knowledge_base_chunks "
        "WHERE tenant_id = $2 ORDER BY distance LIMIT 1",
        query_embedding,
        TEST_TENANT,
    )
    await conn.close()

    assert "HOA fee" in row["content"]
    assert row["distance"] < 0.5  # semantically close despite no shared keywords
