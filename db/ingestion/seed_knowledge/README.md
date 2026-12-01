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

Re-running appends rather than replacing; clear prior rows first if you are
re-ingesting edited content:

```sql
DELETE FROM knowledge_base_chunks WHERE tenant_id = 'default';
```
