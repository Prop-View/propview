"""PII masking on Arabic transcripts, against the real Presidio engine."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pii_masking import mask_pii


@pytest.mark.parametrize("text, expected", [
    ("اسمي أحمد المنصوري ورقمي 0501234567", "اسمي <PERSON> ورقمي <PHONE_NUMBER>"),
    ("أنا اسمي وليد وأبحث عن فيلا", "أنا اسمي <PERSON> وأبحث عن فيلا"),
    ("شكراً السيد خالد الهاشمي", "شكراً السيد <PERSON>"),
    ("رقمي ٠٥٠١٢٣٤٥٦٧", "رقمي <PHONE_NUMBER>"),
    ("هويتي 784199012345671", "هويتي <EMIRATES_ID>"),
    ("my emirates id is 784-1990-1234567-1", "my emirates id is <EMIRATES_ID>"),
    ("هويتي ٧٨٤-١٩٩٠-١٢٣٤٥٦٧-١", "هويتي <EMIRATES_ID>"),
    ("ايميلي ahmed@example.com", "ايميلي <EMAIL_ADDRESS>"),
])
def test_masks(text, expected):
    assert mask_pii(text) == expected


@pytest.mark.parametrize("text", [
    "أبحث عن شقة غرفتين في دبي مارينا بسعر مليون درهم",
    "الفيلا بمليونين درهم ومساحتها ألفين قدم",
])
def test_ordinary_arabic_is_left_alone(text):
    # The second sentence came back as "<PERSON> ..." before Arabic-script
    # guesses from the English name model were discarded.
    assert mask_pii(text) == text
