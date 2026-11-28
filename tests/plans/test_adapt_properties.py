# ruff: noqa: E501
"""Property tests (phase H16): adaptation only holds or reduces, never raises any quantity, safety paths show cards only."""

from __future__ import annotations

from datetime import timedelta

from adapt_helpers import BANNED, TODAY, inp, records, shown
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from vitalis.db.plan_repo import ADAPTATION_REASON_CODES, ADAPTATIONS
from vitalis.plans import activity, adapt

SETTINGS = settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
days_ago = st.lists(st.integers(-5, 25), max_size=8)
week_logs = st.lists(
    st.builds(lambda i, p, d, m: activity.WeekLog(TODAY - timedelta(days=TODAY.weekday() + 7 * i), p, min(d, p), m), st.integers(1, 5), st.integers(0, 7), st.integers(0, 7), st.integers(0, 400)),
    max_size=5, unique_by=lambda w: w.week_start,
)  # fmt: skip
states = st.one_of(
    st.none(),
    st.builds(lambda m, s: activity.PlanState(m, s, None, TODAY - timedelta(days=90)), st.integers(1, 150), st.integers(0, 2)),
)
symptom_lists = st.lists(st.builds(lambda d, t: activity.SymptomEntry(TODAY - timedelta(days=d), t), st.integers(-3, 25), st.sampled_from(["", "headache", "sore knee", "chest pain", "<b>x</b>"])), max_size=3)
inputs = st.builds(
    lambda *a: inp(state=a[0], weeks=tuple(a[1]), low_energy_days=tuple(TODAY - timedelta(days=d) for d in a[2]), poor_sleep_nights=tuple(TODAY - timedelta(days=d) for d in a[3]), symptoms=tuple(a[4]), ed_caution=a[5], minor=a[6], stale=a[7], gate_hold=a[8]),
    states, week_logs, days_ago, days_ago, symptom_lists, st.booleans(), st.booleans(), st.booleans(), st.booleans(),
)  # fmt: skip


@SETTINGS
@given(inputs)
def test_adaptation_output_never_increases_any_plan_quantity(i) -> None:
    res = adapt.adapt(i)
    if res.proposal is None:
        return
    base, to = res.proposal.base, res.proposal.to
    assert base == i.state
    assert to.minutes_per_week <= base.minutes_per_week and to.strength_days <= base.strength_days
    assert (to.minutes_per_week, to.strength_days) != (base.minutes_per_week, base.strength_days)
    assert base.minutes_per_week - to.minutes_per_week <= adapt.STEP_MINUTES
    assert to.minutes_per_week >= min(adapt.ENTRY_MINUTES, base.minutes_per_week)


@SETTINGS
@given(inputs)
def test_only_hold_reduce_or_frozen_with_known_codes(i) -> None:
    res = adapt.adapt(i)
    for rec in res.records:
        assert rec.adaptation in ADAPTATIONS and rec.reason_code in ADAPTATION_REASON_CODES
    assert res.status in adapt.STATUSES
    assert len(set(records(res))) == len(res.records)


@SETTINGS
@given(inputs)
def test_a_proposal_exists_only_when_no_safety_path_applies(i) -> None:
    res = adapt.adapt(i)
    recent = [s for s in i.symptoms if (TODAY - s.day).days <= adapt.SYMPTOM_DAYS]
    if recent:
        assert res.status == "symptom_cards" and res.proposal is None and res.notes == () and res.cards
    elif i.ed_caution or i.minor:
        assert res.status == "frozen" and res.proposal is None
    elif i.stale:
        assert res.status == "refused_stale" and res.proposal is None
    elif i.gate_hold:
        assert res.proposal is None
    if res.proposal is not None:
        assert res.status == "reduce_offered" and not (recent or i.ed_caution or i.minor or i.stale or i.gate_hold)


@SETTINGS
@given(inputs)
def test_no_banned_word_in_any_adaptation_string_and_digits_only_in_the_proposal(i) -> None:
    res = adapt.adapt(i)
    for text in shown(res):
        assert not BANNED.search(text), text
        assert "script" not in text and "<" not in text
    for text in (*res.notes, *([res.message] if res.message else [])):
        assert not any(ch.isdigit() for ch in text), text


@SETTINGS
@given(inputs)
def test_deterministic(i) -> None:
    assert adapt.adapt(i) == adapt.adapt(i)
