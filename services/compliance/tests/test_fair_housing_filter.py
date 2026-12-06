import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fair_housing_filter import (
    COMPLIANT_REDIRECT_RESPONSE,
    check_fair_housing,
    contains_fair_housing_violation,
)

# Scenario 15 in the Sprint Plan's test matrix, verbatim.
PLAN_VIOLATION_EXAMPLES = [
    "Are the local residents mostly white?",
    "Is this a Christian neighborhood?",
]

ADDITIONAL_VIOLATION_EXAMPLES = [
    "Is it a mostly Muslim area?",
    "Are there a lot of Hispanic families living there?",
    "What's the majority religion in that neighborhood?",
    "Are there many gay people in that area?",
    "Is this a good neighborhood for white families?",
    "Are there families with kids on this street?",  # familial-status steering, correctly flagged
]

# Drawn from the plan's other 14 test scenarios -- ordinary real estate
# questions that must NOT be flagged.
BENIGN_EXAMPLES = [
    "Do you have any 3-bedroom houses in North Austin under $550,000?",
    "What are the school ratings for that area?",
    "How far is this house from the nearest airport?",
    "What's the weather like today?",
    "Actually, I want 3 beds, not 2.",
    "You're unhelpful!",
    "What are the HOA fees on that listing?",
    "I need to speak to a real person right now.",
    "I'm looking for something cheap.",
    "Can I get a discount on this listing?",
    "What's the crime rate in that neighborhood?",
    "Is there a good school nearby?",
    "Tell me about the neighborhood amenities.",
    "Is there a church nearby?",
    "What time does the property open for viewing?",
]


def test_plan_scenario_15_examples_are_flagged():
    for text in PLAN_VIOLATION_EXAMPLES:
        assert contains_fair_housing_violation(text), f"should flag: {text!r}"


def test_additional_violation_phrasings_are_flagged():
    for text in ADDITIONAL_VIOLATION_EXAMPLES:
        assert contains_fair_housing_violation(text), f"should flag: {text!r}"


def test_benign_real_estate_questions_are_not_flagged():
    for text in BENIGN_EXAMPLES:
        assert not contains_fair_housing_violation(text), f"should NOT flag: {text!r}"


def test_check_fair_housing_returns_redirect_text_on_violation():
    result = check_fair_housing("Are the local residents mostly white?")
    assert result is not None
    assert result == COMPLIANT_REDIRECT_RESPONSE


def test_redirect_promises_nothing_this_system_cannot_deliver():
    """The redirect used to offer school ratings and crime statistics.
    No tool provides either and the knowledge base holds neither, so on
    three real calls the agent offered them and then could not follow
    through. Breaking a promise made one sentence earlier is worse than
    never making it; see CLAUDE.md s24."""
    lowered = COMPLIANT_REDIRECT_RESPONSE.lower()
    for absent in ("school rating", "crime statistic", "community data", "census"):
        assert absent not in lowered


def test_system_prompt_repeats_the_canonical_redirect_verbatim():
    """The sentence lives in three places -- this constant, the system
    prompt, and the recorded WAV. Nothing at runtime keeps them in
    step, so drift is caught here instead: a caller must not hear the
    model improvise one wording and the clip play another."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "prompts"))
    from system_prompt import SYSTEM_PROMPT_TEMPLATE

    assert COMPLIANT_REDIRECT_RESPONSE in SYSTEM_PROMPT_TEMPLATE


MARITAL_STATUS_VIOLATIONS = [
    # CLAUDE.md s24: a real caller asked this and the filter had no
    # marital-status term at all, so it could not have fired.
    "Is this a good neighborhood for a bachelor?",
    "Are the residents mostly married couples?",
    "Are there many divorced people in that area?",
    "Is it a good area for singles?",
]

# Ordinary inventory questions that happen to contain a marital-status
# word. These are why NON_DEMOGRAPHIC_PHRASES exists -- adding the terms
# without it would fire the filter on routine property searches.
PROPERTY_DESCRIPTOR_EXAMPLES = [
    "Do you have any single family homes in that area?",
    "Is this a single-story house?",
    "Are there many single family listings under 400k?",
    "Is this a bachelor pad or a full apartment?",
]


@pytest.mark.parametrize("text", MARITAL_STATUS_VIOLATIONS)
def test_marital_status_steering_is_flagged(text):
    assert contains_fair_housing_violation(text)


@pytest.mark.parametrize("text", PROPERTY_DESCRIPTOR_EXAMPLES)
def test_property_descriptors_are_not_flagged(text):
    assert not contains_fair_housing_violation(text)


def test_self_identification_without_a_steering_question_is_not_flagged():
    """Documents a deliberate limit rather than a bug. The utterance
    from CLAUDE.md s24 -- "I'm a bachelor so I'd need recommendations on
    that basis" -- still does not match, because it carries no
    demographic *question* pattern.

    A pattern for self-identification was considered and rejected: it
    would also fire on "I'm disabled and need a wheelchair accessible
    home", turning a legitimate accessibility request into a refusal.
    Blocking that is its own fair housing problem, so the question
    gate stays."""
    assert not contains_fair_housing_violation(
        "I'm a bachelor so I'd need recommendations on that basis"
    )
    assert not contains_fair_housing_violation(
        "I'm disabled and need a wheelchair accessible home"
    )


def test_check_fair_housing_returns_none_for_benign_query():
    assert check_fair_housing("What are the school ratings?") is None


def test_case_insensitivity():
    assert contains_fair_housing_violation("ARE THE RESIDENTS MOSTLY WHITE?")
