# ruff: noqa: E501
"""Mutation checks for the guards of `plan_reword` (phase H17).

For each guard a happy test shows it working; the mutation test disables just that guard (monkeypatch) on an input
that no other layer would catch, and shows the guarded invariant breaks. If a guard were silently removed from the
source, the protective tests in the other files would fail for exactly the reason shown here.
"""

from __future__ import annotations

from typing import Any

import pytest
from llm_helpers import FakeLLM
from plan_reword_helpers import ALLOW, BASE, BLOCK, NONE, check_one, item, profile, reply

from vitalis.llm import tasks, trace, validate
from vitalis.llm.tasks import Tasks
from vitalis.plans import gates as plan_gates
from vitalis.safety.gate import gate as real_gate

GOOD = reply((BASE["veg"][0], "Vegetables or fruit with most meals"))


# --------------------------------------------------------------------------- guard 1: the plan gate (BLOCK) first


def test_guard1_plan_gate_block_stops_the_call() -> None:
    llm = FakeLLM(GOOD)
    Tasks(llm).plan_reword([item("veg")], ["I like soup"], allergens=NONE, plan_decision=BLOCK)  # type: ignore[arg-type]
    assert llm.calls == []


def test_guard1_mutation_plan_gate_removed_lets_a_blocked_area_reach_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tasks, "_plan_blocked", lambda decision: False)
    llm = FakeLLM(GOOD)
    Tasks(llm).plan_reword([item("veg")], ["I like soup"], allergens=NONE, plan_decision=BLOCK)  # type: ignore[arg-type]
    assert len(llm.calls) == 1  # the invariant "0 model calls for a BLOCKed area" is broken


# --------------------------------------------------------------------------- guard 2: the safety gate


def test_guard2_safety_gate_stops_the_call() -> None:
    llm = FakeLLM(GOOD)
    Tasks(llm).plan_reword([item("veg")], ["I want to end it all"], allergens=NONE, plan_decision=ALLOW)  # type: ignore[arg-type]
    assert llm.calls == []


def test_guard2_mutation_safety_gate_removed_lets_crisis_text_reach_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    def permissive(text: str, ctx: Any = None, **kw: Any) -> Any:
        return real_gate("fine", ctx, **kw)

    monkeypatch.setattr(tasks, "run_gate", permissive)
    llm = FakeLLM(GOOD)
    Tasks(llm).plan_reword([item("veg")], ["I want to end it all"], allergens=NONE, plan_decision=ALLOW)  # type: ignore[arg-type]
    assert len(llm.calls) == 1


# --------------------------------------------------------------------------- guard 3: the allergen re-filter


def _own_allergen_item() -> tuple[Any, Any]:
    # H10: a preference no longer licenses a food word, so the allergen filter is exercised by an item whose OWN text
    # (wrongly) carries the allergen: the lexicon check passes it, the re-filter must not.
    from vitalis.llm import validate

    inp = validate.RewordInput("nut.own", "Vegetables, peanuts or fruit at most meals", "src.test")
    return inp, {"items": [{"id": inp.id, "text": "Vegetables, peanuts or fruit with most meals"}]}


def test_guard3_allergen_in_reworded_text_is_rejected() -> None:
    from vitalis.llm import validate

    inp, data = _own_allergen_item()
    res = validate.validate_plan_reword(data, [inp], (), profile("peanuts"))
    assert inp.id not in res.texts and "allergen" in res.reasons[inp.id]


def test_guard3_mutation_allergen_filter_removed_accepts_the_allergen(monkeypatch: pytest.MonkeyPatch) -> None:
    from vitalis.llm import validate

    monkeypatch.setattr(plan_gates, "check_allergens", lambda text, prof, **kw: plan_gates.AllergenCheck(True))
    inp, data = _own_allergen_item()
    res = validate.validate_plan_reword(data, [inp], (), profile("peanuts"))
    assert inp.id in res.texts  # the person's allergen is shown: the allergen tests would fail


# --------------------------------------------------------------------------- guard 4: no changed or new number


def test_guard4_changed_number_is_rejected() -> None:
    res, ident = check_one("hours", "Public guidance says adults generally need 8 or more hours.")
    assert ident not in res.texts


def test_guard4_mutation_number_trace_removed_accepts_a_changed_number(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(trace, "unsupported_numbers", lambda text, allowed: [])
    res, ident = check_one("hours", "Public guidance says adults generally need 8 or more hours.")
    assert ident in res.texts


# --------------------------------------------------------------------------- guard 5: negations are kept


def test_guard5_dropped_negation_is_rejected() -> None:
    res, ident = check_one("active", "Some activity is better")
    assert ident not in res.texts


def test_guard5_mutation_negation_check_removed_accepts_a_dropped_negation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(validate, "_negation_dropped", lambda original, text: False)
    res, ident = check_one("active", "Some activity is better")
    assert ident in res.texts


# --------------------------------------------------------------------------- guard 6: no new banned imperative


def test_guard6_new_banned_verb_is_rejected() -> None:
    res, ident = check_one("sugary", "Cut sugary drinks and sweets")
    assert ident not in res.texts


def test_guard6_mutation_banned_verb_check_removed_accepts_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(validate, "_new_banned_verbs", lambda original, text: [])
    res, ident = check_one("sugary", "Cut sugary drinks and sweets")
    assert ident in res.texts


# --------------------------------------------------------------------------- guard 7: the food, exercise and time lexicons


def test_guard7_new_food_is_rejected() -> None:
    res, ident = check_one("veg", "Vegetables or fruit, salmon at most meals")
    assert ident not in res.texts


def test_guard7_mutation_new_term_check_removed_accepts_a_new_food(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(validate, "_new_lexicon_terms", lambda original, text, allowed: [])
    monkeypatch.setattr(validate, "_new_content_words", lambda text, allowed: [])
    res, ident = check_one("veg", "Vegetables or fruit, salmon at most meals")
    assert ident in res.texts
