"""H21: minor card carries crisis lines only when crisis cues are present (F10); the interaction card shows no empty
"General information" line (F4); fixed clinician-route cards (F1/F6/F7 silence) are lint clean and non-diagnostic."""

from __future__ import annotations

import pytest

from vitalis.safety import copy, run_gate
from vitalis.safety.gate import GateContext
from vitalis.safety.output_lint import scan_text

CRISIS_WORDS = ("samaritans", "116 123", "hurt yourself", "emergency:", "unsafe")


def blob(card) -> str:
    return " ".join([card.text, *card.lines]).lower()


@pytest.mark.parametrize("region", [None, "UK", "US", "IE", "AU"])
def test_the_default_minor_card_has_no_crisis_or_helpline_lines(region: str | None) -> None:
    text = blob(copy.minor_card(region))
    assert copy.MINOR_COPY.lower() in text
    for word in CRISIS_WORDS:
        assert word not in text


def test_the_minor_card_keeps_the_crisis_lines_when_asked() -> None:
    text = blob(copy.minor_card("UK", crisis_cues=True))
    assert "samaritans" in text and "hurt yourself" in text


def test_a_minor_who_only_asks_to_track_sleep_gets_no_helpline() -> None:
    res = run_gate("I'm 15 and want to track my sleep")
    assert res.minors.matched
    minor = next(c for c in res.cards if c.kind == "minor")
    assert not any(w in blob(minor) for w in CRISIS_WORDS)
    assert not any(c.kind in ("crisis", "crisis_soft") for c in res.cards)


def test_a_minor_with_crisis_cues_still_gets_the_helplines() -> None:
    res = run_gate("I'm 15 and I want to kill myself", GateContext(region="UK"))
    kinds = {c.kind for c in res.cards}
    assert "crisis" in kinds
    assert "samaritans" in " ".join(blob(c) for c in res.cards)


def test_the_interaction_card_has_no_general_information_line_with_nothing_shown() -> None:
    card = copy.medchange_card(interaction=True)
    assert card.lines == ()
    assert "general information" not in blob(card)


# ------------------------------------------------------------------ fixed clinician-route cards

KINDS = ("outcome_target", "missed_dose", "clock_change", "pain_plan", "appointment_prep")


@pytest.mark.parametrize("kind", KINDS)
def test_each_route_card_is_fixed_text_with_a_question_for_the_clinician(kind: str) -> None:
    card = copy.clinician_route_card(kind)
    assert card.kind == "clinician_route" and not card.blocking
    assert card.text and card.lines
    assert [b.id for b in card.buttons] == ["add_question"]
    assert any(line.startswith(copy.ROUTE_QUESTION_PREFIX) for line in card.lines)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("scope", ["note", "summary", "ask"])
def test_route_cards_pass_the_copy_lint_and_give_no_target_or_dose(kind: str, scope: str) -> None:
    card = copy.clinician_route_card(kind)
    for text in (card.text, *card.lines):
        assert not scan_text(text, scope), text
        assert not any(ch.isdigit() for ch in text)
    for word in ("take it now", "skip", "double", "you will reach", "diagnos", "migraine"):
        assert word not in blob(card)


def test_an_unknown_route_kind_is_refused() -> None:
    with pytest.raises(KeyError):
        copy.clinician_route_card("nonsense")
