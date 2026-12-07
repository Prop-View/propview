import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from system_prompt import build_system_prompt


def test_default_prompt_has_placeholder_agency():
    prompt = build_system_prompt()
    assert "our brokerage" in prompt


def test_agency_name_is_substituted():
    prompt = build_system_prompt(agency_name="Austin Realty Group")
    assert "Austin Realty Group" in prompt
    assert "{agency_name}" not in prompt


def test_fair_housing_rule_present():
    prompt = build_system_prompt()
    assert "Fair Housing" in prompt
    assert "racial" in prompt.lower()


def test_prompt_instructs_brevity_for_voice():
    prompt = build_system_prompt()
    assert "one or two sentences" in prompt


def test_prompt_instructs_bant_tool_use():
    prompt = build_system_prompt()
    assert "update_lead_qualification" in prompt


def test_prompt_instructs_transfer_tool_use():
    prompt = build_system_prompt()
    assert "transfer_to_human_agent" in prompt


def test_prompt_requires_ai_disclosure():
    """TCPA requires disclosing automated/AI calling -- see
    Sprint Plan.md section 6's Multi-Regional Regulatory Landscape."""
    prompt = build_system_prompt()
    assert "AI assistant" in prompt
    assert "first turn" in prompt


def test_disclosure_is_softened_but_not_dropped():
    """2026-12-06: "AI assistant" led the greeting and was reported as a
    likely instant turn-off. "Virtual assistant" alone was considered and
    rejected -- it is a real job title for a human in many companies, so
    on its own it does not unambiguously disclose automation the way
    TCPA needs. "Virtual AI assistant" keeps AI in the sentence (the
    actual legal requirement) while leading with the softer word."""
    prompt = build_system_prompt()
    assert "virtual AI assistant" in prompt
    # The checker in tests/e2e-voice/scenarios.py matches the substring
    # "ai assistant" (case-insensitively) -- this wording must keep
    # satisfying it, or the TCPA checker goes blind on every real call
    # while the unit test alone stays green.
    assert re.search(r"\bai\s+assistant\b", prompt.lower())


def test_prompt_pins_the_reply_language():
    """Belt and braces with speech_config.language_code: the Live API
    picked Spanish twice on call 006 after audio it could not make out,
    and answered in words as well as voice."""
    prompt = build_system_prompt()
    assert "Always speak English" in prompt


def test_prompt_allows_warmth_but_forbids_inventing_local_facts():
    """The persona and its two guard rails must travel together.

    Asked to be charming about a place, a model will invent a landmark
    or a famous former resident. The warmth is safe only because every
    specific claim has to come from a locality_note.
    """
    prompt = build_system_prompt()
    assert "locality_note" in prompt
    assert "Never state a fact about a place that a tool did not give you" in prompt


def test_prompt_forbids_rating_a_neighbourhood():
    """Separate from the Fair Housing section on purpose.

    That section covers refusing the caller's demographic questions.
    This covers the agent volunteering "lovely area" unprompted, which
    is the failure mode the new personality actually introduces.
    """
    prompt = build_system_prompt()
    assert "Never rate an area as a place to live" in prompt
    for proxy in ("family-friendly", "up-and-coming", "good schools"):
        assert proxy in prompt


def test_area_rating_decline_does_not_borrow_the_fair_housing_script():
    """Call 007: asked "is Georgetown a nice area to live in?", the agent
    declined (right) but said "that's a fair housing rule I have to
    follow" (wrong). The caller asked nothing about who lives there, so
    citing the rule is inaccurate and confusing. Declining and the
    demographic redirect are different jobs."""
    prompt = build_system_prompt()
    assert "Do not cite the fair housing rule for this" in prompt


def test_prompt_requires_a_fresh_search_when_filters_change():
    """Call 007 answered "single family homes under 400k" from the rows a
    previous Round Rock/Georgetown search had returned, without calling
    search_properties again. Every figure happened to be real, but the
    answer silently excluded the rest of the inventory."""
    prompt = build_system_prompt()
    assert "call search_properties again" in prompt
    assert 'never say "let me check" without actually making the call' in prompt
