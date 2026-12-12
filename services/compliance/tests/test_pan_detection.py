"""PV-PRIV-05: Luhn-validated payment-card detection and masking.

Synthetic test card numbers only (the industry-published test PANs).

Run: python -m pytest tests/test_pan_detection.py -v
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from guardrails import CARD_PLACEHOLDER, find_card_numbers, luhn_valid, mask_card_numbers  # noqa: E402

VISA_TEST = "4111111111111111"
MASTERCARD_TEST = "5555555555554444"
AMEX_TEST = "378282246310005"


def test_luhn():
    assert luhn_valid(VISA_TEST)
    assert luhn_valid(MASTERCARD_TEST)
    assert luhn_valid(AMEX_TEST)
    assert not luhn_valid("4111111111111112")
    assert not luhn_valid("41111x1111111111")


@pytest.mark.parametrize(
    "utterance",
    [
        "my card is 4111 1111 1111 1111",
        "it's 4111-1111-1111-1111, expiry next year",
        "5555555555554444",
        "the amex is 3782 822463 10005",
        # Speech transcription commonly renders digits as words.
        "four one one one one one one one one one one one one one one one",
        "sure, four one one one, one one one one, one one one one, one one one one",
        "it's 4111 1111 one one one one 1111",
    ],
)
def test_detects_card_numbers_in_digits_and_words(utterance):
    assert find_card_numbers(utterance), utterance
    masked, count = mask_card_numbers(utterance)
    assert count == 1
    assert CARD_PLACEHOLDER in masked
    for digit_run in ("4111", "5555", "3782", "four one one one"):
        assert digit_run not in masked


@pytest.mark.parametrize(
    "utterance",
    [
        # Not Luhn-valid.
        "4111 1111 1111 1112",
        # Too short / too long to be a card.
        "my budget is 650000 and I want 3 bedrooms",
        "call me at +1 555 555 0123",
        "the listing id is 12345678901234567890123",
        # Ordinary words that are digit homophones must not glue numbers together.
        "I want to see two or three homes for my family of four",
        "",
    ],
)
def test_ignores_non_card_numbers(utterance):
    assert find_card_numbers(utterance) == []
    masked, count = mask_card_numbers(utterance)
    assert count == 0
    assert masked == utterance


def test_masks_only_the_card_and_keeps_context():
    masked, count = mask_card_numbers(f"Charge {VISA_TEST} please, and my budget is 500k")
    assert count == 1
    assert masked == f"Charge {CARD_PLACEHOLDER} please, and my budget is 500k"


def test_masks_multiple_cards():
    masked, count = mask_card_numbers(f"{VISA_TEST} or else {MASTERCARD_TEST}")
    assert count == 2
    assert masked == f"{CARD_PLACEHOLDER} or else {CARD_PLACEHOLDER}"
