"""PV-PRIV-02 (admin part, 2026-12-11): PII masking before persistence.

Reuses services/compliance/pii_masking.mask_pii (Presidio: PERSON, phone,
email, card, SSN, bank number; addresses deliberately not masked -- see
that module). Applied to knowledge uploads with source_type='transcript'
and to leads.notes writes. Fail closed: if Presidio or its spaCy model is
missing, those writes return 503 instead of storing unmasked text.
"""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException

_COMPLIANCE_DIR = Path(__file__).resolve().parents[1] / "compliance"


@lru_cache(maxsize=1)
def _masker():
    if str(_COMPLIANCE_DIR) not in sys.path:
        sys.path.append(str(_COMPLIANCE_DIR))
    from pii_masking import mask_pii

    mask_pii("warm-up")  # loads the spaCy model now, so a missing model fails here
    return mask_pii


def mask_text(text: str) -> str:
    if not text:
        return text
    try:
        masker = _masker()
    except (ImportError, OSError, RuntimeError) as exc:
        _masker.cache_clear()
        raise HTTPException(status_code=503, detail="PII masking is unavailable") from exc
    return masker(text)
