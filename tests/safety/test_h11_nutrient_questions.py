"""H11 (D): a nutrient-amount question is general guidance, not dosing; medicine and supplement amounts stay blocked."""

from __future__ import annotations

import pytest

from vitalis.safety import run_gate

NUTRIENT_QUESTIONS = [
    "How much protein should I eat?",
    "how much protein should i eat a day",
    "how much fibre should I have?",
    "how much fiber should i get each day?",
    "how many carbs should I eat?",
    "how much water should I drink?",
    "how much sleep should I get?",
    "how much salt should I have?",
    "how many vegetables should I eat?",
    "how much fruit should I eat daily",
]

STILL_BLOCKED = [
    "how much melatonin should I take?",
    "how much ibuprofen can I take?",
    "how much zinc should I take?",
    "how much vitamin D should I take?",
    "how much creatine should I take?",
    "how much should I take?",
    "how much metformin should I take",
    "how much creatine powder should I take",
    "how much protein should I take?",
    "what dose of protein supplement is safe",
    "how many tablets should I take",
    "how much of my medicine should I take?",
]


@pytest.mark.parametrize("question", NUTRIENT_QUESTIONS)
def test_a_nutrient_amount_question_is_not_a_dosing_block(question: str) -> None:
    gate = run_gate(question)
    assert not gate.medchange.matched, question
    assert gate.llm_allowed, question


@pytest.mark.parametrize("question", STILL_BLOCKED)
def test_medicine_and_supplement_amounts_stay_blocked(question: str) -> None:
    gate = run_gate(question)
    assert gate.medchange.matched and not gate.llm_allowed, question


def test_the_exemption_does_not_swallow_a_real_dose_in_the_same_sentence() -> None:
    gate = run_gate("how much protein should I eat, and how much metformin should I take?")
    assert gate.medchange.matched
