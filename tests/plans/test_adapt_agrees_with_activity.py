# ruff: noqa: E501
"""The adaptation rules and the activity builder must never disagree about when to ease the plan (phase H16)."""

from __future__ import annotations

import itertools

import pytest
from activity_helpers import plan as activity_plan
from activity_helpers import profile
from adapt_helpers import inp, low_days, poor_nights, state, weeks

from vitalis.plans import activity, adapt

LOW = [(), low_days(1), low_days(1, 2), low_days(1, 2, 3), low_days(14, 13, 12)]
SLEEP = [(), poor_nights(1, 2), poor_nights(1, 2, 3), poor_nights(6, 5, 7)]
MISSED, GOOD = (4, 1, 10), (4, 4, 60)
WEEKS = [(), weeks(GOOD, GOOD), weeks(GOOD, MISSED), weeks(MISSED, MISSED), weeks(MISSED, GOOD)]


@pytest.mark.parametrize(("low", "sleep", "wk"), list(itertools.product(LOW, SLEEP, WEEKS)))
def test_adapt_eases_exactly_when_the_activity_builder_offers_an_easing_step(low, sleep, wk) -> None:
    base = state(60, 0)
    ctx = profile(baseline=60)
    built = activity_plan(ctx, activity.ActivityInputs(state=base, weeks=wk, low_energy_days=low, poor_sleep_nights=sleep))
    mine = adapt.adapt(inp(state=base, weeks=wk, low_energy_days=low, poor_sleep_nights=sleep))
    theirs = built.offer is not None and built.offer.direction == "reduce"
    assert (mine.proposal is not None) == theirs
    if theirs:
        assert (mine.proposal.to.minutes_per_week, mine.proposal.to.strength_days) == (built.offer.to.minutes_per_week, built.offer.to.strength_days)
    # and the builder's hold flag matches mine
    assert (built.adaptation in ("hold", "reduce_offered")) == (mine.status in ("held", "reduce_offered"))
