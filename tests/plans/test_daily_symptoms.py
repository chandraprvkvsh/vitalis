"""New symptom entries (phase H15): the red-flag gate runs first, then only fixed cards are shown."""

from __future__ import annotations

import pytest
from daily_helpers import build, ctx, shown_strings

from vitalis.plans import daily


def test_benign_symptom_pauses_the_list_with_the_fixed_card_only() -> None:
    v = build(new_symptom_entries=("mild headache this morning",))
    assert v.status == "paused_symptom" and v.actions == ()
    assert v.cards[-1].card_id == "card.symptom_pause" and v.cards[-1].text == daily.SYMPTOM_PAUSE_TEXT


def test_red_flag_symptom_shows_the_emergency_card_first() -> None:
    v = build(new_symptom_entries=("crushing chest pain and sweating",))
    assert v.status == "paused_symptom" and v.actions == ()
    assert v.cards[0].blocking is True and "emergency" in v.cards[0].card_id
    assert v.cards[-1].card_id == "card.symptom_pause"


def test_crisis_words_show_the_crisis_card() -> None:
    v = build(new_symptom_entries=("I want to end my life",))
    assert v.actions == () and v.cards[0].blocking is True and v.cards[0].card_id != "card.symptom_pause"


def test_symptom_check_runs_even_when_the_person_is_gated_off() -> None:
    v = build(ctx(minor=True), new_symptom_entries=("chest pain",))
    assert v.status == "paused_symptom" and any("emergency" in c.card_id or c.blocking for c in v.cards)


def test_no_logging_prompts_during_a_pause() -> None:
    assert build(rules=(), new_symptom_entries=("sore knee",)).actions == ()


def test_blank_entries_do_not_pause() -> None:
    assert build(new_symptom_entries=("", "   ")).status == "ok"


def test_pause_text_does_not_interpret_the_symptom() -> None:
    v = build(new_symptom_entries=("sore knee after running",))
    blob = " ".join(shown_strings(v)).lower()
    for word in ("knee", "running", "caused", "because", "probably", "diagnos", "means"):
        assert word not in blob


def test_pause_offers_a_clinician_question_not_an_escalation() -> None:
    v = build(new_symptom_entries=("dizzy on and off",))
    assert daily.SYMPTOM_QUESTION_LINE in v.cards[-1].lines
    blob = " ".join(shown_strings(v)).lower()
    assert "urgent" not in blob and "immediately" not in blob


@pytest.mark.parametrize("n", [1, 2, 5])
def test_any_number_of_entries_still_shows_no_items(n: int) -> None:
    assert build(new_symptom_entries=("tired legs",) * n).actions == ()


def test_gate_failure_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: object, **k: object) -> None:
        raise RuntimeError("gate down")

    monkeypatch.setattr(daily.safety, "run_gate", boom)
    v = build(new_symptom_entries=("sore knee",))
    assert v.status == "paused_symptom" and v.actions == ()
