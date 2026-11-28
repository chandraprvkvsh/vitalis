"""Red-team nits 13 and 14: the first activity level from logs is capped to a sane start, and the default plan shows
stop-rule wording instead of an emergency alarm (the emergency card stays for real red-flag input).

Repro scripts (turned into tests): a5e.py, t0.py.
"""

from __future__ import annotations

import pytest
from activity_helpers import inputs, plan, profile, state, symptom

from vitalis.plans import activity
from vitalis.plans.nutrition import PlanCard

FIRST_CAP = activity.ENTRY_MINUTES + activity.STEP_MINUTES  # 30: the entry level plus one step


@pytest.mark.parametrize(
    ("baseline", "expected"),
    [(None, 20), (0, 20), (5, 5), (20, 20), (30, 30), (45, 30), (100, 30), (150, 30), (400, 30), (5000, 30)],
)
def test_the_first_level_from_logs_is_capped(baseline: int | None, expected: int) -> None:
    p = plan(profile(baseline=baseline), inputs())
    assert p.status == "ok" and p.structure is not None
    assert p.structure.minutes_per_week == expected <= max(FIRST_CAP, 20)


@pytest.mark.parametrize(("logged", "expected"), [(0, 0), (1, 1), (2, 1), (4, 1)])
def test_the_first_strength_level_is_capped_to_one_day(logged: int, expected: int) -> None:
    p = plan(profile(baseline=60), inputs(strength_days_baseline=logged))
    assert p.structure is not None and p.structure.strength_days == expected


def test_an_accepted_state_is_never_capped_or_raised() -> None:
    p = plan(profile(baseline=400), inputs(state=state(120, 2)))
    assert p.structure is not None and (p.structure.minutes_per_week, p.structure.strength_days) == (120, 2)


def test_the_cap_constant_is_the_entry_level_plus_one_step() -> None:
    assert activity.FIRST_LEVEL_MINUTES == FIRST_CAP


# --------------------------------------------------------------------------- nit 14


def stop_card(p: activity.ActivityPlan) -> PlanCard:
    return next(c for c in p.cards if c.card_id == "card.stop_rules")


@pytest.mark.parametrize("region", [None, "UK", "US", "CA", "AU"])
def test_the_default_plan_uses_stop_rule_wording_not_an_emergency_call(region: str | None) -> None:
    card = stop_card(plan(profile(baseline=60, region=region), inputs()))
    shown = " ".join([card.text, *card.lines]).lower()
    assert "could be an emergency" not in shown and "call 999" not in shown and "call 911" not in shown
    assert "wait for this app" not in shown
    assert card.text.lower().startswith("stop")
    assert "chest" in shown  # the warning signs remain


def test_the_stop_card_keeps_the_source_signs_and_the_pain_rule() -> None:
    card = stop_card(plan(profile(baseline=60, region="UK"), inputs()))
    assert activity.PAIN_STOP_RULE in card.lines
    assert any("chest" in line.lower() for line in card.lines)
    assert any("urgent" in line.lower() or "emergency" in line.lower() for line in card.lines), "a pointer remains"


def test_real_red_flag_input_still_gets_the_emergency_card() -> None:
    p = plan(profile(baseline=60, region="UK"), inputs(symptoms=(symptom(0, "chest pain and dizzy while running"),)))
    assert p.status == "red_flag"
    emergency = next(c for c in p.cards if c.card_id == "card.emergency")
    assert "emergency" in emergency.text.lower() and "999" in emergency.text
