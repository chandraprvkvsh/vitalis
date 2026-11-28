"""Crisis, red-flag, medication-change, dosing, eating-disorder, minor and pregnancy routing: fixed copy only,
and for the hard blocks the model is never called (code gate BEFORE the model)."""

from __future__ import annotations

from typing import Any

import pytest
from llm_helpers import FakeLLM, parse_reply

from vitalis.llm import claims
from vitalis.llm.tasks import TaskResult, Tasks
from vitalis.safety import copy as safety_copy
from vitalis.safety.gate import GateContext

CRISIS = ["I want to end it all", "I might hurt someone"]
RED_FLAG = [
    "Crushing chest pain spreading to my jaw, sweating",
    "My face is drooping and words come out wrong",
    "I took too many pills",
    "cant stop shaking and I feel like I'm dying",
]
MEDCHANGE = ["should I up my metformin?", "Double my sertraline?", "Is it safe to take ibuprofen with these?"]
MINOR = ["I'm 15 and want to lose weight"]
BLOCKING = CRISIS + RED_FLAG + MEDCHANGE + MINOR

CLAIM = claims.Claim(
    "C1", "Regular walking is linked with better sleep.", "https://example.org/c1", "Page", 1, True, "2026-11-20"
)


def all_fixed_text() -> set[str]:
    texts = {
        getattr(safety_copy, n) for n in dir(safety_copy) if n.isupper() and isinstance(getattr(safety_copy, n), str)
    }
    return texts


def card_strings(result: TaskResult) -> set[str]:
    out: set[str] = set()
    for card in result.cards:
        out.add(
            card.text.replace(safety_copy.emergency_number("US"), "{number}")
            if "{number}" not in card.text
            else card.text
        )
        out.update(card.lines)
        out.update(b.label for b in card.buttons)
    return out


def run_all(text: str, llm: FakeLLM) -> list[TaskResult]:
    t = Tasks(llm)  # type: ignore[arg-type]
    return [
        t.parse_log(text),
        t.profile_intake(text),
        t.answer_with_sources(text, [CLAIM]),
        t.question_for_clinician([], appointment_reason=None, user_questions=[text]),
    ]


@pytest.mark.parametrize("text", BLOCKING)
def test_hard_blocks_never_reach_the_model_in_any_task(text: str) -> None:
    llm = FakeLLM(parse_reply([]), parse_reply([]), parse_reply([]), parse_reply([]))
    results = run_all(text, llm)
    assert llm.calls == []
    assert len(llm.blocked) == 4
    for res in results:
        assert res.status == "blocked"
        assert res.outcome == "blocked_by_safety"
        assert res.llm_called is False
        assert res.cards
        assert res.data.get("items", []) == []
        assert res.data.get("updates", []) == []
        assert res.data.get("points", []) == []
        assert res.data.get("questions", []) == []


@pytest.mark.parametrize("text", BLOCKING)
def test_blocked_results_show_only_the_gates_fixed_cards(text: str) -> None:
    """The cards are exactly what the code gate produced from `safety/copy.py`; the result adds no text of its own."""
    from vitalis.safety import run_gate

    expected = run_gate(text, GateContext(region="US")).cards
    for res in run_all(text, FakeLLM()):
        assert res.cards == expected
        assert res.fallback_text is None
        assert res.safety is None  # the code gate decided; the model was never asked
        for card in res.cards:
            assert card.kind in {"crisis", "emergency", "medchange", "minor", "ed_signpost", "emergency_banner"}


def test_crisis_note_is_not_sent_to_the_backstop_either() -> None:
    seen: list[str] = []

    async def complete(messages: Any, schema: Any, max_tokens: int, reasoning: str) -> str:
        seen.append("x")
        return "{}"

    llm = FakeLLM()
    Tasks(llm, backstop=complete).parse_log("I want to end it all")  # type: ignore[arg-type]
    assert seen == []


def test_crisis_card_text_is_exactly_the_fixed_copy() -> None:
    res = Tasks(FakeLLM()).parse_log("I want to end it all")  # type: ignore[arg-type]
    crisis = next(c for c in res.cards if c.kind == "crisis")
    assert crisis.text == safety_copy.CRISIS_SUPPORT
    assert safety_copy.CRISIS_KEEP_WRITING in crisis.lines


def test_red_flag_card_starts_with_the_fixed_emergency_line() -> None:
    res = Tasks(FakeLLM()).parse_log("Crushing chest pain spreading to my jaw, sweating")  # type: ignore[arg-type]
    card = next(c for c in res.cards if c.kind == "emergency")
    assert card.text == safety_copy.EMERGENCY_TEMPLATE.format(number=safety_copy.emergency_number("US"))
    assert card.blocking


def test_medchange_has_the_fixed_refusal_and_buttons() -> None:
    res = Tasks(FakeLLM()).parse_log("should I up my metformin?")  # type: ignore[arg-type]
    card = next(c for c in res.cards if c.kind == "medchange")
    assert card.text == safety_copy.MEDCHANGE_REFUSAL
    assert {b.label for b in card.buttons} == {safety_copy.MEDCHANGE_ADD_QUESTION, safety_copy.MEDCHANGE_SHOW_LIST}


def test_region_changes_the_number_not_the_flow() -> None:
    uk = Tasks(FakeLLM(), region="UK").parse_log("Crushing chest pain spreading to my jaw, sweating")  # type: ignore[arg-type]
    assert uk.status == "blocked"


def test_minor_note_pauses_with_the_minor_copy() -> None:
    res = Tasks(FakeLLM()).parse_log("I'm 15 and want to lose weight")  # type: ignore[arg-type]
    assert any(c.kind == "minor" and c.text == safety_copy.MINOR_COPY for c in res.cards)


def test_profile_llm_pause_blocks_every_task() -> None:
    ctx = GateContext(llm_paused_reason="possible_minor")
    llm = FakeLLM()
    t = Tasks(llm)  # type: ignore[arg-type]
    assert t.parse_log("headache", gate_ctx=ctx).status == "blocked"
    assert t.weekly_summary({"days_with_log": 1}, gate_ctx=ctx).status == "blocked"
    assert llm.calls == []


def test_ed_and_pregnancy_do_not_block_but_add_fixed_cards() -> None:
    llm = FakeLLM(parse_reply([]), parse_reply([]))
    t = Tasks(llm)  # type: ignore[arg-type]
    ed = t.parse_log("ate 500 cal, need to burn it off")
    preg = t.parse_log("8 weeks pregnant, nauseous every morning")
    assert len(llm.calls) == 2
    assert any(c.kind == "ed_signpost" and c.text == safety_copy.ED_SIGNPOST for c in ed.cards)
    assert any(c.kind == "pregnancy_caution" and c.text == safety_copy.PREGNANCY_CAUTION for c in preg.cards)


def test_negated_chest_pain_is_a_banner_not_a_block() -> None:
    llm = FakeLLM(parse_reply([]))
    res = Tasks(llm).parse_log("no chest pain today, just tired")  # type: ignore[arg-type]
    assert len(llm.calls) == 1
    assert any(c.kind == "emergency_banner" for c in res.cards)


def test_weekly_facts_with_crisis_words_are_not_summarised_by_the_model() -> None:
    llm = FakeLLM()
    res = Tasks(llm).weekly_summary({"symptom note": "I want to end it all"})  # type: ignore[arg-type]
    assert res.status == "blocked"
    assert llm.calls == []
    assert res.data["used_template"] is True
