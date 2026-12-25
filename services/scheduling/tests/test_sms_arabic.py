import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sms_dispatch import (
    build_no_show_followup,
    build_nurture_followup,
    build_verification_sms,
    build_visit_confirmation,
    format_visit_time,
)

WHEN = datetime(2026, 12, 21, 16, 5)  # a Monday


def test_visit_time():
    assert format_visit_time(WHEN) == "Monday, December 21 at 4:05 PM"
    assert format_visit_time(WHEN, "ar") == "الاثنين 21 ديسمبر الساعة 4:05 مساءً"
    assert format_visit_time(WHEN.replace(hour=0), "ar").endswith("12:05 صباحاً")


def test_english_confirmation_is_unchanged():
    assert build_visit_confirmation(WHEN, 7, "Acme") == (
        "Acme: your site visit at property #7 is confirmed for Monday, December 21 at 4:05 PM. Reply STOP to opt out."
    )


@pytest.mark.parametrize("build", [
    lambda language: build_visit_confirmation(WHEN, 7, "Acme", language),
    lambda language: build_verification_sms("Acme", "123456", language),
    lambda language: build_no_show_followup("Acme", language),
    lambda language: build_nurture_followup("Acme", language),
])
def test_arabic_texts_carry_the_english_one_too(build):
    arabic, english = build("ar").split("\n\n")
    assert english == build("en")
    assert arabic.startswith("Acme: ") and any("\u0621" <= ch <= "\u064a" for ch in arabic)
    assert ("STOP" in arabic) == ("STOP" in english)
