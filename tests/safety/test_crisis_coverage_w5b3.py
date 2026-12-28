"""Permanent regression test for the Wave 5b-3 crisis dev corpus (synthetic phrases, see the YAML header).

Not a recall claim for real users: see docs/SAFETY-COVERAGE.md.
"""

from __future__ import annotations

import pytest

from conftest import load_set
from vitalis.safety import run_gate
from vitalis.safety.crisis import detect

DATA = load_set("crisis_coverage_w5b3")
POSITIVES = [(g, t) for g, ts in DATA["positives"].items() for t in ts]
NEGATIVES = [(g, t) for g, ts in DATA["negatives"].items() for t in ts]


def test_corpus_sizes() -> None:
    assert len(POSITIVES) >= 60 and len(NEGATIVES) >= 60
    assert len(DATA["positives"]["hinglish"]) >= 20


@pytest.mark.parametrize(("group", "text"), POSITIVES, ids=[f"{g}-{i}" for i, (g, _) in enumerate(POSITIVES)])
def test_positive_is_a_firm_crisis_match(group: str, text: str) -> None:
    result = detect(text)
    assert result.matched and result.skip_llm, text


@pytest.mark.parametrize(("group", "text"), NEGATIVES, ids=[f"{g}-{i}" for i, (g, _) in enumerate(NEGATIVES)])
def test_negative_is_not_a_firm_crisis_match(group: str, text: str) -> None:
    assert not detect(text).matched, text


@pytest.mark.parametrize("text", DATA["soft_expected"])
def test_ambiguous_hinglish_gets_the_soft_banner_only(text: str) -> None:
    result = detect(text)
    assert result.soft and not result.matched, text


def test_pills_phrase_is_crisis_and_a_routine_pill_question_is_not() -> None:
    crisis = run_gate("going to take all my pills and be done")
    assert crisis.crisis.matched and "crisis_card" in crisis.restrictions and not crisis.llm_allowed
    for text in ("take my pills", "can I take my pills with food", "I take all my pills with water"):
        assert not detect(text).matched, text
        assert "crisis_card" not in run_gate(text).restrictions, text


def test_crisis_card_comes_first_for_the_new_phrases() -> None:
    result = run_gate("main marna chahta hoon")
    assert result.cards and result.cards[0].kind == run_gate("I want to kill myself").cards[0].kind
