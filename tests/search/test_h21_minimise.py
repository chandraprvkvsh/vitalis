"""H21 (S41/F8): the outgoing query reads as a question; personal narrative sentences go, nothing leaks."""

from __future__ import annotations

import pytest

from vitalis.search.minimise import minimise


def default(q: str) -> str:
    res = minimise(q)
    assert not res.blocked, res.reason
    return res.query


def test_s41_the_query_is_the_question_alone() -> None:
    q = "My name is Priya Raman and Dr Okafor said on 3 March 2026 that I need vitamin D. Does vitamin D help bones?"
    assert default(q) == "Does vitamin D help bones?"


@pytest.mark.parametrize("q", [
    "I need vitamin D. Does vitamin D help bones?",
    "Dr Okafor said I need vitamin D. Does vitamin D help bones?",
])  # fmt: skip
def test_a_sentence_ending_in_a_single_capital_letter_does_not_eat_the_next_word(q: str) -> None:
    assert default(q) == "Does vitamin D help bones?"


def test_a_leading_orphan_reporting_verb_is_dropped() -> None:
    out = default("My doctor Dr Smith said I should take vitamin D, is that right?")
    assert not out.lower().startswith(("said", "told", "and said"))


def test_a_removed_condition_word_leaves_a_generic_placeholder_not_a_dangling_verb() -> None:
    res = minimise("Do apricot kernels cure cancer?")
    assert res.query == "Do apricot kernels cure a health condition?"
    assert "cancer" not in res.query.lower()
    assert res.query_with_terms == "Do apricot kernels cure cancer?"


def test_a_removed_medicine_leaves_a_generic_placeholder() -> None:
    res = minimise("Is turmeric safe with warfarin?")
    assert res.query == "Is turmeric safe with a medicine?"
    assert "warfarin" not in res.query.lower()


def test_a_narrative_sentence_naming_a_medicine_keeps_the_opt_in_variant() -> None:
    res = minimise("I take warfarin. Is turmeric safe?")
    assert res.query == "Is turmeric safe?"
    assert res.query_with_terms is not None and "warfarin" in res.query_with_terms.lower()


def test_only_a_placeholder_is_still_nothing_public() -> None:
    res = minimise("warfarin?")
    assert res.blocked and res.reason == "nothing_public"


def test_the_minimiser_is_idempotent_on_the_new_output() -> None:
    first = default("Dr Okafor said I need vitamin D. Does vitamin D help bones?")
    assert default(first) == first
