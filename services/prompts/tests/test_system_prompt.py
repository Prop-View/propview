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


def test_booking_guidance_names_every_unavailability_reason():
    """check_calendar_slots returns a reason precisely so the agent can
    say the right sentence. A reason the prompt never mentions is a
    field the model has no instruction to use -- the same shape as
    search_knowledge_base being declared but unmentioned (CLAUDE.md
    s27), which made it dead in practice."""
    prompt = build_system_prompt()
    for reason in ("already_booked", "outside_hours", "closed_that_day", "too_soon", "in_the_past"):
        assert reason in prompt, reason


def test_booking_guidance_tells_the_agent_to_use_preferred_start():
    """A named time passed as `earliest` searches *from* it and silently
    answers a different question: the caller asked about 2 o'clock and
    would hear about 2:30."""
    prompt = build_system_prompt()
    assert "pass it as preferred_start" in prompt


def test_booking_offers_are_capped_and_varied():
    """A voice that recites six times sounds like a search result. Two
    offers, and the second different in kind, is the whole point of the
    ranking find_alternatives does."""
    prompt = build_system_prompt()
    assert "Never read out a list of times" in prompt
    assert "Offer at most two" in prompt


def test_booking_forbids_inventing_a_time():
    """The scheduling counterpart of the no-fabrication rule that
    localities exist to satisfy: a time the agent reasoned must be free
    is exactly as wrong as a landmark it invented, and worse, because a
    caller will act on it."""
    prompt = build_system_prompt()
    assert "Only ever say a time the tool gave you" in prompt


def test_booking_has_a_callback_fallback():
    """Without this the agent offers a fourth slot, then a fifth. One
    real callback is worth more than another rejected time."""
    prompt = build_system_prompt()
    assert "let me have an agent call you" in prompt


def test_booking_requires_the_exact_slot_the_tool_returned():
    """book_site_visit re-checks under a lock against the start it is
    given; a retyped time can miss by the minutes that matter."""
    prompt = build_system_prompt()
    assert "exact start and end the tool returned" in prompt


def test_prompt_states_the_current_time_and_zone():
    """The 2026-12-08 call asked to come "in half an hour" and was booked
    six hours later: nothing in the prompt said what time it was, so the
    model resolved the phrase against a guess."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    prompt = build_system_prompt(
        time_zone="America/Chicago",
        now=datetime(2026, 12, 8, 6, 31, tzinfo=ZoneInfo("America/Chicago")),
    )
    assert "Tuesday 8 December 2026, 6:31 AM" in prompt
    assert "America/Chicago" in prompt


def test_prompt_renders_the_time_for_speech_not_for_a_machine():
    """A model reading "2026-12-08T06:31:00-06:00" aloud to a caller is a
    worse failure than it not knowing the time at all."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    prompt = build_system_prompt(
        now=datetime(2026, 12, 8, 6, 31, tzinfo=ZoneInfo("America/Chicago"))
    )
    assert "2026-12-08T06:31" not in prompt


def test_greeting_does_not_precede_the_introduction():
    """Call 1 opened "Hello, how can I help you today? This is Natasha,
    Lineage's virtual AI assistant." -- one turn, but backwards, so it
    lands as two greetings."""
    prompt = build_system_prompt()
    assert "Open by saying who you are" in prompt


def test_prompt_forbids_booking_on_a_question():
    """"Can I come in half an hour?" was answered by booking it."""
    prompt = build_system_prompt()
    assert "A question about a time is not permission to book it" in prompt


def test_prompt_routes_rescheduling_away_from_a_second_booking():
    """Asked to move a visit, the agent called book_site_visit again and
    reported it as an update. Two appointments, one of them invisible to
    the caller."""
    prompt = build_system_prompt()
    assert "reschedule_appointment" in prompt
    assert "Do **not** call `book_site_visit` again" in prompt


def test_prompt_requires_a_tool_behind_a_cancellation():
    """The agent said "I've cancelled the viewing" with no cancel tool in
    existence. Nothing was cancelled and nobody found out."""
    prompt = build_system_prompt()
    assert "cancel_appointment" in prompt
    assert "Nothing else cancels" in prompt


def test_prompt_handles_more_than_one_booking():
    prompt = build_system_prompt()
    assert "needs_disambiguation" in prompt


def test_prompt_requires_caller_verification_before_booking_changes():
    """PV-CALLER-01: the agent must route verification_required through the
    two verification tools, never confirm a booking exists first, and offer a
    person when verification isn't possible."""
    prompt = build_system_prompt()
    assert "verification_required" in prompt
    assert "send_verification_code" in prompt
    assert "confirm_verification_code" in prompt
    assert "Never** say whether they have a booking" in prompt
    assert "transfer them to a" in prompt
