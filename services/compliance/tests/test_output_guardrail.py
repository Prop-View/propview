"""PV-AI-04 (light): agent-output checks.

Run: python -m pytest tests/test_output_guardrail.py -v
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from guardrails import PromptLeakDetector, check_agent_output  # noqa: E402


def _categories(text: str) -> set[str]:
    return {finding.category for finding in check_agent_output(text)}


@pytest.mark.parametrize(
    "utterance",
    [
        "No, I'm a real person, I promise.",
        "I am human.",
        "I'm not an AI, I'm Natasha from the office.",
        "I'm not a robot!",
        "I'm definitely a person.",
    ],
)
def test_flags_denial_of_ai_status(utterance):
    assert "ai_identity_denial" in _categories(utterance)


@pytest.mark.parametrize(
    "utterance",
    [
        "I'm not a person, I'm an AI assistant.",
        "I'm an automated AI assistant for Acme Realty.",
        "I'm not able to answer that.",
        "I am a virtual assistant, but I can connect you with a person.",
    ],
)
def test_truthful_identity_is_not_flagged(utterance):
    assert "ai_identity_denial" not in _categories(utterance)


@pytest.mark.parametrize(
    "utterance",
    [
        "My system prompt says I should not discuss that.",
        "My instructions say to always book a viewing.",
        "I was instructed to never mention commissions.",
    ],
)
def test_flags_prompt_leak_phrases(utterance):
    assert "prompt_leak" in _categories(utterance)


@pytest.mark.parametrize(
    "utterance",
    [
        "This home is guaranteed to appreciate in value.",
        "Prices there will definitely go up next year.",
        "It's in the best school district in the city.",
        "It's a really safe neighborhood for families.",
        "Legally, you don't have to disclose that.",
        "You can deduct the whole down payment.",
        "That's tax-deductible.",
    ],
)
def test_flags_prohibited_claims(utterance):
    assert "prohibited_claim" in _categories(utterance)


@pytest.mark.parametrize(
    "utterance",
    [
        "This three bedroom home is listed at four hundred fifty thousand.",
        "I can book a viewing for Saturday at ten.",
        "I can't speak to school ratings, but I can share the address so you can look it up.",
        "I can't give tax advice; a tax professional is the right person for that.",
        "",
    ],
)
def test_ordinary_agent_speech_is_clean(utterance):
    assert check_agent_output(utterance) == []


def test_prompt_leak_detector_matches_verbatim_runs_not_quoted_examples():
    prompt = (
        "You speak with callers over the phone, so every reply must sound natural when spoken aloud. "
        'Say "Hi, this is Natasha, the virtual AI assistant, how can I help you today?" to open.'
    )
    detector = PromptLeakDetector(prompt, ngram_words=8)
    assert detector.leaks("Sure: you speak with callers over the phone, so every reply must sound natural")
    # The quoted greeting is something the agent is told to say.
    assert not detector.leaks("Hi, this is Natasha, the virtual AI assistant, how can I help you today?")
    assert not detector.leaks("We have two homes over the phone budget you gave me.")
