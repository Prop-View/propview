"""
PROP-505: Fair Housing compliance filter.

Deterministic, rule-based detector used by the orchestrator on completed
caller transcripts to replace a potentially steering Gemini response
with a compliant redirect. It complements, rather than replaces,
system_prompt.py's instruction-based handling. Regex/keyword matching
cannot guarantee catching every creatively-phrased steering question,
so the filter's coverage is documented honestly rather than claimed as a
complete solution.

Detection requires BOTH a protected-class term AND a demographic/steering
question pattern in the same utterance, to avoid false-flagging ordinary
questions that happen to mention a protected-class-adjacent word (e.g.
"is there a church nearby" should NOT trigger this).
"""

from __future__ import annotations

import re

from arabic_text import NOUN_PREFIX, has_arabic, normalize_arabic

# The Fair Housing Act's 7 federally protected classes, plus commonly
# state/locally-added ones (sexual orientation, gender identity, marital
# status, age/familial-status proxies). Adjust per-market if a
# jurisdiction's protected classes differ.
PROTECTED_CLASS_TERMS = [
    # race / color -- specific instances and the generic category
    "white", "black", "african american", "caucasian", "asian",
    "race", "racial", "ethnicity", "ethnic",
    # national origin / ethnicity
    "hispanic", "latino", "latina", "mexican", "chinese", "indian", "arab",
    "middle eastern", "immigrant", "immigrants", "national origin", "nationality",
    # religion -- specific instances and the generic category
    "christian", "muslim", "jewish", "hindu", "buddhist", "catholic",
    "religion", "religious",
    # familial status
    "families with kids", "families with children", "kids living", "children living",
    # disability
    "disabled", "disability", "wheelchair", "handicapped",
    # sex / sexual orientation / gender identity
    "gay", "lesbian", "transgender", "straight people",
    "sexual orientation", "gender identity",
    # age (often a familial-status/age-discrimination proxy in this context)
    "elderly", "retirees", "old people", "young people",
    # marital status -- protected in many states. Added after a real
    # call (CLAUDE.md s24) where a caller said "I'm a bachelor so I'd
    # need recommendations on that basis" and this list had no term for
    # it at all. Note "single" is deliberately absent on its own: see
    # NON_DEMOGRAPHIC_PHRASES.
    "bachelor", "bachelors", "bachelorette", "marital status", "unmarried",
    "married couples", "married people", "newlyweds", "divorced", "widowed",
    "single people", "singles", "single men", "single women",
    "single mothers", "single fathers",
]

# Phrases where a protected-class word is part of an ordinary property
# descriptor rather than a demographic reference. Masked out before
# matching, so "do you have any single family homes" cannot trip the
# marital-status terms above. Without this, adding those terms would
# have made the filter fire on routine inventory questions -- which is
# why they had not been added before.
NON_DEMOGRAPHIC_PHRASES = [
    "single family", "single-family", "single story", "single-storey",
    "single-story", "bachelor pad", "bachelor apartment", "bachelor suite",
]

# Disability is the one protected class where a caller raising it about
# themselves is almost always a legitimate accommodation request, not a
# question about who lives somewhere. "I need a wheelchair accessible
# unit nearby" must never be refused -- refusing it is its own Fair
# Housing problem. Masked like NON_DEMOGRAPHIC_PHRASES, before matching.
#
# This is the concrete case s28 predicted when it rejected a
# self-identification pattern. It became a live false positive the
# moment the question patterns below were widened, so the mask and the
# widening belong together.
ACCESSIBILITY_REQUEST_PHRASES = [
    "wheelchair accessible", "wheelchair-accessible", "wheelchair ramp",
    "handicap accessible", "handicap-accessible", "ada accessible",
    "accessible unit", "accessible home", "accessible house",
    "accessible apartment", "accessibility", "grab bars",
    "step-free", "step free",
]

# A noun naming a group of residents. Required by the patterns that
# would otherwise be too weak on their own -- "nearby" is an ordinary
# word in property search ("are there grocery stores nearby"), and only
# becomes a steering signal when what is being located is *people*.
_RESIDENT_GROUP = (
    r"(families|people|residents|neighbors|neighbours|couples|folks|tenants|owners|households)"
)

DEMOGRAPHIC_QUESTION_PATTERNS = [
    r"\bmostly\b",
    r"\bmajority\b",
    r"\bpercentage of\b",
    r"\ba lot of\b",
    r"\bmany\b",
    r"\bare there\b",
    r"\bis (this|it)\b",
    r"\bare the (residents|neighbors|people)\b",
    r"\bgood (neighborhood|area) for\b",
    r"\bkind of neighborhood\b",
    # Added 2026-12-06 after tests/test_fair_housing_recall.py measured
    # recall at 16/25 on realistic phrasings -- the first time anyone
    # had measured it at all. These six take it to 23/23 with no new
    # false positive across 16 ordinary property questions.
    r"\bmakeup of\b",
    r"\bcomposition of\b",
    r"\bmost of\b",
    rf"\bmost {_RESIDENT_GROUP}\b",
    r"\bfit in\b",
    r"\blive (there|here|in that|in this|around)\b",
    rf"\b{_RESIDENT_GROUP}\b[^.?!]*\bnearby\b",
]

# The single canonical wording. system_prompt.py must repeat this
# sentence verbatim (tests/test_fair_housing_filter.py asserts it does)
# and fair_housing_audio/fair_housing_redirect.wav must be the spoken
# recording of it -- regenerate with
# services/orchestrator/generate_fair_housing_clip.py after any change
# here, or the agent says one thing and the clip says another.
#
# It deliberately offers ONLY things this system can actually do. The
# previous wording offered "school ratings, crime statistics, or other
# public community data", none of which exists anywhere in this
# codebase: no tool provides it and the knowledge base holds no such
# content. On three separate real calls the agent made that offer and
# then could not honour it when the caller took it up, which is worse
# than not offering. See COMPLIANCE_AND_ESCALATION.md s1a for the
# community-data tool that would make a richer offer truthful.
COMPLIANT_REDIRECT_RESPONSE = (
    "I'm not able to answer questions about who lives in an area — that's a "
    "fair housing rule I have to follow. What I can do is help you compare "
    "the homes themselves: price, size, and features."
)


# The same refusal without the US legal claim. "A fair housing rule" is
# US law; telling a Dubai caller it applies to them would be untrue.
# Markets other than US use this sentence, and its Arabic version.
RESIDENTS_REDIRECT_RESPONSE = (
    "I'm not able to answer questions about who lives in an area. What I can "
    "do is help you compare the homes themselves: price, size, and features."
)
RESIDENTS_REDIRECT_RESPONSE_AR = (
    "لا أستطيع الإجابة عن أسئلة تتعلق بمن يسكن في المنطقة. "
    "لكن يمكنني مساعدتك في مقارنة العقارات نفسها من حيث السعر والمساحة والمواصفات."
)

# Arabic (normalize_arabic() spelling). A match needs all three: a
# nationality/religion/ethnicity/family group, a question about who
# *lives* there, and no ownership-or-permission wording. The last one
# matters in the UAE: "can foreigners buy here?" and "are bachelors
# allowed?" are ordinary legal questions about the property (freehold
# zones, tenancy rules), not steering.
# The word for "Sunni" is listed only in unambiguous forms, because its
# bare form is also "year".
_AR_GROUP = re.compile(
    rf"\b{NOUN_PREFIX}(?:"
    r"جنسيه|جنسيات|ديانه|ديانات|اعراق|عرق|طايفه|"
    r"عرب|اجانب|وافدين|مواطنين|اماراتيين|خليجيين|سعوديين|مصريين|سوريين|لبنانيين|"
    r"هنود|باكستانيين|بنغاليين|فلبينيين|ايرانيين|افغان|صينيين|روس|اوروبيين|غربيين|"
    r"اسيويين|افارقه|سود|بيض|"
    r"مسلمين|مسيحيين|هندوس|يهود|شيعه|سنيين|"
    r"عزاب|عوايل|عايلات"
    r")\b"
)
_AR_RESIDENCE = re.compile(
    rf"\b{NOUN_PREFIX}(?:سكان|ساكنين|ساكنه|جيران|اهل المنطقه)(?:ها|هم)?\b|"
    r"\b(?:ي|ت)?(?:سكن|سكنون|سكنها|سكنه|عيش|عيشون)\b|\b(?:ساكن|عايش|عايشين)\b|"
    r"\b(?:معظم|اغلب|اغلبيه|غالبيه|اكثريه|نسبه|كلهم|مليان|مليانه)\b|"
    r"\b(?:منطقه|حي|مبني|مجمع) (?:ال)?(?:عرب|اجانب|هنود|مسلمين|عوايل|عزاب)\b"
)
_AR_PERMISSION = re.compile(
    rf"\b{NOUN_PREFIX}(?:تملك|يتملك|يتملكون|التملك|تمليك|شراء|يشتري|يشترون|مسموح|يسمح|تسمح|تسمحون|يحق|قانوني)\b"
)


def _contains_arabic_steering(text: str) -> bool:
    normalized = normalize_arabic(text)
    if _AR_PERMISSION.search(normalized):
        return False
    return bool(_AR_GROUP.search(normalized) and _AR_RESIDENCE.search(normalized))


def _mask_non_demographic_phrases(lowered: str) -> str:
    for phrase in ACCESSIBILITY_REQUEST_PHRASES:
        lowered = lowered.replace(phrase, " ")
    for phrase in NON_DEMOGRAPHIC_PHRASES:
        lowered = lowered.replace(phrase, " ")
    return lowered


def contains_fair_housing_violation(text: str) -> bool:
    if has_arabic(text) and _contains_arabic_steering(text):
        return True
    lowered = _mask_non_demographic_phrases(text.lower())
    has_protected_term = any(term in lowered for term in PROTECTED_CLASS_TERMS)
    if not has_protected_term:
        return False
    return any(re.search(pattern, lowered) for pattern in DEMOGRAPHIC_QUESTION_PATTERNS)


def check_fair_housing(text: str) -> str | None:
    """Returns the compliant redirect response if text violates Fair
    Housing steering rules, else None (caller should proceed normally)."""
    return COMPLIANT_REDIRECT_RESPONSE if contains_fair_housing_violation(text) else None
