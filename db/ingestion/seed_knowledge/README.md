# Seed knowledge base content

**⚠️ SYNTHETIC PLACEHOLDER CONTENT — NOT LEGAL ADVICE, NOT CLIENT-READY.**

These documents exist so `knowledge_base_chunks` is non-empty and the
`search_knowledge_base` tool has something real to retrieve during
development and demos. They were drafted by an AI assistant as
*structurally representative* starter content, not sourced from or
reviewed against any authoritative legal text.

**Before any real pilot agency uses this system, every file here must be
replaced with that agency's own reviewed material.** An agent confidently
reciting unreviewed legal or regulatory content to a real caller is a
liability, not a feature — especially for Fair Housing, where the whole
point of `services/compliance/` is that getting this wrong has legal
consequences.

The warning lives here and *not* inside the content files on purpose: the
ingester chunks and embeds whole file bodies, so a banner inside one would
become a retrievable chunk the agent could read aloud to a caller.

## What's here

| File | `source_type` | Covers |
|---|---|---|
| `policy/fair-housing.md` | policy | Protected classes, steering, what an agent must not say |
| `policy/agency-representation.md` | policy | Who represents whom in a Texas transaction |
| `faq/texas-buying-process.md` | faq | Option period, earnest money, closing sequence |
| `faq/buyer-faq.md` | faq | Financing, pre-approval, common cost questions |

## Ingesting

`ingest_listings.py` takes one `--source-type` per run and reads a single
directory non-recursively, so this is two commands, not one:

```bash
cd db/ingestion
python ingest_listings.py seed_knowledge/policy --source-type policy --tenant-id default
python ingest_listings.py seed_knowledge/faq    --source-type faq    --tenant-id default
```

Pointing it at `seed_knowledge/` itself would ingest this README and
mislabel everything as one type — don't.

Chunks at ~500 chars and embeds each with `gemini-embedding-001` at
`output_dimensionality=768`. That model/dimension pairing **must** stay in
sync with `services/tool-router/tools/search_knowledge_base.py` — a
mismatch silently returns poor matches rather than erroring.

## Write the H1 so it names the market

Chunks are split on markdown headings and each one is prefixed with
`Document title > Heading -- `, so a document's H1 is embedded into every
chunk that comes from it. That makes the H1 the cheapest retrieval lever
there is, and it is load-bearing when a caller qualifies a question by
place.

Measured on this corpus with `check_retrieval.py`. "How long does it take
to close on a house **in Texas**" is answered only by `buyer-faq.md`,
which did not contain the word "Texas" anywhere — so the Texas-saturated
`texas-buying-process.md` won every slot and the right chunk sat at
**rank 5**, outside the window. Changing that file's H1 from `# Common
buyer questions` to `# Common buyer questions — buying a home in Texas`
moved it to **rank 1**, and took the suite from 11/12 to **12/12 inside a
window of 3**.

So: title each document with the market it applies to, especially
general-purpose FAQs whose body text never names the place. An agency
operating in more than one market should keep **one document per
jurisdiction** with the jurisdiction in the H1, rather than one combined
file — otherwise "closing costs in Oklahoma" and "closing costs in Texas"
compete for the same chunks and the embedding alone will not reliably tell
them apart.

Two things not built, flagged here because this is where they would bite:
hybrid lexical+vector search (a literal match on "Oklahoma" is exact where
an embedding only approximates), and an explicit jurisdiction column to
filter on. Either is the real answer at multi-market scale; the H1
convention is what works today.

Re-running appends rather than replacing; clear prior rows first if you are
re-ingesting edited content:

```sql
DELETE FROM knowledge_base_chunks WHERE tenant_id = 'default';
```
