"""Load per-tenant locality colour (db/migrations/017_localities.sql).

Run directly with python, not pytest (CLAUDE.md s4 -- it needs a real
database):

    cd db/ingestion
    python -u seed_localities.py --tenant-id default
    python -u seed_localities.py --tenant-id default --check-only

Re-running upserts by (tenant_id, city, state), so editing a note and
re-running replaces it rather than appending -- deliberately unlike
ingest_listings.py, because there is exactly one note per city and a
stale second copy would be a coin flip at call time.

WHAT GOES IN A NOTE
-------------------
One or two short, spoken-length, *factual* sentences about the place: a
landmark, the geography, a big employer, what the town is known for.
The agent reads these aloud mid-conversation, so write them the way a
person would say them, not the way a brochure would.

WHAT MUST NOT
-------------
Any judgement about the area as a place to live. "Lovely area", "safe",
"family-friendly", "good schools", "up-and-coming", "desirable" are the
textbook Fair Housing steering proxies -- restricted precisely because
they track demographics rather than describe a place. STEERING_TERMS
below refuses to load a note containing one.

That refusal is the whole point of putting this in a table instead of
the prompt: a guard can be applied to data, and cannot be applied to a
model's improvisation.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from pathlib import Path

import asyncpg
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://propview_app:devpassword@localhost:5433/propview_dev"
)

# Evaluative language about an area. Matched as whole words, case
# insensitively, against a note before it is written.
#
# "good schools" and "safe" are here for the same reason the Fair
# Housing filter has them nowhere: this is the *agent's own* speech, not
# a caller's question. A caller may ask anything; the agent ranking a
# neighbourhood is the thing that steers.
STEERING_TERMS = [
    "safe", "unsafe", "safest", "crime", "crime-free", "low crime",
    "good school", "great school", "best school", "top school", "school rating",
    "family-friendly", "family friendly", "good for families", "great for families",
    "lovely area", "lovely neighborhood", "lovely neighbourhood",
    "nice area", "nice neighborhood", "nice neighbourhood",
    "good area", "great area", "good neighborhood", "great neighborhood",
    "good neighbourhood", "great neighbourhood", "bad area", "rough area",
    "up-and-coming", "up and coming", "desirable", "undesirable",
    "exclusive", "prestigious", "affluent", "wealthy", "poor", "low-income",
    "quiet neighborhood", "quiet neighbourhood",
    "right kind of", "people like you", "your kind of",
    "demographic", "demographics", "diverse", "diversity", "ethnic", "racial",
]


class SteeringLanguageError(ValueError):
    """A note that ranks an area rather than describing it."""


def find_steering_terms(note: str) -> list[str]:
    lowered = note.lower()
    return [term for term in STEERING_TERMS if re.search(rf"\b{re.escape(term)}\b", lowered)]


def validate_note(city: str, note: str) -> None:
    found = find_steering_terms(note)
    if found:
        raise SteeringLanguageError(
            f"{city}: note contains steering language {found!r}. "
            f"Describe the place, do not rank it as somewhere to live."
        )
    # The agent speaks these aloud in a turn that is already short by
    # design ("one or two sentences"). A paragraph here would blow that.
    if len(note) > 320:
        raise SteeringLanguageError(f"{city}: note is {len(note)} chars; keep it under 320 to stay speakable.")


# Austin/Dallas-metro, matching the cities in the seeded `properties`
# dataset. Synthetic-but-true placeholder content for testing, the same
# status as seed_knowledge/ -- a real agency replaces this with its own.
SEED_LOCALITIES: list[tuple[str, str, str]] = [
    ("Austin", "TX", "Austin's the state capital and sits right on the Colorado River. It's the live music hub of Texas, and a lot of the big tech employers are out along the 183 corridor."),
    ("Round Rock", "TX", "Round Rock is just north of Austin up I-35. Dell's headquarters is there, and Round Rock Donuts is the thing people drive in for."),
    ("Georgetown", "TX", "Georgetown has one of the best-preserved Victorian courthouse squares in Texas, and the San Gabriel River runs right through it."),
    ("Cedar Park", "TX", "Cedar Park sits in the Hill Country northwest of Austin, close to Lake Travis, and it's where the Texas Stars play."),
    ("Pflugerville", "TX", "Pflugerville is northeast of Austin, built around Lake Pflugerville, with an easy run into town on the 130 toll."),
    ("Dallas", "TX", "Dallas is the biggest city in North Texas. The Arts District downtown is the largest urban arts district in the country, and DFW airport is right next door."),
    ("Plano", "TX", "Plano is north of Dallas and headquarters for a lot of large corporations -- Toyota's North American head office is there."),
    ("Frisco", "TX", "Frisco is at the north end of the Dallas metro. The Dallas Cowboys train there at The Star, and the PGA moved its headquarters in a few years back."),
    ("Irving", "TX", "Irving sits between Dallas and the airport. Las Colinas is there, with the Mustangs sculpture and the canal walk."),
    ("McKinney", "TX", "McKinney is at the northern edge of the metro, built around a historic downtown square that's still the centre of town."),
]


async def seed(tenant_id: str, rows: list[tuple[str, str, str]], database_url: str) -> int:
    conn = await asyncpg.connect(database_url)
    try:
        # RLS is fail-closed: without this the app role sees and writes
        # nothing, and reports no error while doing it (s2).
        await conn.execute("SELECT set_config('app.tenant_id', $1, false)", tenant_id)
        written = 0
        for city, state, note in rows:
            await conn.execute(
                """
                INSERT INTO localities (tenant_id, city, state, notes)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (tenant_id, lower(city), coalesce(state, ''))
                DO UPDATE SET notes = EXCLUDED.notes, updated_at = now()
                """,
                tenant_id,
                city,
                state,
                note,
            )
            written += 1
        return written
    finally:
        await conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", default="default")
    parser.add_argument("--database-url", default=DATABASE_URL)
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Validate the notes and exit without touching the database.",
    )
    args = parser.parse_args()

    failures = []
    for city, _state, note in SEED_LOCALITIES:
        try:
            validate_note(city, note)
        except SteeringLanguageError as exc:
            failures.append(str(exc))
    if failures:
        for failure in failures:
            print(f"REJECTED  {failure}")
        return 1
    print(f"{len(SEED_LOCALITIES)} notes validated: no steering language.")

    if args.check_only:
        return 0

    written = asyncio.run(seed(args.tenant_id, SEED_LOCALITIES, args.database_url))
    print(f"wrote {written} localities for tenant {args.tenant_id!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
