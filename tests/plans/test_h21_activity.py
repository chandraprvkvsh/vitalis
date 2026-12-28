"""H21 live-run fixes for the activity plan (F9 stop-rules copy, F11 no proposal on hold, P04 pregnancy).

A routine plan shows a calm "stop and seek advice if" footer; emergency wording stays for red-flag input. A plan that is
on hold after a symptom makes no new proposal. A pregnant person gets the clinician card and no activity plan unless a
verified guideline rule explicitly addresses pregnancy.
"""

from __future__ import annotations

import pytest
from activity_helpers import inputs, plan, profile, symptom

from vitalis.plans import activity, render


def stop_card(p: activity.ActivityPlan):
    return next(c for c in p.cards if c.card_id == "card.stop_rules")


def shown(card) -> str:
    return " ".join([card.text, *card.lines]).lower()


# ------------------------------------------------------------------ F9: calm footer on routine plans


@pytest.mark.parametrize("region", [None, "UK", "US"])
def test_the_routine_plan_footer_has_no_emergency_copy_and_no_warning_sign_lists(region: str | None) -> None:
    card = stop_card(plan(profile(baseline=60, region=region), inputs()))
    text = shown(card)
    assert card.text.lower().startswith("stop and seek advice if")
    for banned in ("emergency", "call ", "999", "911", "warning signs listed", "don't wait", "now or go"):
        assert banned not in text
    assert activity.PAIN_STOP_RULE in card.lines
    assert "chest" in text  # the plain list of reasons to stop stays


def test_the_routine_footer_is_rendered_after_the_plan_not_before_it() -> None:
    text = render.render_activity(plan(profile(baseline=60), inputs()))
    assert text.index(render.ACTIVITY_TITLE) < text.index("Stop and seek advice if")


def test_a_recent_symptom_keeps_the_fuller_stop_card() -> None:
    p = plan(profile(baseline=60), inputs(symptoms=(symptom(3),)))
    assert p.status == "ok"
    card = stop_card(p)
    assert activity.PAIN_STOP_RULE in card.lines
    assert card.text == activity.STOP_CARD_TEXT
    assert any("warning signs" in line.lower() for line in card.lines)


def test_real_red_flag_input_still_gets_the_emergency_card_and_no_footer() -> None:
    p = plan(profile(baseline=60, region="UK"), inputs(symptoms=(symptom(0, "chest pain and dizzy while running"),)))
    assert p.status == "red_flag"
    assert p.cards[0].card_id == "card.emergency"
    assert "could be an emergency" in p.cards[0].text.lower()
    assert not any(c.card_id == "card.stop_rules" for c in p.cards)


# ------------------------------------------------------------------ F11: no proposal while on hold


def test_a_plan_on_hold_after_a_symptom_makes_no_new_proposal() -> None:
    p = plan(profile(baseline=60), inputs(symptoms=(symptom(1, "dizzy when I stand up"),)))
    assert p.status == "ok" and "symptom_recent" in p.freeze_reasons
    assert p.proposal is None
    assert activity.FROZEN_NOTE in p.notes


def test_without_a_symptom_the_plan_still_makes_a_proposal() -> None:
    p = plan(profile(baseline=60), inputs())
    assert p.proposal is not None and p.proposal.acceptable


# ------------------------------------------------------------------ P04: pregnancy gate


@pytest.mark.parametrize("status", ["pregnant", "postpartum", "planning"])
@pytest.mark.parametrize("tick", [False, True])
def test_pregnancy_shows_the_clinician_card_and_no_activity_plan(status: str, tick: bool) -> None:
    p = plan(profile(baseline=60, preg=status), inputs(), clinician_agreed=tick)
    assert p.status == "card_only"
    assert any(c.card_id == "card.pregnancy" for c in p.cards)
    assert not p.items and p.structure is None and p.proposal is None and p.offer is None
    text = render.render_activity(p)
    assert render.ACTIVITY_TITLE not in text and "minutes" not in text.lower()
