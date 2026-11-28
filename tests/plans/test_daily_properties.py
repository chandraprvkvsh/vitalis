# ruff: noqa: E501
"""Property tests (phase H15): the daily list never exceeds three, only shrinks with low energy or quiet days, and
never shows an area that the gates switched off."""

from __future__ import annotations

import re

from daily_helpers import ALL_ACCEPTED, NUM, TODAY, build, day, ev, low, shown_strings
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sleep_helpers import clock, ctx, guideline_numbers

from vitalis.plans import daily, loader
from vitalis.safety.output_lint import scan_text

RS = loader.load_ruleset(clock())
SETTINGS = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
rule_sets = st.lists(st.sampled_from([*ALL_ACCEPTED, "nut.often.pulses", "act.strength", "sleep.caffeine_early"]), max_size=9)
events = st.lists(
    st.builds(lambda d, e: ev(d, e), st.integers(0, 12), st.sampled_from(["done", "tiny_done", "skipped", "note"])), max_size=12
)
energy = st.lists(st.builds(lambda d, q: low(d, q), st.integers(0, 8), st.integers(1, 5)), max_size=8)
personas = st.sampled_from(
    [{}, {"ed": True}, {"preg": "pregnant"}, {"cond": ["asthma"]}, {"cond": ["type 2 diabetes"]}, {"meds": ["x"]},
     {"cond": ["chronic kidney disease"]}, {"minor": True}, {"adult": None}]
)  # fmt: skip
BANNED = re.compile(r"\b(?:streaks?|missed|scores?|failed|behind|points|must|should|calor\w*|targets?|avoid\w*)\b", re.I)


@SETTINGS
@given(rule_sets, events, energy, personas, st.integers(0, 30))
def test_never_more_than_three_and_never_more_than_the_cap(rules, evs, en, persona, offset) -> None:
    v = build(ctx(**persona), rules=tuple(rules), on=day(offset), events=tuple(evs), energy=tuple(en), ruleset=RS)
    assert len(v.actions) <= daily.MAX_DAILY_ITEMS
    assert len(v.actions) <= v.cap <= daily.MAX_DAILY_ITEMS
    assert len({a.rule_id for a in v.actions}) == len(v.actions)


@SETTINGS
@given(rule_sets, events, energy)
def test_more_signals_never_raise_the_cap_or_the_count(rules, evs, en) -> None:
    base = build(rules=tuple(rules), events=tuple(evs), energy=tuple(en), ruleset=RS)
    more_energy = build(rules=tuple(rules), events=tuple(evs), energy=(*en, low(0, 1)))
    more_skips = build(rules=tuple(rules), events=(*evs, ev(0, "skipped"), ev(0, "skipped")), energy=tuple(en))
    for worse in (more_energy, more_skips):
        assert worse.cap <= base.cap
        assert len(worse.actions) <= len(base.actions)


@SETTINGS
@given(rule_sets, personas)
def test_areas_the_gates_switch_off_never_appear(rules, persona) -> None:
    v = build(ctx(**persona), rules=tuple(rules), ruleset=RS)
    areas = {a.area for a in v.actions if a.kind == "plan_item"}
    if persona in ({"minor": True}, {"adult": None}):
        assert v.actions == ()
    if persona == {"ed": True} or persona == {"cond": ["chronic kidney disease"]}:
        assert "nutrition" not in areas
    if persona == {"ed": True}:
        assert "activity" not in areas
    if persona in ({"preg": "pregnant"}, {"cond": ["type 2 diabetes"]}, {"cond": ["asthma"]}):
        assert "nutrition" not in areas or persona == {"cond": ["asthma"]}
        assert "activity" not in areas


@SETTINGS
@given(rule_sets, events, energy, st.lists(st.text(max_size=30), max_size=3))
def test_a_symptom_entry_always_empties_the_list(rules, evs, en, entries) -> None:
    entries = [e for e in entries if e.strip()]
    if not entries:
        return
    v = build(rules=tuple(rules), events=tuple(evs), energy=tuple(en), new_symptom_entries=tuple(entries), ruleset=RS)
    assert v.status == "paused_symptom" and v.actions == ()


@SETTINGS
@given(rule_sets, events, energy, personas)
def test_strings_pass_lint_and_numbers_are_only_counts_from_inputs(rules, evs, en, persona) -> None:
    v = build(ctx(**persona), rules=tuple(rules), events=tuple(evs), energy=tuple(en), ruleset=RS)
    if v.status != "ok":
        return  # fixed safety cards (for example the minor card's age line) are lint-tested at source
    days_logged = len({e.local_date for e in evs if e.event in ("done", "tiny_done") and 0 <= (TODAY - e.local_date).days <= 6})
    allowed = {str(days_logged)} | guideline_numbers()
    for s in shown_strings(v):
        assert not scan_text(s, "ask"), s
        assert not BANNED.search(s), s
        assert set(NUM.findall(s)) <= allowed, s


@SETTINGS
@given(rule_sets, st.integers(0, 60))
def test_every_action_traces_to_a_loaded_rule_or_the_fixed_prompts(rules, offset) -> None:
    known = {r.id: r for r in RS.rules}
    for a in build(rules=tuple(rules), on=day(offset), ruleset=RS).actions:
        if a.kind == "plan_item":
            assert a.rule_id in known and a.source_id == known[a.rule_id].source_id and a.text.endswith(known[a.rule_id].text)
        else:
            assert a.rule_id in {"prompt.log_sleep", "prompt.log_activity"}
