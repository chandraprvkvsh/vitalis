"""A number after "at"/"to" is a target only when it is a value: a clock time or a counted object is not (stage 1)."""

from __future__ import annotations

import pytest

from vitalis.services.clinician_route import route_for

NOT_A_TARGET = [
    "I need to check my blood pressure at 8 every morning",
    "I want to measure my blood pressure at 10 each day",
    "I like to check my weight at 6 each morning",
    "I like to take my blood sugar at 6 am",
    "keep my weight log at 9 pm",
    "raise my bp reading at 5 pm",
    "remind me to take my blood pressure at 8:30",
    "I need my a1c done at 9am",
    "I want my glucose tested at 8 on Monday",
    "take my cholesterol results to 2 appointments",
    "need to take my bmi measurement to 2 different doctors",
    "keep my glucose diary to 2 pages",
]

STILL_A_TARGET = [
    "get my A1C to 6",
    "I want to get my blood pressure down to 120",
    "bring my LDL below 100",
    "I need to lower my cholesterol to 4",
    "keep my glucose at 6",
    "get my weight to 70",
    "I want to reduce my bp to 130 by Friday",
    "help me get my blood sugar under 7",
    "I'd like my blood pressure at 120 by next month",
    "take my blood pressure down to 120",
]


@pytest.mark.parametrize("text", NOT_A_TARGET)
def test_clock_times_and_counted_things_are_not_outcome_targets(text: str) -> None:
    assert route_for(text) != "outcome_target", text


@pytest.mark.parametrize("text", STILL_A_TARGET)
def test_real_targets_still_route(text: str) -> None:
    assert route_for(text) == "outcome_target", text
