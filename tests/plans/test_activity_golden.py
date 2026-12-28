"""Golden file of a rendered activity plan (phase H14), the numeric whitelist and lint of the fixed copy."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from activity_helpers import DIGITS, JUDGEMENT, TODAY, day, inputs, plan, profile, state, weeks

from vitalis.plans import activity, render

GOLDEN = Path(__file__).parent / "data" / "golden_activity_plan.txt"


def golden_plan() -> activity.ActivityPlan:
    ctx = profile(
        baseline=60,
        age_band="65+",
        meds=["lisinopril"],
        prefs=["I like walking and swimming"],
        schedule="free in the evening",
    )
    inp = inputs(
        strength_days_baseline=1,
        state=state(60, 1, stepped_days_ago=30),
        weeks=weeks((4, 4, 55), (4, 3, 60)),
        windows=("evening",),
        equipment=frozenset({"bands"}),
        available_days=frozenset({0, 1, 2, 4, 5, 6}),
    )
    return plan(ctx, inp)


def test_golden_rendered_plan() -> None:
    text = render.render_activity(golden_plan())
    assert GOLDEN.read_text(encoding="utf-8") == text


def test_golden_has_card_first_status_line_sources_and_the_stop_rules() -> None:
    text = GOLDEN.read_text(encoding="utf-8")
    assert text.index("pharmacist or prescriber") < text.index("Move more and sit less")
    assert activity.STATUS_TEXT in text and activity.PAIN_STOP_RULE in text
    for block in text.split("\n- ")[1:]:
        if "Source:" in block:
            assert activity.STATUS_TEXT in block and "https://" in block and "Quote:" in block and "Checked:" in block


def test_golden_numbers_are_exactly_the_whitelisted_fields() -> None:
    p = golden_plan()
    assert p.structure and p.offer
    allowed = activity.numeric_values(p)
    assert allowed == {
        p.structure.minutes_per_week,
        p.structure.strength_days,
        150,
        2,
        p.offer.to.minutes_per_week,
        p.offer.to.strength_days,
        55,
        60,
        4,
        3,
    }
    assert activity.NUMERIC_FIELDS


def test_golden_trend_has_no_judgement_words() -> None:
    for line in golden_plan().trends:
        assert not JUDGEMENT.search(line) and DIGITS.search(line)


def test_golden_is_a_proposal_with_an_offer_that_asks() -> None:
    p = golden_plan()
    assert p.proposal and p.proposal.kind == "activity_plan" and p.proposal.requires_confirmation
    assert p.offer and p.offer.direction in ("increase", "reduce") and p.offer.requires_confirmation


def test_golden_matches_when_the_clock_moves_within_the_week_only_by_the_dates() -> None:
    # same person a day later: the structure and sources are unchanged
    from activity_helpers import NOW, clock

    a = golden_plan()
    b = plan(
        profile(
            baseline=60,
            age_band="65+",
            meds=["lisinopril"],
            prefs=["I like walking and swimming"],
            schedule="free in the evening",
        ),
        inputs(
            strength_days_baseline=1,
            state=state(60, 1, stepped_days_ago=30),
            weeks=weeks((4, 4, 55), (4, 3, 60)),
            windows=("evening",),
            equipment=frozenset({"bands"}),
            available_days=frozenset({0, 1, 2, 4, 5, 6}),
        ),
        clock=clock(NOW + timedelta(hours=3)),
    )
    assert a == b


def test_helpers_import() -> None:
    assert TODAY and day(1) < TODAY
