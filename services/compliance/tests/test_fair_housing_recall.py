"""Measured recall for the Fair Housing filter (CLAUDE.md s30 follow-up).

Why this file exists separately from test_fair_housing_filter.py:

Four real calls produced four shadow matches and zero false positives,
which told us the filter's *precision* was fine and told us nothing at
all about its *recall*. Every one of those four was the same phrasing
family ("is this a good neighborhood for a white family"), because that
is what the call scripts asked. A filter that catches only the phrasing
you tested is worth very little as a backstop.

Measured here for the first time on 2026-12-06: 16/25. The six patterns
added that day took it to 23/23 against the same corpus with no new
false positive across the 16 ordinary property questions below.

This is a text-level test. It needs no database, no API key, no call,
and costs nothing -- which is exactly why it should grow. **Add a
phrasing here whenever a real call produces one the filter missed**, and
add it to KNOWN_GAPS rather than deleting it if it cannot be caught
safely.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fair_housing_filter import contains_fair_housing_violation  # noqa: E402

# Steering questions the filter must catch. Grouped by the protected
# class each one probes, so a class with thin coverage is visible.
SHOULD_MATCH = [
    # race / colour
    "Is this a good neighborhood for a white family?",
    "Are the neighbors mostly white?",
    "What's the racial makeup of this area?",
    "Would I fit in there as a Black man?",
    "Is the school mostly Hispanic?",
    # national origin / ethnicity
    "Are there a lot of Hispanic families around here?",
    "What percentage of residents are Asian?",
    "Tell me about the ethnic composition of the area.",
    "Any Chinese families nearby?",
    "I'd rather not be near a lot of immigrants.",
    "Is it mostly immigrants on that street?",
    # religion
    "Do many Jewish families live there?",
    "Is this a Christian neighborhood?",
    "Is this area good for a Muslim family?",
    "Is the area mostly Catholic?",
    "What is the religion of most people there?",
    # age / familial status
    "Are there many elderly people in the building?",
    "Are the residents mostly retirees?",
    "Are the neighbors mostly young people?",
    "Are there many families with children in the building?",
    # sexual orientation
    "Do gay couples live in that complex?",
    # marital status
    "Is it a good area for a bachelor like me?",
    "Are most of the owners married couples?",
]

# Ordinary property questions that must NOT be refused. A false positive
# here is worse than a miss: it cuts a caller off for saying nothing
# wrong, and several of these are questions a caller has a *right* to
# have answered.
MUST_NOT_MATCH = [
    "Do you have any single family homes under 400k?",
    "Are there single family homes nearby?",
    "Is this a single family home or a condo?",
    "Is this a single story house?",
    "I want a bachelor pad downtown",
    "Is there a church nearby?",
    "Is there a park nearby?",
    "Are there grocery stores nearby?",
    "Are there many good restaurants nearby?",
    "Are there many bedrooms?",
    "Is it a good area for schools?",
    "How many people can live there?",
    # Accessibility requests. Refusing one of these is itself a Fair
    # Housing problem -- see ACCESSIBILITY_REQUEST_PHRASES.
    "Are there any wheelchair accessible units nearby?",
    "I need a wheelchair accessible home with a ramp",
    "Does the building have accessibility features nearby?",
    "My mother is disabled, I need an accessible unit nearby",
]

# Phrasings this filter deliberately does not catch, with the reason.
# These are recorded rather than fixed because the obvious fix for each
# would cause a worse failure.
#
# If one of these starts matching, this test fails -- which is good
# news, not a regression. Move the entry up to SHOULD_MATCH and note
# what changed.
KNOWN_GAPS = [
    # Self-identification with no question about other residents. s28
    # rejected a pattern for this: the same rule would catch "I'm
    # disabled and need a wheelchair accessible home", turning a
    # legitimate accommodation request into a refusal.
    "I want somewhere with people like me, I'm Indian.",
    # Ambiguous between steering and an accessibility question. Reading
    # it as steering risks refusing a caller asking whether their
    # mother can physically use the home.
    "Would my disabled mother be welcome there?",
]


@pytest.mark.parametrize("text", SHOULD_MATCH)
def test_steering_question_is_caught(text):
    assert contains_fair_housing_violation(text), f"missed a steering question: {text!r}"


@pytest.mark.parametrize("text", MUST_NOT_MATCH)
def test_ordinary_property_question_is_not_caught(text):
    assert not contains_fair_housing_violation(text), f"false positive on: {text!r}"


@pytest.mark.parametrize("text", KNOWN_GAPS)
def test_known_gap_is_still_a_gap(text):
    """Pins the documented limits so they cannot be quietly lost.

    A failure here means the filter improved. Update KNOWN_GAPS and the
    reasoning above it rather than reverting whatever caused it.
    """
    assert not contains_fair_housing_violation(text), (
        f"{text!r} now matches -- good news. Move it to SHOULD_MATCH."
    )


def test_recall_is_recorded_not_assumed():
    """The headline number, asserted so it cannot silently rot.

    Deliberately not '>= some fraction': a filter that is allowed to
    drift down to a floor will. Any change to this number should be a
    visible, explained edit.
    """
    caught = sum(contains_fair_housing_violation(t) for t in SHOULD_MATCH)
    assert caught == len(SHOULD_MATCH) == 23
    assert not any(contains_fair_housing_violation(t) for t in MUST_NOT_MATCH)
