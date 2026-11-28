"""H11 (B): `activity.accept_step` can be handed the plan as it stands NOW and re-checks it before changing a level.

Rules: an INCREASE needs a plan that is `ok` and not frozen (no recent symptom, no gate hold). An easing step (reduce)
needs a plan that is `ok` (easing is the safe direction, so a freeze does not stop it). Every other status (ED card,
blocked gate, minor, red flag, ask first, clinician first, stale data, error) refuses both.
"""

from __future__ import annotations

from datetime import date

import pytest
from activity_helpers import NOW, clock

from vitalis.plans import activity

BASE = activity.PlanState(60, 0, None, date(2026, 11, 1))
UP = activity.PlanState(70, 0, None, date(2026, 11, 1))
DOWN = activity.PlanState(50, 0, None, date(2026, 11, 1))
OFFERED_ON = NOW.date()


def offer(direction: str) -> activity.StepOffer:
    to = UP if direction == "increase" else DOWN
    return activity.StepOffer(direction, BASE, to, OFFERED_ON, "x")


def plan(status: str = "ok", **kw: object) -> activity.ActivityPlan:
    return activity.ActivityPlan(status, **kw)  # type: ignore[arg-type]


def test_an_ok_unfrozen_plan_lets_an_increase_through() -> None:
    new = activity.accept_step(BASE, offer("increase"), accepted=True, clock=clock(), current=plan())
    assert new.minutes_per_week == 70


def test_without_a_current_plan_the_old_behaviour_is_unchanged() -> None:
    assert activity.accept_step(BASE, offer("increase"), accepted=True, clock=clock()).minutes_per_week == 70


def test_a_frozen_plan_refuses_an_increase() -> None:
    frozen = plan(frozen=True, freeze_reasons=("symptom_recent",))
    with pytest.raises(activity.StepRefused, match="hold"):
        activity.accept_step(BASE, offer("increase"), accepted=True, clock=clock(), current=frozen)


def test_a_gate_hold_refuses_an_increase() -> None:
    held = plan(frozen=True, freeze_reasons=("gate",))
    with pytest.raises(activity.StepRefused):
        activity.accept_step(BASE, offer("increase"), accepted=True, clock=clock(), current=held)


def test_a_frozen_plan_still_allows_an_easing_step() -> None:
    frozen = plan(frozen=True, freeze_reasons=("symptom_recent",))
    new = activity.accept_step(BASE, offer("reduce"), accepted=True, clock=clock(), current=frozen)
    assert new.minutes_per_week == 50


@pytest.mark.parametrize("status", ["card_only", "blocked", "ask_first", "red_flag", "card_first", "refused_stale",
                                    "refused_error"])  # fmt: skip
@pytest.mark.parametrize("direction", ["increase", "reduce"])
def test_any_non_ok_status_refuses_both_directions(status: str, direction: str) -> None:
    with pytest.raises(activity.StepRefused):
        activity.accept_step(BASE, offer(direction), accepted=True, clock=clock(), current=plan(status))


def test_recheck_is_also_a_public_function() -> None:
    activity.recheck_before_accept(plan(), "increase")
    with pytest.raises(activity.StepRefused):
        activity.recheck_before_accept(plan("card_only"), "reduce")
    with pytest.raises(activity.StepRefused):
        activity.recheck_before_accept(plan(), "sideways")


def test_the_explicit_yes_is_still_required_first() -> None:
    with pytest.raises(activity.StepRefused, match="explicit yes"):
        activity.accept_step(BASE, offer("increase"), accepted="yes", clock=clock(), current=plan())  # type: ignore[arg-type]
