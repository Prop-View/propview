"""The steering-language guard, shared with db/ingestion/seed_localities.py.

Loaded from that script rather than restated here, for the reason s29
records about chunking: the seeded content and the agency's own content
must go through the *same* code, or an improvement reaches one and not
the other. Here the stakes are higher than ranking quality -- a guard
that runs on our placeholder notes but not on the notes a real agency
writes is not a guard at all.

Imported by file path because db/ingestion is a scripts directory, not
an installed package; same mechanism as knowledge_upload.py.
"""

from __future__ import annotations

import importlib.util
from functools import lru_cache
from pathlib import Path

SEED_SCRIPT = Path(__file__).resolve().parents[2] / "db" / "ingestion" / "seed_localities.py"


@lru_cache(maxsize=1)
def _seed_module():
    spec = importlib.util.spec_from_file_location("propview_seed_localities", SEED_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load locality helpers from {SEED_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def validate_locality_note(city: str, notes: str) -> None:
    """Raise if the note ranks the area instead of describing it.

    Raises SteeringLanguageError (a ValueError) with the offending terms
    named, so the caller can show the agency which words to change.
    """
    _seed_module().validate_note(city, notes)


def find_steering_terms(notes: str) -> list[str]:
    return _seed_module().find_steering_terms(notes)
