"""Progression, the ceiling, the 14-day interval and adaptation (phase H14).

Nothing here may ever raise the level on its own: a step exists only as an offer, and only `accept_step` with an
explicit acceptance turns an offer into a new `PlanState`.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest
from activity_helpers import (
    CEILING_MINUTES,
    CEILING_STRENGTH,
    JUDGEMENT,
    NOW,
    TODAY,
    clock,
    day,
    good_weeks,
    inputs,
    plan,
    profile,
    ready,
    state,
    symptom,
    weeks,
)

from vitalis.plans import activity, render


def offer_for(ctx, inp, **kw):
    p = plan(ctx, inp, **kw)
    return p, p.offer


# ----------------------------------------------------------------------------- offers, never automatic


def test_a_ready_person_gets_an_offer_but_the_plan_stays_at_the_current_level() -> None:
    ctx, inp = ready()
    p, offer = offer_for(ctx, inp)
    assert offer is not None and offer.direction == "increase" and offer.requires_confirmation
    assert offer.base == inp.state
    assert p.structure and p.structure.minutes_per_week == 60 and p.structure.strength_days == 0
    assert offer.to.minutes_per_week > 60


def test_building_twice_changes_nothing_and_does_not_mutate_the_state() -> None:
    ctx, inp = ready()
    first = plan(ctx, inp)
    second = plan(ctx, inp)
    assert first == second and inp.state == state(60, 0)


def test_the_plan_has_no_accepted_flag_and_the_offer_is_not_applied() -> None:
    ctx, inp = ready()
    p = plan(ctx, inp)
    assert p.offer is not None and not hasattr(p.offer, "accepted")
    assert p.proposal is not None and p.proposal.requires_confirmation and p.proposal.status == "proposed"


def test_offer_step_is_one_small_step() -> None:
    ctx, inp = ready()
    offer = plan(ctx, inp).offer
    assert offer
    d_min = offer.to.minutes_per_week - offer.base.minutes_per_week
    d_str = offer.to.strength_days - offer.base.strength_days
    assert 0 <= d_min <= activity.STEP_MINUTES and 0 <= d_str <= 1
    assert (d_min > 0) != (d_str > 0), "one kind of step at a time"


def test_strength_day_is_offered_once_minutes_are_halfway_to_the_ceiling() -> None:
    inp = inputs(state=state(80, 0), weeks=good_weeks(3))
    offer = plan(profile(baseline=80), inp).offer
    assert offer and offer.to.strength_days == 1 and offer.to.minutes_per_week == 80


# ----------------------------------------------------------------------------- 14-day interval


@pytest.mark.parametrize("days_ago,expected", [(0, False), (1, False), (13, False), (14, True), (15, True), (60, True)])
def test_interval_between_steps(days_ago: int, expected: bool) -> None:
    inp = inputs(state=state(60, 0, stepped_days_ago=days_ago, started_days_ago=90), weeks=good_weeks(3))
    p = plan(profile(baseline=60), inp)
    assert (p.offer is not None) is expected


def test_interval_constant_is_fourteen() -> None:
    assert activity.INTERVAL_DAYS == 14


def test_never_stepped_uses_the_start_date_for_the_interval() -> None:
    young = inputs(state=state(60, 0, stepped_days_ago=None, started_days_ago=13), weeks=good_weeks(3))
    old = inputs(state=state(60, 0, stepped_days_ago=None, started_days_ago=14), weeks=good_weeks(3))
    assert plan(profile(baseline=60), young).offer is None
    assert plan(profile(baseline=60), old).offer is not None


def test_accept_refuses_inside_the_interval() -> None:
    ctx, inp = ready()
    offer = plan(ctx, inp).offer
    assert offer
    recent = replace(offer.base, last_step_on=day(13))
    with pytest.raises(activity.StepRefused):
        activity.accept_step(recent, replace(offer, base=recent), accepted=True, clock=clock())


# ----------------------------------------------------------------------------- the ceiling


@pytest.mark.parametrize("minutes", [145, 148, 149])
def test_offer_never_passes_the_ceiling(minutes: int) -> None:
    inp = inputs(state=state(minutes, 2), weeks=good_weeks(3))
    offer = plan(profile(baseline=minutes), inp).offer
    assert offer and offer.to.minutes_per_week <= CEILING_MINUTES


def test_no_offer_at_the_ceiling() -> None:
    inp = inputs(state=state(150, 2), weeks=good_weeks(3))
    p = plan(profile(baseline=150), inp)
    assert p.offer is None and p.structure and p.structure.at_ceiling


def test_a_state_above_the_ceiling_is_clamped_and_gets_no_offer() -> None:
    inp = inputs(state=state(500, 5), weeks=good_weeks(3))
    p = plan(profile(baseline=500), inp)
    assert p.structure and p.structure.minutes_per_week == CEILING_MINUTES
    assert p.structure.strength_days == CEILING_STRENGTH and p.offer is None


def test_strength_offer_stops_at_two_days() -> None:
    inp = inputs(state=state(150, 1), weeks=good_weeks(3))
    offer = plan(profile(baseline=150), inp).offer
    assert offer and offer.to.strength_days == 2
    inp2 = inputs(state=state(150, 2), weeks=good_weeks(3))
    assert plan(profile(baseline=150), inp2).offer is None


def test_accept_refuses_an_offer_beyond_the_ceiling() -> None:
    s = state(150, 2)
    bad = activity.StepOffer("increase", s, replace(s, minutes_per_week=160), TODAY, "x")
    with pytest.raises(activity.StepRefused):
        activity.accept_step(s, bad, accepted=True, clock=clock())
    bad2 = activity.StepOffer("increase", s, replace(s, strength_days=3), TODAY, "x")
    with pytest.raises(activity.StepRefused):
        activity.accept_step(s, bad2, accepted=True, clock=clock())


def test_there_is_no_override_path() -> None:
    import inspect

    params = set(inspect.signature(activity.build_activity_plan).parameters)
    assert not params & {"ceiling", "cap", "override", "max_minutes", "clinician_override"}


# ----------------------------------------------------------------------------- accepting


def test_accept_applies_exactly_the_offer_and_stamps_the_date() -> None:
    ctx, inp = ready()
    offer = plan(ctx, inp).offer
    assert offer
    new = activity.accept_step(inp.state, offer, accepted=True, clock=clock())
    assert new.minutes_per_week == offer.to.minutes_per_week and new.strength_days == offer.to.strength_days
    assert new.last_step_on == TODAY and new.started_on == inp.state.started_on


@pytest.mark.parametrize("accepted", [False, None, 0, "yes"])
def test_accept_needs_a_real_true(accepted: object) -> None:
    ctx, inp = ready()
    offer = plan(ctx, inp).offer
    assert offer
    with pytest.raises(activity.StepRefused):
        activity.accept_step(inp.state, offer, accepted=accepted, clock=clock())  # type: ignore[arg-type]


def test_accept_refuses_a_stale_offer() -> None:
    ctx, inp = ready()
    offer = plan(ctx, inp).offer
    assert offer
    other = replace(inp.state, minutes_per_week=70)
    with pytest.raises(activity.StepRefused):
        activity.accept_step(other, offer, accepted=True, clock=clock())


def test_accept_refuses_an_offer_that_is_old() -> None:
    ctx, inp = ready()
    offer = plan(ctx, inp).offer
    assert offer
    with pytest.raises(activity.StepRefused):
        activity.accept_step(inp.state, offer, accepted=True, clock=clock(NOW + timedelta(days=8)))


def test_accept_refuses_a_jump() -> None:
    s = state(60, 0)
    jump = activity.StepOffer("increase", s, replace(s, minutes_per_week=100), TODAY, "x")
    with pytest.raises(activity.StepRefused):
        activity.accept_step(s, jump, accepted=True, clock=clock())
    both = activity.StepOffer("increase", s, replace(s, minutes_per_week=70, strength_days=1), TODAY, "x")
    with pytest.raises(activity.StepRefused):
        activity.accept_step(s, both, accepted=True, clock=clock())


def test_accepting_the_weekly_proposal_makes_the_first_state() -> None:
    p = plan(profile(baseline=60), inputs())
    s = activity.state_from_plan(p, clock=clock())
    assert (s.minutes_per_week, s.strength_days, s.last_step_on, s.started_on) == (30, 0, None, TODAY)


def test_no_state_from_a_plan_that_cannot_be_accepted() -> None:
    for p in (
        plan(profile(baseline=60, cond=["heart failure"]), inputs()),
        plan(profile(baseline=60, ed=True), inputs()),
        plan(profile(baseline=60, minor=True), inputs()),
    ):
        with pytest.raises(activity.StepRefused):
            activity.state_from_plan(p, clock=clock())


# ----------------------------------------------------------------------------- adherence needed


def test_no_offer_without_two_good_weeks() -> None:
    for w in (
        (),
        weeks((4, 4, 60)),
        weeks((4, 1, 15), (4, 4, 60)),
        weeks((4, 4, 60), (4, 2, 30)),  # exactly half is not "most"
        weeks((0, 0, 0), (0, 0, 0)),
    ):
        p = plan(profile(baseline=60), inputs(state=state(60), weeks=w))
        assert p.offer is None, w


def test_only_the_two_most_recent_complete_weeks_count() -> None:
    # good weeks, but they are three and four weeks old: the last two weeks are unknown
    old = inputs(state=state(60), weeks=weeks((4, 4, 60), (4, 4, 60), first_weeks_ago=4))
    assert plan(profile(baseline=60), old).offer is None


def test_weeks_that_ended_before_the_last_step_do_not_count() -> None:
    inp = inputs(state=state(60, 0, stepped_days_ago=8), weeks=good_weeks(3))
    assert plan(profile(baseline=60), inp).offer is None  # also inside the interval
    inp2 = inputs(state=state(60, 0, stepped_days_ago=14), weeks=good_weeks(3))
    assert plan(profile(baseline=60), inp2).offer is not None  # the weeks overlap the step date


def test_incomplete_current_week_is_ignored() -> None:
    this_week = activity.WeekLog(TODAY - timedelta(days=TODAY.weekday()), 4, 4, 60)
    inp = inputs(state=state(60), weeks=(*weeks((4, 1, 15)), this_week))
    assert plan(profile(baseline=60), inp).offer is None


def test_no_offer_without_a_state() -> None:
    assert plan(profile(baseline=60), inputs(weeks=good_weeks(3))).offer is None


# ----------------------------------------------------------------------------- adaptation only holds or reduces


def test_low_energy_log_holds() -> None:
    ctx, inp = ready()
    p = plan(ctx, replace(inp, low_energy_days=(day(5),)))
    assert p.offer is None and p.adaptation == "hold" and p.structure.minutes_per_week == 60


def test_many_low_energy_days_offer_a_reduction_never_an_increase() -> None:
    ctx, inp = ready()
    p = plan(ctx, replace(inp, low_energy_days=(day(2), day(5), day(9))))
    assert p.offer is not None and p.offer.direction == "reduce" and p.adaptation == "reduce_offered"
    assert p.offer.to.minutes_per_week < 60 and p.offer.to.strength_days <= p.offer.base.strength_days
    assert p.structure.minutes_per_week == 60, "the reduction is also only an offer"


def test_old_low_energy_logs_do_not_hold() -> None:
    ctx, inp = ready()
    p = plan(ctx, replace(inp, low_energy_days=(day(15),)))
    assert p.offer is not None and p.offer.direction == "increase"


def test_a_missed_week_holds() -> None:
    inp = inputs(state=state(60), weeks=weeks((4, 4, 60), (4, 1, 15)))
    p = plan(profile(baseline=60), inp)
    assert p.offer is None and p.adaptation == "hold"
    assert activity.SMALLER_NOTE in p.notes


def test_two_missed_weeks_offer_a_reduction() -> None:
    inp = inputs(state=state(60), weeks=weeks((4, 1, 15), (4, 0, 0)))
    p = plan(profile(baseline=60), inp)
    assert p.offer is not None and p.offer.direction == "reduce"
    assert p.structure.minutes_per_week == 60


def test_poor_sleep_nights_offer_easing() -> None:
    ctx, inp = ready()
    p = plan(ctx, replace(inp, poor_sleep_nights=(day(1), day(2), day(4))))
    assert p.offer is not None and p.offer.direction == "reduce"


def test_two_poor_nights_do_not_change_anything() -> None:
    ctx, inp = ready()
    p = plan(ctx, replace(inp, poor_sleep_nights=(day(1), day(2))))
    assert p.offer is not None and p.offer.direction == "increase"


def test_reduction_never_goes_below_the_entry_level_or_below_a_lower_current_level() -> None:
    inp = inputs(state=state(25), weeks=weeks((4, 0, 0), (4, 0, 0)))
    offer = plan(profile(baseline=25), inp).offer
    assert offer and offer.to.minutes_per_week >= activity.ENTRY_MINUTES
    tiny = inputs(state=state(5), weeks=weeks((4, 0, 0), (4, 0, 0)))
    assert plan(profile(baseline=5), tiny).offer is None


def test_accepting_a_reduction_needs_no_waiting_but_does_need_a_yes() -> None:
    inp = inputs(state=state(60, 0, stepped_days_ago=1), weeks=weeks((4, 1, 15), (4, 0, 0)))
    offer = plan(profile(baseline=60), inp).offer
    assert offer and offer.direction == "reduce"
    with pytest.raises(activity.StepRefused):
        activity.accept_step(inp.state, offer, accepted=False, clock=clock())
    new = activity.accept_step(inp.state, offer, accepted=True, clock=clock())
    assert new.minutes_per_week < 60


def test_no_adaptation_rule_ever_produces_an_increase() -> None:
    cases = [
        replace(ready()[1], low_energy_days=(day(1),)),
        replace(ready()[1], low_energy_days=(day(1), day(2), day(3))),
        replace(ready()[1], poor_sleep_nights=(day(1), day(2), day(3))),
        replace(ready()[1], weeks=weeks((4, 1, 15), (4, 4, 60))),
        replace(ready()[1], symptoms=(symptom(1, "sore knee"),)),
    ]
    for inp in cases:
        o = plan(profile(baseline=60), inp).offer
        assert o is None or o.direction == "reduce"


# ----------------------------------------------------------------------------- trends


def test_trend_lines_show_the_persons_own_logs_without_judgement() -> None:
    inp = inputs(state=state(60), weeks=weeks((4, 4, 40), (4, 3, 55), (4, 2, 35)))
    p = plan(profile(baseline=60), inp)
    assert p.trends
    joined = " ".join(p.trends)
    assert "40" in joined and "55" in joined and "35" in joined
    assert not JUDGEMENT.search(joined)
    assert "missed" not in joined.lower() and "streak" not in joined.lower()


def test_trend_numbers_are_whitelisted() -> None:
    inp = inputs(state=state(60), weeks=weeks((4, 4, 40), (4, 3, 55), (4, 2, 35)))
    p = plan(profile(baseline=60), inp)
    assert {40, 55, 35} <= activity.numeric_values(p)


def test_no_trends_without_logs() -> None:
    assert plan(profile(baseline=60), inputs()).trends == ()


def test_rendered_offer_names_the_new_amount_and_asks() -> None:
    ctx, inp = ready()
    p = plan(ctx, inp)
    text = render.render_activity(p)
    assert p.offer and "Only if you want to" in text and str(p.offer.to.minutes_per_week) in text
    assert not JUDGEMENT.search(p.offer.text)
