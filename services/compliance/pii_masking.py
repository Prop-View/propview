"""
PROP-506: Automated PII masking (regex + Presidio) for transcripts stored
in the DB (interactions.transcript).

Presidio's built-in recognizers are already a regex+NLP hybrid (phone/
email/credit-card/SSN are regex-based, PERSON uses spaCy NER) -- that
combination is what the plan's "regex + Presidio" refers to, not a
separate hand-rolled layer on top.

Deliberately does NOT mask LOCATION/addresses: a property's street
address is core business data this CRM needs, not PII to hide from
ourselves. Only caller-identifying and financial info is masked.

Arabic (2026-12-17): phone, email and card masking work on Arabic text,
including Arabic-Indic digits. Names do not get the same protection:
spaCy ships no Arabic model, and the English one run over Arabic text
tagged ordinary words ("the villa") as people while missing real names.
So its guesses on Arabic script are discarded, and an Arabic name is
masked only where the speaker introduces it ("my name is ...",
"Mr ..."). A name said any other way is stored unmasked -- a recorded
gap, see COMPLIANCE_AND_ESCALATION.md.

This file is copied on its own into the admin-api image, so it must not
import sibling modules.
"""

from __future__ import annotations

import re

from presidio_analyzer import AnalyzerEngine, RecognizerResult
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_anonymizer import AnonymizerEngine

DEFAULT_ENTITIES = ["PERSON", "PHONE_NUMBER", "EMAIL_ADDRESS", "CREDIT_CARD", "US_SSN", "US_BANK_NUMBER", "EMIRATES_ID"]

# 784, birth year, seven digits, check digit; dashes or spaces optional.
_EMIRATES_ID_RE = re.compile(r"(?<!\d)[7٧][8٨][4٤][\s-]?\d{4}[\s-]?\d{7}[\s-]?\d(?!\d)")

_ARABIC_WORD = r"[\u0621-\u065F\u0670-\u06D3]+"
_ARABIC_LETTER_RE = re.compile(r"[\u0621-\u064A]")
_ARABIC_NAME_INTRO_RE = re.compile(
    r"(?<![\u0621-\u065F])(?:[وف]?[إا]سم[يى]|الاسم|معا?ك|"
    r"(?:ال)?سيد(?:ة|ه)?|(?:ال)?[أا]ستاذ(?:ة|ه)?|(?:ال)?دكتور(?:ة|ه)?)\s+"
    rf"((?:{_ARABIC_WORD}\s+){{0,3}}{_ARABIC_WORD})"
)
# Words that end a name when someone keeps talking after giving it.
_NOT_A_NAME = re.compile(
    r"^(?:من|في|على|عن|هو|هي|هل|بس|لكن|يا|أنا|انا|حاب|حابة|عندي|هنا|ممكن|لو|إذا|اذا|كامل|الكامل|"
    r"[أا]بحث|[أا]ريد|[أا]بغى|[أا]بي|بدي|[أا]تصل|متصل|متصلة|"
    r"و(?!ليد$|ائل$|سام$|فاء$|داد$|سيم$|جدي$|هبة$|رد$).*)$"
)
_MAX_NAME_WORDS = 3


def _arabic_name_spans(text: str) -> list[tuple[int, int]]:
    spans = []
    for match in _ARABIC_NAME_INTRO_RE.finditer(text):
        start = end = match.start(1)
        for count, word in enumerate(re.finditer(_ARABIC_WORD, match.group(1))):
            if count == _MAX_NAME_WORDS or _NOT_A_NAME.match(word.group(0)):
                break
            end = match.start(1) + word.end()
        if end > start:
            spans.append((start, end))
    return spans


_analyzer: AnalyzerEngine | None = None
_anonymizer: AnonymizerEngine | None = None


def _get_analyzer() -> AnalyzerEngine:
    global _analyzer
    if _analyzer is None:
        config = {"nlp_engine_name": "spacy", "models": [{"lang_code": "en", "model_name": "en_core_web_sm"}]}
        nlp_engine = NlpEngineProvider(nlp_configuration=config).create_engine()
        _analyzer = AnalyzerEngine(nlp_engine=nlp_engine)
    return _analyzer


def _get_anonymizer() -> AnonymizerEngine:
    global _anonymizer
    if _anonymizer is None:
        _anonymizer = AnonymizerEngine()
    return _anonymizer


def mask_pii(text: str, entities: list[str] | None = None) -> str:
    """Returns text with PII replaced by <ENTITY_TYPE> placeholders."""
    if not text:
        return text
    wanted = entities or DEFAULT_ENTITIES
    results = _get_analyzer().analyze(text=text, language="en", entities=wanted)
    results = [
        result for result in results
        if result.entity_type != "PERSON" or not _ARABIC_LETTER_RE.search(text[result.start : result.end])
    ]
    if "PERSON" in wanted:
        results += [RecognizerResult("PERSON", start, end, 0.9) for start, end in _arabic_name_spans(text)]
    if "EMIRATES_ID" in wanted:
        # Score 1.0 so it wins over the bank-number and card recognizers,
        # which also match fifteen plain digits.
        results += [
            RecognizerResult("EMIRATES_ID", match.start(), match.end(), 1.0)
            for match in _EMIRATES_ID_RE.finditer(text)
        ]
    return _get_anonymizer().anonymize(text=text, analyzer_results=results).text
