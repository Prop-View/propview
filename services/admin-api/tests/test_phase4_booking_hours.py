"""Per-weekday booking hours validation (migration 018).

Validation lives on the request model rather than at read time because a
malformed schedule that reaches tool-router surfaces as a failed booking
mid-call -- the worst possible moment to find out.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from main import WEEKDAY_KEYS, TenantOperationalSettingsRequest  # noqa: E402


def build(**kwargs):
    return TenantOperationalSettingsRequest(**kwargs)


def test_weekday_keys_match_scheduling():
    """main.py duplicates WEEKDAY_KEYS rather than importing it, to keep
    googleapiclient out of admin-api's dependency set (CLAUDE.md section
    16). That trade is only safe while the two agree, so assert it --
    this is the drift guard the duplication's comment promises."""
    scheduling = Path(__file__).resolve().parents[2] / "scheduling"
    sys.path.insert(0, str(scheduling))
    from calendar_client import WEEKDAY_KEYS as SCHEDULING_KEYS

    assert WEEKDAY_KEYS == SCHEDULING_KEYS


class TestAcceptsValidSchedules:
    def test_full_week(self):
        request = build(
            booking_hours={
                "mon": {"start": 9, "end": 17},
                "tue": {"start": 9, "end": 17},
                "wed": {"start": 9, "end": 17},
                "thu": {"start": 9, "end": 17},
                "fri": {"start": 9, "end": 17},
                "sat": {"start": 10, "end": 14},
                "sun": None,
            }
        )
        assert request.booking_hours["sat"] == {"start": 10, "end": 14}

    def test_partial_week_is_legal(self):
        """A tenant may list only the days they work; the rest read as
        closed rather than as a validation error."""
        assert build(booking_hours={"mon": {"start": 9, "end": 17}}).booking_hours

    def test_null_day_means_closed(self):
        assert build(booking_hours={"sun": None}).booking_hours == {"sun": None}

    def test_omitted_entirely_is_fine(self):
        assert build().booking_hours is None


class TestRejectsMalformedSchedules:
    def test_unknown_weekday_key(self):
        with pytest.raises(ValidationError, match="unknown weekday key"):
            build(booking_hours={"monday": {"start": 9, "end": 17}})

    def test_start_not_before_end(self):
        with pytest.raises(ValidationError, match="must be before end"):
            build(booking_hours={"mon": {"start": 17, "end": 9}})

    def test_equal_start_and_end(self):
        with pytest.raises(ValidationError, match="must be before end"):
            build(booking_hours={"mon": {"start": 9, "end": 9}})

    def test_out_of_range_hours(self):
        with pytest.raises(ValidationError, match="start must be 0-23"):
            build(booking_hours={"mon": {"start": 9, "end": 25}})

    def test_missing_end_key(self):
        with pytest.raises(ValidationError, match="exactly 'start' and 'end'"):
            build(booking_hours={"mon": {"start": 9}})

    def test_extra_key_in_window(self):
        with pytest.raises(ValidationError, match="exactly 'start' and 'end'"):
            build(booking_hours={"mon": {"start": 9, "end": 17, "break": 12}})

    def test_non_integer_hours(self):
        with pytest.raises(ValidationError, match="whole-hour integers"):
            build(booking_hours={"mon": {"start": 9.5, "end": 17}})

    def test_bool_is_not_an_acceptable_hour(self):
        """bool is a subclass of int in Python, so a naive isinstance check
        would accept True as hour 1."""
        with pytest.raises(ValidationError, match="whole-hour integers"):
            build(booking_hours={"mon": {"start": True, "end": 17}})


class TestTimeZoneValidation:
    def test_valid_zone_accepted(self):
        assert build(time_zone="America/Chicago").time_zone == "America/Chicago"

    def test_unknown_zone_rejected(self):
        with pytest.raises(ValidationError, match="not a known IANA time zone"):
            build(time_zone="Austin")

    @pytest.mark.parametrize("value", ["/absolute", "America/../etc"])
    def test_malformed_zone_rejected_as_422_not_500(self, value):
        """ZoneInfo raises a bare ValueError for these, which the PUT
        handler's `except ZoneInfoNotFoundError` does not catch -- they
        would escape as a 500. Caught at the model instead."""
        with pytest.raises(ValidationError, match="not a known IANA time zone"):
            build(time_zone=value)
