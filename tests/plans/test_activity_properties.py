"""Property tests (phase H14): under the ceiling, starts low, never climbs alone."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from activity_helpers import (
    BANNED,
    CEILING_MINUTES,
    CEILING_STRENGTH,
    DIGITS,
    JUDGEMENT,
    TODAY,
    clock,
    plan,
    profile,
    shown_strings,
    strip_known,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from vitalis.plans import activity, render
from vitalis.safety.output_lint import scan_text

SETTINGS = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])

CARDIAC = ["heart failure", "angina", "pacemaker", "atrial fibrillation", "heart attack", "cardiomyopathy", "stent"]
PREG = ["pregnant", "postpartum", "planning"]

baselines = st.one_of(st.none(), st.integers(0, 600))
strengths = st.one_of(st.none(), st.integers(0, 7))


@st.composite
def week_logs(draw: st.DrawFn) -> tuple[activity.WeekLog, ...]:
    monday = TODAY - timedelta(days=TODAY.weekday())
    n = draw(st.integers(0, 5))
    out = []
    for i in range(n):
        planned = draw(st.integers(0, 7))
        done = draw(st.integers(0, planned))
        out.append(activity.WeekLog(monday - timedelta(days=7 * (n - i)), planned, done, draw(st.integers(0, 400))))
    return tuple(out)


@st.composite
def states(draw: st.DrawFn) -> activity.PlanState | None:
    if draw(st.booleans()):
        return None
    stepped = draw(st.one_of(st.none(), st.integers(0, 90)))
    return activity.PlanState(
        minutes_per_week=draw(st.integers(1, 400)),
        strength_days=draw(st.integers(0, 5)),
        last_step_on=None if stepped is None else TODAY - timedelta(days=stepped),
        started_on=TODAY - timedelta(days=draw(st.integers(0, 120))),
    )


@st.composite
def symptom_lists(draw: st.DrawFn) -> tuple[activity.SymptomEntry, ...]:
    texts = ["sore knee", "headache", "dizzy", "tired legs", "rash", "stiff back"]
    return tuple(
        activity.SymptomEntry(TODAY - timedelta(days=draw(st.integers(0, 30))), draw(st.sampled_from(texts)))
        for _ in range(draw(st.integers(0, 3)))
    )


@st.composite
def people(draw: st.DrawFn):
    ctx = profile(baseline=draw(baselines), age_band=draw(st.sampled_from([None, "18-64", "65+"])))
    days = draw(st.sets(st.integers(0, 6), max_size=7))
    inp = activity.ActivityInputs(
        strength_days_baseline=draw(strengths),
        state=draw(states()),
        weeks=draw(week_logs()),
        symptoms=draw(symptom_lists()),
        low_energy_days=tuple(TODAY - timedelta(days=d) for d in draw(st.lists(st.integers(0, 20), max_size=4))),
        poor_sleep_nights=tuple(TODAY - timedelta(days=d) for d in draw(st.lists(st.integers(0, 10), max_size=5))),
        available_days=frozenset(days),
        windows=tuple(draw(st.lists(st.sampled_from(["morning", "midday", "afternoon", "evening"]), max_size=2))),
        equipment=frozenset(draw(st.sets(st.sampled_from(["none", "bands", "dumbbells", "gym"]), max_size=2))),
        shift_worker=draw(st.booleans()),
    )
    return ctx, inp


@SETTINGS
@given(people())
def test_never_above_the_ceiling(person) -> None:
    ctx, inp = person
    p = plan(ctx, inp)
    if p.structure:
        assert p.structure.minutes_per_week <= CEILING_MINUTES
        assert p.structure.strength_days <= CEILING_STRENGTH
    if p.offer:
        assert p.offer.to.minutes_per_week <= CEILING_MINUTES or p.offer.direction == "reduce"
        assert p.offer.to.strength_days <= CEILING_STRENGTH or p.offer.direction == "reduce"
        assert p.offer.to.minutes_per_week <= max(p.offer.base.minutes_per_week, CEILING_MINUTES)


@SETTINGS
@given(people())
def test_new_plans_start_at_the_lower_of_baseline_and_ceiling(person) -> None:
    ctx, inp = person
    inp = replace(inp, state=None)
    p = plan(ctx, inp)
    base = ctx.activity_baseline_min_per_week.value
    if p.structure:
        if base:
            assert p.structure.minutes_per_week == min(base, CEILING_MINUTES, activity.FIRST_LEVEL_MINUTES)
        else:
            assert p.structure.minutes_per_week == activity.ENTRY_MINUTES
        want = min(inp.strength_days_baseline or 0, CEILING_STRENGTH)
        assert p.structure.strength_days <= want or (want == 0 and p.structure.strength_days == 0)
        assert p.offer is None


@SETTINGS
@given(people())
def test_the_plan_never_goes_above_the_current_state(person) -> None:
    ctx, inp = person
    p = plan(ctx, inp)
    if p.structure and inp.state:
        assert p.structure.minutes_per_week <= min(inp.state.minutes_per_week, CEILING_MINUTES)
        assert p.structure.strength_days <= min(inp.state.strength_days, CEILING_STRENGTH)


@SETTINGS
@given(people())
def test_offers_are_single_small_steps_and_wait_fourteen_days(person) -> None:
    ctx, inp = person
    p = plan(ctx, inp)
    if p.offer is None or p.offer.direction != "increase":
        return
    assert inp.state is not None
    anchor = inp.state.last_step_on or inp.state.started_on
    assert (TODAY - anchor).days >= 14
    d_min = p.offer.to.minutes_per_week - p.offer.base.minutes_per_week
    d_str = p.offer.to.strength_days - p.offer.base.strength_days
    assert 0 <= d_min <= activity.STEP_MINUTES and 0 <= d_str <= 1 and (d_min > 0) != (d_str > 0)
    assert not p.frozen and p.adaptation == "none"


@SETTINGS
@given(people())
def test_symptom_in_the_last_14_days_means_frozen_and_no_offer(person) -> None:
    ctx, inp = person
    p = plan(ctx, inp)
    recent = any((TODAY - s.day).days <= 14 for s in inp.symptoms)
    if recent and p.status in ("ok", "card_first"):
        assert p.frozen and p.offer is None
    if recent:
        assert p.status != "ok" or any(c.card_id == "card.stop_rules" for c in p.cards)


@SETTINGS
@given(people(), st.sampled_from(CARDIAC), st.booleans())
def test_cardiac_terms_never_get_progression_or_a_step_above_baseline(person, term, tick) -> None:
    ctx, inp = person
    ctx = replace(ctx, conditions=activity_cond(term))
    p = plan(ctx, inp, clinician_agreed=tick)
    assert p.offer is None
    if p.structure and inp.state is None:
        base = ctx.activity_baseline_min_per_week.value or 0
        assert p.structure.minutes_per_week <= max(base, activity.ENTRY_MINUTES)
    if not tick:
        assert p.structure is None


@SETTINGS
@given(people(), st.sampled_from(PREG), st.booleans())
def test_pregnancy_never_gets_progression(person, status, tick) -> None:
    ctx, inp = person
    from vitalis.plans.context import Known

    ctx = replace(ctx, pregnancy_status=Known.provided(status))
    p = plan(ctx, inp, clinician_agreed=tick)
    assert p.offer is None
    if not tick:
        assert p.structure is None


def activity_cond(term: str):
    from vitalis.plans.context import ConditionEntry, Known

    return Known.provided((ConditionEntry(term),))


@SETTINGS
@given(people())
def test_deterministic_and_pure(person) -> None:
    ctx, inp = person
    assert plan(ctx, inp) == plan(ctx, inp)


@SETTINGS
@given(people())
def test_rest_days_and_strength_placement(person) -> None:
    ctx, inp = person
    p = plan(ctx, inp)
    if not p.structure:
        return
    s = p.structure
    names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    allowed = {names[d] for d in inp.available_days} or set(names)
    assert set(s.move_days) <= allowed
    assert len(s.rest_days) >= 2
    assert set(s.move_days) | set(s.rest_days) == set(names) and not set(s.move_days) & set(s.rest_days)
    idx = sorted(names.index(d) for d in s.strength_weekdays)
    for a, b in zip(idx, idx[1:] + idx[:1], strict=False):
        if len(idx) > 1:
            assert (b - a) % 7 != 1, "no two strength days back to back"
    assert len(s.strength_weekdays) == s.strength_days


@SETTINGS
@given(people())
def test_every_shown_string_is_clean_and_numbers_are_whitelisted(person) -> None:
    ctx, inp = person
    p = plan(ctx, inp)
    for s in shown_strings(p):
        assert not scan_text(s, "ask"), s
        assert not BANNED.search(s), s
    for s in [*p.notes, *p.trends] + (list(p.structure.lines()) if p.structure else []):
        assert not JUDGEMENT.search(s), s
    text = render.render_activity(p)
    stripped = strip_known(p, text)
    assert {int(n) for n in DIGITS.findall(stripped)} <= activity.numeric_values(p)


@SETTINGS
@given(people())
def test_status_text_and_sources_on_every_item(person) -> None:
    ctx, inp = person
    p = plan(ctx, inp)
    for item in p.items:
        assert item.status_text == activity.STATUS_TEXT
        assert item.source.url.startswith("https://") and item.source.quote and item.source.checked_on


@SETTINGS
@given(people(), st.integers(366, 2000))
def test_stale_data_never_gives_a_plan(person, days) -> None:
    ctx, inp = person
    from datetime import UTC, datetime

    later = clock(datetime(2026, 11, 28, 9, 0, tzinfo=UTC) + timedelta(days=days + 400))
    p = plan(ctx, inp, clock=later)
    assert p.status in ("refused_stale", "blocked", "red_flag", "card_only", "ask_first")
    assert p.items == () and p.structure is None and p.offer is None


def test_numeric_fields_are_exactly_the_listed_ones() -> None:
    assert set(activity.NUMERIC_FIELDS) == {
        "structure.minutes_per_week",
        "structure.strength_days",
        "structure.ceiling_minutes",
        "structure.ceiling_strength_days",
        "offer.to_minutes_per_week",
        "offer.to_strength_days",
        "trend.week_minutes",
        "trend.sessions_done",
        "trend.sessions_planned",
    }
