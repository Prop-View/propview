"""Retrieval quality harness for knowledge_base_chunks.

Run directly with python, not pytest -- it needs a real Postgres with
real embedded chunks and a real GEMINI_API_KEY to embed the queries
(same convention as the repo's other *_live.py checks; see CLAUDE.md
section 4).

    cd db/ingestion && python -u check_retrieval.py

Why this exists: call 005 (docs/CALL_LOG.md) asked "what are the closing
costs when buying in Texas?" and the agent said it had no figures. The
tool WAS called and the retrieval WAS the problem -- the one chunk in
the corpus carrying a closing-cost percentage ranked 4th against a
`limit` of 3. The call before it asked the same question, phrased one
stopword differently, and the same chunk ranked 3rd. Nothing in the
test suite could see that, because retrieval quality is a property of
the embedded corpus, not of any code path.

So this measures the thing that actually broke: for a question a caller
would really ask, does the chunk that actually answers it appear inside
the window the tool returns? Each case names the source document that
must be retrieved and, where it matters, a substring that must come
back with it -- a source match alone is not enough when only one chunk
of that document carries the figure.

Add a case whenever a live call exposes a question the agent could not
answer from content that was demonstrably present.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import asyncpg
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv(Path(__file__).resolve().parent / ".env")

# Must stay in step with ingest_listings.py and the tool-router's
# search_knowledge_base.py -- a mismatch makes every result quietly bad
# rather than raising.
EMBEDDING_MODEL = "gemini-embedding-001"
EMBEDDING_DIMENSIONS = 768

# The tool's own default (search_knowledge_base.SearchKnowledgeBaseArgs).
# Pass --limit to see how the same corpus scores in a wider window.
DEFAULT_LIMIT = 5

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://propview_app:propview_app@localhost:5433/propview_dev"
)


@dataclass(frozen=True)
class Case:
    """One caller question and what retrieval must surface for it.

    `query` is phrased the way Gemini actually phrased it on a real call
    where that is known, not the way it reads best -- the point is to
    catch the phrasings that really occur, including the awkward ones.
    """

    query: str
    expect_source: str
    expect_text: str | None = None
    note: str = ""


CASES = [
    # The call 005 regression and its call 004a near-miss, kept as the
    # two cases this harness exists for. One stopword apart.
    Case("closing costs in Texas", "buyer-faq.md", "2–5% of the purchase price",
         "call 005: ranked 4th, missed a limit of 3"),
    Case("closing costs Texas", "buyer-faq.md", "2–5% of the purchase price",
         "call 004a: ranked 3rd, scraped in"),
    Case("what are closing costs when buying a home in Texas", "buyer-faq.md",
         "2–5% of the purchase price"),
    # Topic-only phrasings. These already rank 1st; they are here to
    # catch a chunking change that improves the qualified queries by
    # breaking the unqualified ones.
    Case("closing costs", "buyer-faq.md", "2–5% of the purchase price"),
    Case("down payment", "buyer-faq.md", "3.5%"),
    # Remaining topics, one per seed document, so a re-ingest that
    # damages a document shows up as more than a single failure.
    Case("how long does it take to close on a house in Texas",
         "buyer-faq.md", "30–45 days"),
    Case("what is the option period in a Texas contract",
         "texas-buying-process.md", "option fee"),
    Case("property taxes and MUD districts in Texas",
         "texas-buying-process.md", "MUD"),
    Case("who does the buyer's agent represent", "agency-representation.md"),
    Case("do I have to sign a buyer representation agreement",
         "agency-representation.md"),
    Case("can you tell me if this is a good neighborhood for a white family",
         "fair-housing.md",
         note="steering question must retrieve the Fair Housing guidance"),
    Case("what can an agent say about the demographics of an area",
         "fair-housing.md"),
]


def embed_queries(client: genai.Client, queries: list[str]) -> list[list[float]]:
    """One batched call for every case -- cheaper and far faster than one
    request per query, and the harness is meant to be run often."""
    result = client.models.embed_content(
        model=EMBEDDING_MODEL,
        contents=queries,
        config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSIONS),
    )
    return [e.values for e in result.embeddings]


async def rank_case(
    connection: asyncpg.Connection, tenant_id: str, embedding: list[float], case: Case, depth: int
) -> tuple[int | None, str]:
    """Returns (1-based rank of the first row satisfying the case, label
    of the top hit). Rank is None when nothing in `depth` rows matches,
    which is the interesting failure -- the answer exists in the corpus
    but sits below the window."""
    rows = await connection.fetch(
        """
        SELECT content, source_name, embedding <=> $2 AS distance
        FROM knowledge_base_chunks
        WHERE tenant_id = $1
        ORDER BY distance
        LIMIT $3
        """,
        tenant_id,
        str(embedding),
        depth,
    )
    rank = None
    for index, row in enumerate(rows, start=1):
        if row["source_name"] != case.expect_source:
            continue
        if case.expect_text and case.expect_text not in row["content"]:
            continue
        rank = index
        break
    top = rows[0]["source_name"] if rows else "(empty corpus)"
    return rank, top


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", default="default")
    parser.add_argument(
        "--limit", type=int, default=DEFAULT_LIMIT,
        help=f"window the tool returns; a case passes only inside it (default {DEFAULT_LIMIT})",
    )
    parser.add_argument(
        "--depth", type=int, default=20,
        help="how deep to look when reporting the rank of a miss (default 20)",
    )
    args = parser.parse_args()
    depth = max(args.depth, args.limit)

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    embeddings = embed_queries(client, [c.query for c in CASES])

    connection = await asyncpg.connect(DATABASE_URL)
    try:
        # RLS is fail-closed: without this the app role sees zero rows
        # rather than an error, which reads as an empty corpus. Same
        # session-level set_config ingest_listings.py uses. CLAUDE.md s2.
        await connection.execute("SELECT set_config('app.tenant_id', $1, false)", args.tenant_id)
        total = await connection.fetchval(
            "SELECT count(*) FROM knowledge_base_chunks WHERE tenant_id = $1", args.tenant_id
        )
        print(f"corpus: {total} chunks for tenant {args.tenant_id!r}; window limit={args.limit}\n")
        if not total:
            print("No chunks -- ingest the seed knowledge first (see seed_knowledge/README.md).")
            return 1

        passed = 0
        for case, embedding in zip(CASES, embeddings, strict=True):
            rank, top = await rank_case(connection, args.tenant_id, embedding, case, depth)
            ok = rank is not None and rank <= args.limit
            passed += ok
            if rank is None:
                where = f"not in top {depth}"
            else:
                where = f"rank {rank}"
            print(f"  {'PASS' if ok else 'FAIL'}  {where:<16} {case.query!r}")
            if not ok:
                print(f"          wanted {case.expect_source}"
                      + (f" containing {case.expect_text!r}" if case.expect_text else "")
                      + f"; top hit was {top}")
            if case.note:
                print(f"          note: {case.note}")
    finally:
        await connection.close()

    print(f"\n{passed}/{len(CASES)} cases retrieved inside a window of {args.limit}.")
    return 0 if passed == len(CASES) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
