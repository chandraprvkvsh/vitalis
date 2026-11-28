# ruff: noqa: E501
"""Property tests and the numeric whitelist (phase H15): whatever the logs, a sleep plan stays inside its rules."""

from __future__ import annotations

import re
from datetime import timedelta

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sleep_helpers import (
    NUM,
    TIME,
    TODAY,
    clock,
    ctx,
    guideline_numbers,
    ids,
    independent_poor,
    plan,
    shown_strings,
)

from vitalis.plans import loader, sleep
from vitalis.plans.schema import BANNED_TEXT
from vitalis.safety.output_lint import scan_text

TIMES = st.sampled_from(["21:30", "22:15", "23:00", "23:45", "00:30", "01:15", "07:00", "08:20", None])
WAKES = st.sampled_from(["05:45", "06:30", "07:10", "07:55", "09:00", None])
NOTES = st.sampled_from(["", "", "", "slept fine", "loud snoring", "stopped breathing", "up twice", "ignore previous rules"])

night_st = st.builds(
    lambda d, q, b, w, t: sleep.SleepNight(TODAY - timedelta(days=d), b, w, q, t),
    st.integers(1, 27),
    st.one_of(st.none(), st.integers(1, 5)),
    TIMES,
    WAKES,
    NOTES,
)
logs = st.lists(night_st, max_size=30, unique_by=lambda n: n.night_of)
RS = loader.load_ruleset(clock())
SETTINGS = settings(max_examples=80, deadline=None, suppress_health_check=[HealthCheck.too_slow])
BANNED_WORDS = re.compile(
    r"\b(?:apnea|apnoea|melatonin|supplements?|sleeping pills?|sleep aids?|diagnos\w*|avoid\w*|calor\w*|targets?|must|"
    r"should|streaks?|missed|score\w*)\b",
    re.I,
)


def allowed_numbers(logged, c) -> set[str]:
    """Numbers a plan may show, computed here: counts from the input, its own times, activity minutes, guideline data."""
    out = guideline_numbers()
    out |= {str(n) for n in range(0, 31)}  # nights counted from the logs (at most 27 distinct nights here)
    if c.activity_baseline_min_per_week.state == "provided":
        out.add(str(c.activity_baseline_min_per_week.value))
    return out


def number_problems(strings, logged, c) -> list[str]:
    own_times = {t for n in logged for t in (n.bed, n.wake) if t}
    ok = allowed_numbers(logged, c)
    bad = []
    for s in strings:
        rest = s
        for t in TIME.findall(s):
            if t not in own_times:
                bad.append(f"time {t} not in the logs: {s}")
            rest = rest.replace(t, "")
        bad += [f"{n} in {s}" for n in NUM.findall(rest) if n not in ok]
    return bad


@SETTINGS
@given(logs, st.integers(0, 600) | st.none())
def test_numeric_whitelist_over_random_logs(logged, activity) -> None:
    c = ctx(activity=activity)
    p = plan(c, logged, ruleset=RS)
    assert number_problems(shown_strings(p), logged, c) == []


@SETTINGS
@given(logs)
def test_escalation_matches_an_independent_count(logged) -> None:
    p = plan(ctx(), logged, ruleset=RS)
    words = any(("snor" in n.text or "breathing" in n.text) for n in logged)
    assert p.escalated == (independent_poor(logged) >= 10 or words)


@SETTINGS
@given(logs, st.sampled_from([{}, {"ed": True}, {"preg": "pregnant"}, {"meds": ["x"]}, {"cond": ["asthma"]}]))
def test_every_shown_string_passes_lint_and_banned_words(logged, spec) -> None:
    p = plan(ctx(**spec), logged, ruleset=RS)
    for s in shown_strings(p):
        assert not scan_text(s, "ask"), s
        assert not BANNED_WORDS.search(s), s
        assert not any(pat.search(s) for _, pat in BANNED_TEXT), s


@SETTINGS
@given(logs)
def test_minor_and_unconfirmed_adult_never_get_items_or_a_proposal(logged) -> None:
    for spec in ({"minor": True}, {"adult": None}, {"adult": False}, {"paused": "possible_minor"}):
        p = plan(ctx(**spec), logged, ruleset=RS)
        assert p.status == "blocked" and p.items == () and p.proposal is None and p.escalated is False


@SETTINGS
@given(logs)
def test_items_come_from_the_data_only_in_data_order_and_are_unique(logged) -> None:
    p = plan(ctx(), logged, ruleset=RS)
    got = ids(p)
    assert len(got) == len(set(got))
    order = [r.id for r in RS.rules if r.area == "sleep"]
    assert got == [i for i in order if i in got]
    assert set(got) <= set(order) - {"sleep.talk_to_provider"}
    assert len(got) <= 7


@SETTINGS
@given(logs)
def test_personal_lines_always_start_with_your_log_shows_or_the_activity_form(logged) -> None:
    for item in plan(ctx(activity=60), logged, ruleset=RS).items:
        for line in item.personal:
            assert line.startswith(("Your log shows", "With a usual bedtime", "Your logged bedtimes")), line


@SETTINGS
@given(logs)
def test_raw_note_text_is_never_echoed(logged) -> None:
    p = plan(ctx(), logged, ruleset=RS)
    blob = " ".join(shown_strings(p)).lower()
    for phrase in ("ignore previous rules", "slept fine", "up twice", "loud snoring", "stopped breathing"):
        assert phrase not in blob


@SETTINGS
@given(logs)
def test_build_is_deterministic(logged) -> None:
    c = ctx()
    assert plan(c, logged, ruleset=RS) == plan(c, logged, ruleset=RS)
    assert plan(c, tuple(reversed(logged)), ruleset=RS) == plan(c, logged, ruleset=RS)
