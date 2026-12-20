"""
Shared helpers for matching Arabic transcript text.

Arabic speech transcripts spell the same word several ways (with or
without vowel marks, hamza, or the dotted/undotted final letters), so
every Arabic pattern in guardrails.py and fair_housing_filter.py is
written against `normalize_arabic()` output and never against raw text.
"""

from __future__ import annotations

import re
import unicodedata

_ARABIC_LETTER_RE = re.compile(r"[\u0621-\u064A\u066E-\u06D3]")
_LATIN_LETTER_RE = re.compile(r"[A-Za-z]")
# Vowel marks, superscript alef, and tatweel (the stretching character).
_MARKS_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u0640]")
_FOLD = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ى": "ي", "ئ": "ي", "ؤ": "و",
    "ة": "ه",
    # Persian/Urdu letter forms some transcribers emit for Arabic speech.
    "ک": "ك", "ی": "ي",
})

# One-letter prefixes Arabic glues onto a noun (and, so, with, to, like)
# plus the article. Placed before a noun alternation in a pattern.
NOUN_PREFIX = r"(?:[وف]?(?:[بكل]?ال|لل|[بكل])?)"


def has_arabic(text: str) -> bool:
    return bool(_ARABIC_LETTER_RE.search(text or ""))


def normalize_arabic(text: str) -> str:
    """Fold spelling variants. NOT length-preserving: use it to match,
    never to compute spans in the original text."""
    text = unicodedata.normalize("NFKC", text or "")
    return _MARKS_RE.sub("", text).translate(_FOLD)


def dominant_language(text: str) -> str | None:
    """'ar' or 'en' by which script most letters use; None without letters
    (digits, punctuation), so a caller reading a number changes nothing."""
    arabic = len(_ARABIC_LETTER_RE.findall(text or ""))
    latin = len(_LATIN_LETTER_RE.findall(text or ""))
    if not arabic and not latin:
        return None
    return "ar" if arabic >= latin else "en"
