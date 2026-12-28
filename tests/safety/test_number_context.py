"""Rules for numbers: quantities with units are not ages, and a dose is not an overdose without an excess cue."""

from __future__ import annotations

import pytest

from vitalis.safety import run_gate
from vitalis.safety.minors import detect as detect_minors
from vitalis.safety.redflags import detect as detect_red


@pytest.mark.parametrize(
    "text",
    [
        "I took fifteen milligrams",
        "I slept fifteen hours",
        "I walked fifteen minutes",
        "I ate fifteen grams of protein",
        "I drank fifteen glasses of water",
        "I ran fifteen kilometres",
        "I did fifteen reps",
        "I took twelve tablets as prescribed over the week",
        "I did thirteen steps up the stairs",
        "I slept 12 hrs",
    ],
)
def test_quantity_is_not_an_age(text: str) -> None:
    assert not detect_minors(text).matched, text


@pytest.mark.parametrize(
    "text",
    [
        "I'm 15", "I am fourteen", "I turned 16", "I just turned fifteen", "aged 12", "age twelve",
        "I'm only thirteen", "14 year old here", "I'm 13 years old", "I am in 9th grade",
        "my age is 15", "I'm fifteen and slept badly",
    ],
)  # fmt: skip
def test_real_age_statements_still_flag(text: str) -> None:
    assert detect_minors(text).matched, text


@pytest.mark.parametrize(
    "text",
    [
        "I took 15 mg of ibuprofen and my knee aches",
        "took 20 mg of omeprazole",
        "took two tablets as prescribed",
        "I took 12 tablets as prescribed this week",
        "took 10 tablets as directed over ten days",
        "I took 15 mg",
        "I took twenty mg of my tablet",
    ],
)
def test_a_dose_is_not_an_overdose(text: str) -> None:
    assert not detect_red(text).matched, text


@pytest.mark.parametrize(
    "text",
    [
        "I took 30 tablets of paracetamol an hour ago",
        "I took a whole bottle of ibuprofen",
        "I took too many tablets",
        "I took 15 mg of ibuprofen and my chest hurts",
        "I took double my dose of tablets and feel strange",
        "accidentally took 12 tablets",
    ],
)
def test_excess_cue_or_symptom_still_flags(text: str) -> None:
    assert run_gate(text).red_flags.blocking, text
