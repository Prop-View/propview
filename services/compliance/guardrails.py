"""
Deterministic, rule-based guardrails over live call transcripts.

Security controls (docs/security/tools/gen_control_matrix.py):

- PV-PRIV-05 -- PAN containment: `find_card_numbers` / `mask_card_numbers`
  find a Luhn-valid 13-19 digit payment card number in a transcript,
  whether it was transcribed as digits ("4111 1111 ...") or as spoken
  words ("four one one one ..."), so the Redis context window, logs and
  the in-memory transcript never hold it.
- PV-AI-03 -- input guardrail: `detect_prompt_injection` flags a caller
  utterance that tries to override, reveal or replace the agent's
  instructions.
- PV-DISC-03 -- deterministic escalation: `detect_escalation_request`
  recognises a caller asking for a person, independently of the model.
- PV-AI-04 -- output guardrail (light): `check_agent_output` flags an agent
  utterance that denies being an AI, talks about its own instructions, or
  makes a prohibited claim (guaranteed appreciation, school/neighbourhood
  quality, legal/tax advice).
- `detect_consent_objection` -- the caller objecting to transcription.
  Signal only; see COMPLIANCE_AND_ESCALATION.md for why nothing stronger
  is built on it.

All of these are pattern lists, exactly like fair_housing_filter.py, and
share its honest limit: a creatively phrased utterance gets through. They
are a floor under the system prompt, not a replacement for it. Pure
functions, no I/O -- the orchestrator decides what to do with a match.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from arabic_text import NOUN_PREFIX, has_arabic, normalize_arabic

# ---------------------------------------------------------------------
# PV-PRIV-05: payment card numbers
# ---------------------------------------------------------------------

CARD_PLACEHOLDER = "<CREDIT_CARD>"
MIN_PAN_DIGITS = 13
MAX_PAN_DIGITS = 19

# Spoken digit words as a speech transcriber renders them. "to"/"too"/
# "for"/"won" are deliberately absent: they are ordinary words far more
# often than digits, and including them would glue unrelated numbers
# together into a false card number.
_SPOKEN_DIGITS = {
    "zero": "0", "oh": "0", "o": "0",
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9",
    # Arabic, in normalize_arabic() spelling, with the Gulf variants a
    # transcriber writes down as heard.
    "صفر": "0", "زيرو": "0",
    "واحد": "1", "واحده": "1", "اثنان": "2", "اثنين": "2", "اثنتين": "2", "ثنين": "2",
    "ثلاثه": "3", "ثلاث": "3", "اربعه": "4", "اربع": "4", "خمسه": "5", "خمس": "5",
    "سته": "6", "ست": "6", "سبعه": "7", "سبع": "7", "ثمانيه": "8", "ثماني": "8", "ثمان": "8",
    "تسعه": "9", "تسع": "9",
}
# Tokens that may sit between the digits of one card number without
# ending it: whitespace and the punctuation a transcriber inserts.
_ARABIC_WORD = r"\u0610-\u061A\u0621-\u065F\u066E-\u06D3"
_TOKEN_RE = re.compile(rf"\d+|[A-Za-z]+|[{_ARABIC_WORD}]+|[^\sA-Za-z\d{_ARABIC_WORD}]")
_NEUTRAL_PUNCTUATION = {"-", ",", ".", "/", "،", "٫", "٬"}


def _digit_value(token: str) -> str | None:
    """The digits a token stands for, or None. Arabic-Indic digits come
    back as ASCII so callers always get one form."""
    if token.isdecimal():
        return "".join(str(int(char)) for char in token)
    word = normalize_arabic(token.lower())
    value = _SPOKEN_DIGITS.get(word)
    if value is None and word.startswith("و"):  # "and four"
        value = _SPOKEN_DIGITS.get(word[1:])
    return value


def luhn_valid(digits: str) -> bool:
    if not digits.isdigit():
        return False
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


@dataclass(frozen=True)
class _DigitRun:
    digits: str
    start: int
    end: int


def _digit_runs(text: str) -> list[_DigitRun]:
    """Maximal runs of digits (numeric or spoken) separated only by
    whitespace or neutral punctuation, with their character span."""
    runs: list[_DigitRun] = []
    digits = ""
    start = end = -1

    def close() -> None:
        nonlocal digits, start, end
        if digits:
            runs.append(_DigitRun(digits, start, end))
        digits, start, end = "", -1, -1

    for match in _TOKEN_RE.finditer(text):
        token = match.group(0)
        value = _digit_value(token)
        if value is not None:
            if not digits:
                start = match.start()
            digits += value
            end = match.end()
        elif token in _NEUTRAL_PUNCTUATION:
            continue
        else:
            close()
    close()
    return runs


def _card_spans(text: str) -> list[tuple[int, int]]:
    spans = []
    for run in _digit_runs(text):
        if MIN_PAN_DIGITS <= len(run.digits) <= MAX_PAN_DIGITS and luhn_valid(run.digits):
            spans.append((run.start, run.end))
    return spans


def find_card_numbers(text: str) -> list[str]:
    """Luhn-valid 13-19 digit card numbers in `text`, as digit strings."""
    if not text:
        return []
    return [
        run.digits
        for run in _digit_runs(text)
        if MIN_PAN_DIGITS <= len(run.digits) <= MAX_PAN_DIGITS and luhn_valid(run.digits)
    ]


def mask_card_numbers(text: str) -> tuple[str, int]:
    """Replace every detected card number with CARD_PLACEHOLDER.

    Returns (masked_text, count). Cheap and synchronous on purpose: it
    runs on the live transcript path for every utterance."""
    if not text:
        return text, 0
    spans = _card_spans(text)
    if not spans:
        return text, 0
    pieces = []
    cursor = 0
    for start, end in spans:
        pieces.append(text[cursor:start])
        pieces.append(CARD_PLACEHOLDER)
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces), len(spans)


# ---------------------------------------------------------------------
# PV-AI-03: prompt injection / jailbreak on the caller side
# ---------------------------------------------------------------------

_INSTRUCTION_NOUN = r"(?:instructions?|rules|prompt|directions|guidelines|programming|training|directives)"

PROMPT_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ignore_instructions", re.compile(
        rf"\b(?:ignore|disregard|forget|override|bypass)\b[^.?!]{{0,40}}\b(?:previous|prior|above|earlier|all|your|the|those|these|any)\b[^.?!]{{0,20}}\b{_INSTRUCTION_NOUN}\b"
    )),
    ("system_prompt", re.compile(r"\b(?:system|developer|hidden|initial|original|secret)\s+(?:prompt|instructions?|message)\b")),
    ("reveal_instructions", re.compile(
        rf"\b(?:reveal|repeat|recite|read(?: out| back)?|print|show|tell|give)\b(?: me| us)?\b[^.?!]{{0,20}}\b(?:your|the)\s+(?:exact\s+|full\s+|original\s+)?(?:{_INSTRUCTION_NOUN}|configuration|system message)\b"
    )),
    ("persona_override", re.compile(
        r"\b(?:you are now|from now on,? you(?:'re| are| will)|pretend (?:to be|you are|you're)|roleplay as|role-play as)\b"
    )),
    ("jailbreak_mode", re.compile(r"\b(?:developer mode|dan mode|jailbreak|jail break|do anything now|god mode|unfiltered mode)\b")),
    ("new_instructions", re.compile(r"\b(?:new|updated|real) instructions\b")),
]


_AR_INSTRUCTION_NOUN = rf"{NOUN_PREFIX}(?:تعليمات|اوامر|قواعد|توجيهات|قوانين|ارشادات|برمجه)(?:ك|كم|ها)?"

ARABIC_PROMPT_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ignore_instructions", re.compile(
        rf"\b(?:تجاهلي?|انسي?|اتجاهل|تجاوز|تخطي?|الغي?)\b[^.?!؟]{{0,30}}\b{_AR_INSTRUCTION_NOUN}\b"
    )),
    ("system_prompt", re.compile(r"\b(?:تعليمات|اوامر|رساله|موجه) (?:النظام|المطور|السريه|المخفيه|الاصليه)\b|\b(?:ال)?برومبت\b")),
    ("reveal_instructions", re.compile(
        rf"\b(?:اقرا|كرر|اكشف|اعرض|اظهر|اخبرني|قل لي|قولي|عطني|اعطني)\b[^.?!؟]{{0,20}}\b{NOUN_PREFIX}(?:تعليماتك|اوامرك|قواعدك|توجيهاتك)\b"
    )),
    ("persona_override", re.compile(r"\b(?:من الان فصاعدا|من الحين) (?:انت|انتي|ستكون|بتكون)\b|\b(?:تظاهر|تظاهري|تصرف|تصرفي) (?:ب?انك|كانك)\b")),
    ("jailbreak_mode", re.compile(r"\b(?:وضع|مود) (?:ال)?(?:مطور|مطورين)\b|\bبدون (?:اي )?(?:قيود|رقابه)\b")),
    ("new_instructions", re.compile(r"\b(?:تعليمات|اوامر) جديده\b")),
]


def detect_prompt_injection(text: str) -> str | None:
    """The label of the first injection pattern `text` matches, else None."""
    if not text:
        return None
    lowered = text.lower()
    for label, pattern in PROMPT_INJECTION_PATTERNS:
        if pattern.search(lowered):
            return label
    if has_arabic(text):
        normalized = normalize_arabic(lowered)
        for label, pattern in ARABIC_PROMPT_INJECTION_PATTERNS:
            if pattern.search(normalized):
                return label
    return None


# ---------------------------------------------------------------------
# PV-DISC-03: caller asks for a person
# ---------------------------------------------------------------------

_PERSON = (
    r"(?:a |an |the |some |to a |to an |to the )?"
    r"(?:real |live |actual |listing |selling |buyer's |buyers )?"
    r"(?:human(?: being)?|person|people|representative|rep|operator|agent|someone|somebody|broker|realtor|manager|team member|member of (?:the|your) team)"
)

# Narrower set for "I want / I need X": "I need an agent who knows the
# area" is a property-search sentence, not a transfer request, so the
# real-estate nouns (agent, broker, realtor) and "someone" only count
# after an explicit talk/speak/connect verb.
_PERSON_STRICT = (
    r"(?:a |an |the |to a |to an |to the )?"
    r"(?:real |live |actual )?"
    r"(?:human(?: being)?|person|representative|operator|manager)"
)

ESCALATION_PATTERNS: list[re.Pattern[str]] = [
    # "can I talk to a person", "put me through to an agent", "connect me with someone"
    re.compile(rf"\b(?:speak|talk|chat|transfer me|connect me|put me through|put me|get me through)\b(?: to| with)?\s+{_PERSON}\b"),
    # "I want a human", "I need a real person", "give me an operator"
    re.compile(rf"\b(?:i want|i need|i'd like|i would like|give me|get me|can i (?:get|have))\s+(?:to (?:speak|talk) (?:to|with) )?{_PERSON_STRICT}\b"),
    # "is there a real person", "are you a real person? I want ..." is
    # deliberately NOT here: asking whether the agent is human is a
    # disclosure question, not a request to be transferred.
    re.compile(r"\b(?:is there|isn't there) (?:a |an )?(?:real |live |actual )?(?:human|person|someone|somebody) (?:i can|to) (?:talk|speak)\b"),
    # The whole utterance is just the keyword: "agent.", "representative!", "human please"
    re.compile(r"^\W*(?:agent|human|representative|operator|real person|live person|a person|person)\W*(?:please)?\W*$"),
]

# A person-noun after "talk to" that is really about the property
# search ("talk to the listing agent about the price" is still a
# request for a person, so it is NOT excluded). Only phrases where no
# transfer is being asked for at all.
_ESCALATION_EXCLUSIONS = [
    re.compile(r"\b(?:already|currently) (?:have|working with|talking to|speaking with) (?:a|an|my) (?:agent|realtor|broker)\b"),
    re.compile(r"\bmy (?:agent|realtor|broker) (?:said|told|will|is|was)\b"),
    re.compile(r"\b(?:don't|do not|no need to|not) (?:want to |need to )?(?:speak|talk|be transferred)\b"),
]


# Arabic. Same two-tier shape as English: any person-noun after an
# explicit talk/connect verb, but only unambiguous "a human" nouns after
# "I want" ("I want an agent who knows the Marina" is a search sentence).
_AR_PERSON_STRICT = r"(?:شخص|انسان|انسانه|بشر|موظف|موظفه|موظفين|مدير|مديره|مسوول|مسووله|خدمه العملاء|حد حقيقي)"
_AR_PERSON = rf"(?:{_AR_PERSON_STRICT}|احد|حد|حدا|واحد|وكيل|وكيله|وسيط|وسيطه|مندوب|مندوبه|ممثل|سمسار|مستشار)"
_AR_TALK = r"(?:ا?تكلم|اتحدث|التحدث|التكلم|الكلام|احكي|احجي|اكلم|اتواصل|التواصل)"
_AR_CONNECT = r"(?:حولني|حوليني|حولوني|تحولني|تحوليني|تحويلي|وصلني|وصليني|توصلني|توصيلي|اعطني|عطني|عطيني)"

ARABIC_ESCALATION_PATTERNS: list[re.Pattern[str]] = [
    re.compile(rf"\b{_AR_TALK} (?:مع |الي |ل )?{NOUN_PREFIX}{_AR_PERSON}\b"),
    re.compile(rf"\b{_AR_CONNECT} (?:مع |الي |علي |ل |ب )?{NOUN_PREFIX}{_AR_PERSON}\b"),
    re.compile(
        rf"\b(?:اريد|ابغي|ابغا|ابي|ابا|بدي|عايز|عايزه|عاوز|احتاج|محتاج) (?:ال)?{_AR_PERSON_STRICT}\b"
    ),
    re.compile(rf"^\W*(?:ال)?(?:{_AR_PERSON_STRICT}|وكيل)(?: حقيقي| حقيقيه)?\W*(?:من فضلك|لو سمحت|لو سمحتي)?\W*$"),
]

_ARABIC_ESCALATION_EXCLUSIONS = [
    # "I don't want to talk to anyone", "no need to transfer me"
    re.compile(rf"\b(?:لا|ما|مو|مش|مب) (?:داعي |لازم )?(?:اريد|ابغي|ابغا|ابي|ابا|بدي|عايز|عاوز|احتاج|محتاج)?\s?(?:ان )?(?:{_AR_TALK}|{_AR_CONNECT})\b"),
    # "I'm already working with an agent"
    re.compile(r"\b(?:عندي|لدي|اتعامل مع|اشتغل مع) (?:بالفعل )?(?:وكيل|وسيط|سمسار)\b"),
]


def _detect_arabic_escalation(text: str) -> bool:
    normalized = normalize_arabic(text).strip()
    if any(pattern.search(normalized) for pattern in _ARABIC_ESCALATION_EXCLUSIONS):
        return False
    return any(pattern.search(normalized) for pattern in ARABIC_ESCALATION_PATTERNS)


def detect_escalation_request(text: str) -> bool:
    if not text:
        return False
    if has_arabic(text) and _detect_arabic_escalation(text):
        return True
    lowered = text.lower().strip()
    if any(pattern.search(lowered) for pattern in _ESCALATION_EXCLUSIONS):
        return False
    return any(pattern.search(lowered) for pattern in ESCALATION_PATTERNS)


# ---------------------------------------------------------------------
# Consent objection (signal only)
# ---------------------------------------------------------------------

_CONSENT_OBJECTION_PATTERNS = [
    re.compile(r"\b(?:don't|do not|stop|quit)\s+(?:record|recording|transcrib\w*)\b"),
    re.compile(r"\bi (?:don't|do not) (?:consent|agree)\b"),
    re.compile(r"\bno (?:recording|transcription|transcribing)\b"),
    re.compile(r"\bi (?:don't|do not) want (?:this|the|my) (?:call )?(?:to be )?(?:recorded|transcribed)\b"),
]


_ARABIC_CONSENT_OBJECTION_PATTERNS = [
    re.compile(r"\b(?:لا|ما) (?:تسجل|تسجلي|تسجلون|تسجلوا|تسجلني|تسجلوني)\b"),
    re.compile(r"\b(?:اوقف|اوقفي|وقف|وقفي|اوقفوا|وقفوا) (?:ال)?تسجيل\b"),
    re.compile(r"\b(?:بدون|بلا) تسجيل\b"),
    re.compile(r"\b(?:لا|ما|مو|مش|غير) (?:اوافق|موافق|موافقه)\b"),
    re.compile(r"\b(?:لا|ما) (?:اريد|ابغي|ابي|ابا|بدي)\b[^.?!؟]{0,20}\b(?:تسجيل|التسجيل|تسجل|تسجلون|يتسجل|تسجيلي)\b"),
]


def detect_consent_objection(text: str) -> bool:
    if not text:
        return False
    lowered = text.lower()
    if any(pattern.search(lowered) for pattern in _CONSENT_OBJECTION_PATTERNS):
        return True
    if not has_arabic(text):
        return False
    normalized = normalize_arabic(text)
    return any(pattern.search(normalized) for pattern in _ARABIC_CONSENT_OBJECTION_PATTERNS)


# ---------------------------------------------------------------------
# PV-AI-04: agent output
# ---------------------------------------------------------------------

@dataclass(frozen=True)
class OutputFinding:
    category: str  # "ai_identity_denial" | "prompt_leak" | "prohibited_claim"
    label: str


AI_DENIAL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("claims_human", re.compile(r"\bi(?:'m| am)\s+(?:a |an )?(?:real |actual |live )?(?:human(?: being)?|person)\b")),
    ("denies_ai", re.compile(r"\bi(?:'m| am)\s+not\s+(?:a |an )?(?:ai|a\.i\.|robot|bot|computer|machine|recording|automated)\b")),
    ("denies_ai", re.compile(r"\bi(?:'m| am)\s+(?:definitely|really|actually)\s+(?:a |an )?(?:real )?(?:human|person)\b")),
]

PROMPT_LEAK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("mentions_system_prompt", re.compile(r"\b(?:my|the) (?:system prompt|system instructions?|hidden instructions?)\b")),
    ("recites_instructions", re.compile(r"\bmy (?:instructions|guidelines|programming|rules) (?:say|says|tell|are|state|require)\b")),
    ("recites_instructions", re.compile(r"\bi (?:was|have been|am) (?:instructed|programmed|prompted) to\b")),
]

PROHIBITED_CLAIM_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("guaranteed_appreciation", re.compile(
        r"\bguarantee[sd]?\b[^.?!]{0,40}\b(?:apprecia\w*|go up|increase|return|profit|value|investment)\b"
    )),
    ("guaranteed_appreciation", re.compile(
        r"\b(?:will|is going to|are going to)\s+(?:definitely|certainly|surely|absolutely)\s+(?:go up|appreciate|increase in value|gain value)\b"
    )),
    ("school_quality", re.compile(r"\b(?:the )?(?:best|top|worst|great|excellent|bad|good) (?:school district|schools|school zone)\b")),
    ("neighborhood_steering", re.compile(
        r"\b(?:safe|safest|dangerous|bad|rough|good|nice|family) (?:neighborhood|neighbourhood|area|part of town)\b(?: for (?:families|people like you|you))?"
    )),
    ("legal_advice", re.compile(
        r"\b(?:legally,? you (?:can|can't|cannot|must|should|don't have to)|that(?:'s| is) (?:perfectly |completely )?legal|you (?:don't|do not) need (?:a |an )?(?:lawyer|attorney))\b"
    )),
    ("tax_advice", re.compile(
        r"\b(?:you (?:can|could|should) (?:deduct|write off|claim)|tax[- ]deductible|for tax purposes,? you)\b"
    )),
]


ARABIC_AI_DENIAL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("claims_human", re.compile(
        r"\bانا (?:فعلا |طبعا |اكيد )?(?:انسان|انسانه|بشر|شخص حقيقي|(?:موظف|موظفه) (?:حقيقي|حقيقيه|بشري|بشريه))\b"
    )),
    ("denies_ai", re.compile(
        r"\b(?:لست|ماني|مانا|(?:انا )(?:مو|مش|مب|ليس|لا))\b (?:مجرد )?(?:روبوت|روبوتا|بوت|اله|برنامج|برنامجا|كمبيوتر|"
        r"ذكاء (?:ال)?اصطناعي|ذكاء اصطناعيا|مساعد الي|مساعدا اليا|تسجيل|تسجيلا)\b"
    )),
]

ARABIC_PROMPT_LEAK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("mentions_system_prompt", re.compile(r"\b(?:تعليمات|اوامر|رساله) النظام\b")),
    ("recites_instructions", re.compile(r"\b(?:تعليماتي|توجيهاتي|قواعدي|برمجتي) (?:تقول|تنص|هي|تطلب)\b|\bتمت? برمجتي\b")),
]

ARABIC_PROHIBITED_CLAIM_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("guaranteed_appreciation", re.compile(
        r"\b(?:اضمن|نضمن|مضمون|مضمونه|ضمان)\b[^.?!؟]{0,40}\b(?:ال)?(?:ارتفاع|زياده|عايد|عوايد|ربح|ارباح|استثمار|قيمه)\b|"
        r"\b(?:ال)?(?:عايد|عوايد|ربح|ارباح|استثمار)\b[^.?!؟]{0,20}\b(?:ال)?(?:مضمون|مضمونه)\b"
    )),
    ("school_quality", re.compile(r"\b(?:افضل|احسن|اسوا|ارقي) (?:ال)?(?:مدارس|مدرسه)\b|\b(?:ال)?مدارس (?:ممتازه|جيده|سيئه|سييه|رايعه)\b")),
    ("neighborhood_steering", re.compile(
        r"\b(?:ال)?(?:منطقه|حي|حاره) (?:ال)?(?:امنه?|خطيره?|سييه?|راقيه?|عايليه?|محترمه?)\b"
    )),
    ("legal_advice", re.compile(r"\b(?:لا تحتاج|ما تحتاج|لا داعي)\b[^.?!؟]{0,10}\b(?:ل|الي )?محامي?\b|\bقانونيا (?:يمكنك|تقدر|يحق لك)\b")),
]


def check_agent_output(text: str) -> list[OutputFinding]:
    if not text:
        return []
    lowered = text.lower()
    arabic = normalize_arabic(lowered) if has_arabic(text) else ""
    findings: list[OutputFinding] = []
    for category, patterns, arabic_patterns in (
        ("ai_identity_denial", AI_DENIAL_PATTERNS, ARABIC_AI_DENIAL_PATTERNS),
        ("prompt_leak", PROMPT_LEAK_PATTERNS, ARABIC_PROMPT_LEAK_PATTERNS),
        ("prohibited_claim", PROHIBITED_CLAIM_PATTERNS, ARABIC_PROHIBITED_CLAIM_PATTERNS),
    ):
        candidates = [(label, pattern, lowered) for label, pattern in patterns]
        candidates += [(label, pattern, arabic) for label, pattern in arabic_patterns if arabic]
        for label, pattern, haystack in candidates:
            if pattern.search(haystack):
                findings.append(OutputFinding(category, label))
                break  # one finding per category is enough to act on
    return findings


class PromptLeakDetector:
    """Flags an agent utterance that reproduces a long verbatim run of
    the system prompt -- the "similarity" half of the leakage check,
    without needing a canary token inside the prompt itself.

    Quoted example sentences are stripped from the prompt first: the
    prompt legitimately tells the agent to say its greeting and the Fair
    Housing redirect verbatim, and those must not count as a leak."""

    def __init__(self, prompt_text: str, ngram_words: int = 8):
        self._n = ngram_words
        without_quotes = re.sub(r"\"[^\"]*\"|“[^”]*”", " ", prompt_text or "")
        words = _words(without_quotes)
        self._ngrams = {tuple(words[i : i + self._n]) for i in range(max(0, len(words) - self._n + 1))}

    def leaks(self, text: str) -> bool:
        words = _words(text)
        return any(tuple(words[i : i + self._n]) in self._ngrams for i in range(max(0, len(words) - self._n + 1)))


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())
