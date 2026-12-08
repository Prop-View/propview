"""
PROP-302: Listing ingestion -- PDF/text files -> chunks -> Gemini
embeddings -> knowledge_base_chunks (PROP-301's pgvector table).

Usage:
    python ingest_listings.py <directory> --source-type brochure [--project-id 1] [--property-id 1] [--tenant-id default]

Reads every .txt/.md/.pdf file in <directory>, splits into ~500-character
chunks, embeds each with gemini-embedding-001 (768 dims, matching
db/migrations/002_knowledge_base_pgvector.sql), and inserts them.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
from pathlib import Path

import asyncpg
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pgvector.asyncpg import register_vector
from pypdf import PdfReader

load_dotenv()

EMBEDDING_MODEL = "gemini-embedding-001"
EMBEDDING_DIMENSIONS = 768
CHUNK_SIZE_CHARS = 500
CHUNK_OVERLAP_CHARS = 50


def extract_text(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        reader = PdfReader(str(path))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    return path.read_text(encoding="utf-8", errors="ignore")


HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")


def _document_title(text: str, fallback: str) -> str:
    """The document's own H1 if it has one, else a readable form of the
    filename. Used to prefix every chunk, so a chunk carries the
    document it came from even when the retrieved text itself never
    names it."""
    for line in text.splitlines():
        match = HEADING_RE.match(line.strip())
        if match and len(match.group(1)) == 1:
            return match.group(2).strip()
    return fallback.replace("-", " ").replace("_", " ").strip().capitalize()


def split_sections(text: str) -> list[tuple[list[str], str]]:
    """Markdown text -> [(heading path, body)], body whitespace-collapsed.

    The heading path is the chain of enclosing headings below the H1
    (["What are closing costs?"], or ["Financing", "Appraisal"] when
    nested), which becomes the chunk's prefix. A document with no
    headings at all -- a PDF or a plain .txt -- yields a single section
    with an empty path, so those keep working exactly as before apart
    from the title prefix.

    Sections with no body are dropped rather than emitted empty: a
    heading immediately followed by a sub-heading is structure, not
    content.
    """
    sections: list[tuple[list[str], str]] = []
    path: list[str] = []
    body: list[str] = []

    def flush() -> None:
        joined = " ".join(" ".join(body).split())
        if joined:
            sections.append((list(path), joined))
        body.clear()

    for line in text.splitlines():
        match = HEADING_RE.match(line.strip())
        if not match:
            body.append(line)
            continue
        flush()
        level = len(match.group(1))
        if level == 1:
            # H1 is the document title, carried separately by
            # _document_title -- it resets the path rather than joining
            # it, so chunks are not prefixed with it twice.
            path.clear()
            continue
        # H2 occupies path[0], H3 path[1], and so on: truncate to this
        # heading's own depth so a sibling replaces its predecessor
        # instead of nesting under it.
        del path[level - 2:]
        path.append(match.group(2).strip())
    flush()
    return sections


def _split_body(body: str, budget: int, overlap: int) -> list[str]:
    """Split on word boundaries, never mid-word, with `overlap` chars of
    trailing words repeated into the next piece."""
    words = body.split()
    pieces: list[str] = []
    current: list[str] = []
    length = 0
    for word in words:
        addition = len(word) + (1 if current else 0)
        if current and length + addition > budget:
            pieces.append(" ".join(current))
            carried: list[str] = []
            carried_len = 0
            for previous in reversed(current):
                if carried_len + len(previous) + 1 > overlap:
                    break
                carried.insert(0, previous)
                carried_len += len(previous) + 1
            current = carried
            length = carried_len
            addition = len(word) + (1 if current else 0)
        current.append(word)
        length += addition
    if current:
        pieces.append(" ".join(current))
    return pieces


def chunk_text(
    text: str,
    size: int = CHUNK_SIZE_CHARS,
    overlap: int = CHUNK_OVERLAP_CHARS,
    title: str = "",
) -> list[str]:
    """Structure-aware chunking: split on headings first, size-split only
    what is still too long, and prefix every chunk with
    "Title > Heading -- ".

    The blind fixed-width slicer this replaced cut mid-word and mid-
    sentence, so a chunk routinely opened with the tail of the previous
    topic and buried its own heading in the middle. That diluted the
    embedding with content about something else: on call 005 the one
    chunk answering "what are closing costs" began "e buyer what range
    is realistic, which avoids wasted viewings. ## What are closing
    costs? ..." and ranked 4th against a window of 3, so the agent said
    it had no figures. See db/ingestion/check_retrieval.py, which scores
    this against real caller questions.

    The prefix counts against `size`, so the chunk-length guarantee is
    unchanged. `title` is optional and defaults to no prefix, which
    keeps this callable as a pure text splitter.
    """
    chunks: list[str] = []
    for path, body in split_sections(text):
        prefix = " > ".join(([title] if title else []) + path)
        prefix = f"{prefix} -- " if prefix else ""
        budget = max(size - len(prefix), overlap + 1)
        chunks.extend(prefix + piece for piece in _split_body(body, budget, overlap))
    return chunks


def embed_chunks(client: genai.Client, chunks: list[str]) -> list[list[float]]:
    config = types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSIONS)
    result = client.models.embed_content(model=EMBEDDING_MODEL, contents=chunks, config=config)
    return [e.values for e in result.embeddings]


async def ingest_directory(
    directory: Path,
    source_type: str,
    tenant_id: str,
    project_id: int | None,
    property_id: int | None,
    database_url: str,
) -> int:
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    conn = await asyncpg.connect(database_url)
    await register_vector(conn)
    await conn.execute("SELECT set_config('app.tenant_id', $1, false)", tenant_id)

    total_chunks = 0
    files = [p for p in directory.iterdir() if p.suffix.lower() in (".txt", ".md", ".pdf")]
    if not files:
        print(f"No .txt/.md/.pdf files found in {directory}")

    for path in files:
        text = extract_text(path)
        chunks = chunk_text(text, title=_document_title(text, path.stem))
        if not chunks:
            print(f"  {path.name}: no extractable text, skipping")
            continue

        embeddings = embed_chunks(client, chunks)
        # strict=True: embeddings are produced one-per-chunk, so a length
        # mismatch means the embedding provider dropped data. Silently
        # truncating (zip's default) would store a partial listing.
        for content, embedding in zip(chunks, embeddings, strict=True):
            await conn.execute(
                """
                INSERT INTO knowledge_base_chunks
                    (tenant_id, project_id, property_id, source_type, source_name, content, embedding)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
                """,
                tenant_id,
                project_id,
                property_id,
                source_type,
                path.name,
                content,
                embedding,
            )
        print(f"  {path.name}: {len(chunks)} chunks ingested")
        total_chunks += len(chunks)

    await conn.close()
    return total_chunks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--source-type", required=True, choices=["faq", "policy", "brochure", "transcript", "other"])
    parser.add_argument("--project-id", type=int, default=None)
    parser.add_argument("--property-id", type=int, default=None)
    parser.add_argument("--tenant-id", default="default")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", "postgresql://localhost/propview_dev"))
    args = parser.parse_args()

    if not args.directory.is_dir():
        parser.error(f"{args.directory} is not a directory")

    total = asyncio.run(
        ingest_directory(
            args.directory, args.source_type, args.tenant_id, args.project_id, args.property_id, args.database_url
        )
    )
    print(f"Done: {total} chunks ingested.")


if __name__ == "__main__":
    main()
