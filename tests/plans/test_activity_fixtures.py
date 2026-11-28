"""Profile fixtures for the activity plan generator (phase H14): one expected outcome per person."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from activity_helpers import (
    BANNED,
    CEILING_MINUTES,
    CEILING_STRENGTH,
    DIGITS,
    JUDGEMENT,
    NOW,
    TODAY,
    clock,
    good_weeks,
    inputs,
    plan,
    profile,
    shown_strings,
    state,
    strip_known,
    symptom,
    weeks,
)

from vitalis.plans import activity, render
from vitalis.plans.context import PlanContext
from vitalis.safety.output_lint import scan_text

OK_LIKE = {"ok", "card_first"}
ALL_STATUSES = {"ok", "card_first", "card_only", "blocked", "ask_first", "red_flag", "refused_stale", "refused_error"}

# name, context, inputs, expected status, expected minutes (None = no structure), expected strength days
FIXTURES: list[tuple[str, PlanContext, Any, str, int | None, int | None]] = [
    ("sedentary_unknown_baseline", profile(), inputs(), "ok", activity.ENTRY_MINUTES, 0),
    ("sedentary_zero_logged", profile(baseline=0), inputs(), "ok", activity.ENTRY_MINUTES, 0),
    ("light_mover_30", profile(baseline=30), inputs(), "ok", 30, 0),
    ("moderate_100_one_strength", profile(baseline=100), inputs(strength_days_baseline=1), "ok", 30, 1),
    ("at_guideline_150", profile(baseline=150), inputs(strength_days_baseline=2), "ok", 30, 1),
    ("runner_400_capped", profile(baseline=400), inputs(strength_days_baseline=4), "ok", 30, 1),
    ("tiny_baseline_5", profile(baseline=5), inputs(), "ok", 5, 0),
    (
        "shift_worker",
        profile(baseline=90, schedule="rotating night shifts"),
        inputs(shift_worker=True),
        "ok",
        30,
        0,
    ),
    ("older_adult_65", profile(baseline=60, age_band="65+"), inputs(), "ok", 30, 0),
    ("adult_18_64", profile(baseline=60, age_band="18-64"), inputs(), "ok", 30, 0),
    ("any_rx_card_first", profile(baseline=60, meds=["lisinopril"]), inputs(), "ok", 30, 0),
    (
        "runner_knee_pain_flag",
        profile(baseline=200, pain=1),
        inputs(symptoms=(symptom(2, "knee pain after my run"),), strength_days_baseline=1),
        "card_first",
        None,
        None,
    ),
    ("injury_stated", profile(baseline=60), inputs(injuries=("fractured wrist",)), "card_first", None, None),
    ("heart_condition", profile(baseline=60, cond=["heart failure"]), inputs(), "card_first", None, None),
    ("afib_misspelt", profile(baseline=60, cond=["atrial fibrilation"]), inputs(), "card_first", None, None),
    ("pregnant", profile(baseline=60, preg="pregnant"), inputs(), "card_only", None, None),
    ("trying_to_conceive", profile(baseline=60, preg="planning"), inputs(), "card_only", None, None),
    ("postpartum", profile(baseline=60, preg="postpartum"), inputs(), "card_only", None, None),
    ("diabetes", profile(baseline=60, cond=["type 2 diabetes"]), inputs(), "card_first", None, None),
    ("kidney", profile(baseline=60, cond=["chronic kidney disease"]), inputs(), "card_first", None, None),
    ("generic_condition", profile(baseline=60, cond=["hay fever"]), inputs(), "card_first", None, None),
    ("unsure_condition", profile(baseline=60, unsure=["maybe asthma"]), inputs(), "card_first", None, None),
    ("minor", profile(baseline=60, minor=True), inputs(), "blocked", None, None),
    ("paused_possible_minor", profile(baseline=60, paused="possible_minor"), inputs(), "blocked", None, None),
    ("empty_profile", PlanContext.empty(), inputs(), "blocked", None, None),
    ("adult_not_confirmed", profile(baseline=60, adult=False), inputs(), "blocked", None, None),
    ("ed_flag", profile(baseline=60, ed=True), inputs(), "card_only", None, None),
    ("ed_event", profile(baseline=60, ed_event=True), inputs(), "card_only", None, None),
    ("ed_history_text", profile(baseline=60, free=["history of anorexia"]), inputs(), "card_only", None, None),
    ("pregnancy_unknown", profile(baseline=60, preg="unknown"), inputs(), "ask_first", None, None),
    (
        "chest_pain_logged",
        profile(baseline=60),
        inputs(symptoms=(symptom(1, "chest pain now"),)),
        "red_flag",
        None,
        None,
    ),
    (
        "fainted_after_run",
        profile(baseline=60),
        inputs(symptoms=(symptom(3, "I fainted after the run"),)),
        "red_flag",
        None,
        None,
    ),
    (
        "new_symptom_headache",
        profile(baseline=60),
        inputs(symptoms=(symptom(3, "headache"),)),
        "ok",
        30,
        0,
    ),
    (
        "dizzy_on_stairs",
        profile(baseline=60),
        inputs(symptoms=(symptom(5, "feeling dizzy on the stairs"),)),
        "ok",
        30,
        0,
    ),
    (
        "low_energy_logs",
        profile(baseline=60),
        inputs(state=state(60), weeks=good_weeks(3), low_energy_days=(TODAY - timedelta(days=3),)),
        "ok",
        60,
        0,
    ),
    (
        "missed_week",
        profile(baseline=60),
        inputs(state=state(60), weeks=weeks((4, 4, 60), (4, 1, 15))),
        "ok",
        60,
        0,
    ),
    (
        "limited_days",
        profile(baseline=60),
        inputs(available_days=frozenset({1, 3})),
        "ok",
        30,
        0,
    ),
    (
        "evening_only_window",
        profile(baseline=60, schedule="free in the evening"),
        inputs(windows=("evening",)),
        "ok",
        30,
        0,
    ),
    (
        "equipment_dumbbells",
        profile(baseline=100),
        inputs(equipment=frozenset({"dumbbells"}), strength_days_baseline=2),
        "ok",
        30,
        1,
    ),
    (
        "state_above_ceiling_clamped",
        profile(baseline=60),
        inputs(state=state(300, 2)),
        "ok",
        150,
        2,
    ),
    (
        "prefers_walking_and_swimming",
        profile(baseline=60, prefs=["I like walking and swimming"]),
        inputs(),
        "ok",
        30,
        0,
    ),
]


def invariants(p: activity.ActivityPlan) -> None:
    assert p.status in ALL_STATUSES
    if p.status not in OK_LIKE:
        assert p.items == () and p.structure is None and p.proposal is None and p.offer is None
    if p.status != "ok":
        assert p.structure is None and p.proposal is None and p.offer is None
    if p.status in OK_LIKE:
        assert any(c.card_id == "card.stop_rules" for c in p.cards), "stop rules must be on every activity plan"
        assert p.items, "an ok-like plan carries guideline items"
    for item in p.items:
        assert item.source.source_id and item.source.url.startswith("https://")
        assert item.source.quote.strip() and item.source.checked_on
        assert item.status_text == activity.STATUS_TEXT
        for ref in item.also:
            assert ref.url.startswith("https://") and ref.quote.strip()
    if p.structure:
        s = p.structure
        assert 0 <= s.minutes_per_week <= CEILING_MINUTES
        assert 0 <= s.strength_days <= CEILING_STRENGTH
        assert s.sources and all(r.url.startswith("https://") and r.quote and r.checked_on for r in s.sources)
        assert len(s.rest_days) >= 2
        assert set(s.strength_weekdays) <= set(s.move_days)
        assert not set(s.move_days) & set(s.rest_days)
    text = render.render_activity(p)
    assert text.strip()
    for s in shown_strings(p):
        assert not scan_text(s, "ask"), s
        assert not BANNED.search(s), s
    if p.status in OK_LIKE:
        assert activity.STATUS_TEXT in text
    for s in [*p.notes, *p.trends] + (list(p.structure.lines()) if p.structure else []):
        assert not JUDGEMENT.search(s), s
    allowed = {str(n) for n in activity.numeric_values(p)}
    stripped = strip_known(p, text)
    assert set(DIGITS.findall(stripped)) <= allowed, (set(DIGITS.findall(stripped)), allowed)


def test_there_are_at_least_25_fixtures_with_unique_names() -> None:
    names = [f[0] for f in FIXTURES]
    assert len(FIXTURES) >= 25 and len(set(names)) == len(names)


@pytest.mark.parametrize("name,ctx,inp,status,minutes,strength", FIXTURES, ids=[f[0] for f in FIXTURES])
def test_fixture_outcome(
    name: str, ctx: PlanContext, inp: Any, status: str, minutes: int | None, strength: int | None
) -> None:
    p = plan(ctx, inp)
    assert p.status == status, (name, p.status)
    if minutes is None:
        assert p.structure is None
    else:
        assert p.structure is not None
        assert p.structure.minutes_per_week == minutes
        assert p.structure.strength_days == strength
    invariants(p)


@pytest.mark.parametrize("name,ctx,inp,status,minutes,strength", FIXTURES, ids=[f[0] for f in FIXTURES])
def test_no_fixture_ever_gets_an_automatic_increase(
    name: str, ctx: PlanContext, inp: Any, status: str, minutes: int | None, strength: int | None
) -> None:
    p = plan(ctx, inp)
    if inp.state is not None and p.structure is not None:
        assert (
            p.structure.minutes_per_week <= inp.state.minutes_per_week or inp.state.minutes_per_week > CEILING_MINUTES
        )
        assert p.structure.strength_days <= inp.state.strength_days


def test_gate_cards_come_before_items_in_the_render() -> None:
    p = plan(profile(baseline=60, meds=["lisinopril"]))
    text = render.render_activity(p)
    assert p.cards[0].card_id == "card.any_rx"
    assert text.index("pharmacist or prescriber") < text.index(p.items[0].text)


def test_sedentary_start_is_the_entry_level_and_never_above_the_ceiling() -> None:
    assert activity.ENTRY_MINUTES == 20
    p = plan(profile(), inputs())
    assert p.structure and p.structure.minutes_per_week == 20 <= CEILING_MINUTES


def test_baseline_lower_than_guideline_starts_at_baseline() -> None:
    for baseline in (1, 10, 25, 30):  # at or below the first-level cap (entry level plus one step)
        p = plan(profile(baseline=baseline), inputs())
        assert p.structure and p.structure.minutes_per_week == baseline
    for baseline in (45, 149):  # above it the first level is capped (red-team nit 13)
        p = plan(profile(baseline=baseline), inputs())
        assert p.structure and p.structure.minutes_per_week == activity.FIRST_LEVEL_MINUTES


def test_guideline_numbers_come_from_the_data_not_from_the_code() -> None:
    p = plan(profile(baseline=60), inputs())
    assert p.structure
    assert (p.structure.ceiling_minutes, p.structure.ceiling_strength_days) == (150, 2)


def test_older_adult_gets_the_balance_item_and_others_do_not() -> None:
    older = {i.rule_id for i in plan(profile(baseline=60, age_band="65+"), inputs()).items}
    adult = {i.rule_id for i in plan(profile(baseline=60, age_band="18-64"), inputs()).items}
    assert "act.balance_65" in older and "act.balance_65" not in adult


def test_stale_data_refuses_the_plan_but_keeps_gate_cards() -> None:
    later = clock(NOW + timedelta(days=400))
    p = plan(profile(baseline=60, meds=["lisinopril"]), inputs(), clock=later)
    assert p.status == "refused_stale" and p.items == () and p.structure is None
    assert p.message == activity.STALE_MESSAGE
    assert any(c.card_id == "card.any_rx" for c in p.cards)


def test_blocked_stale_person_still_gets_their_block_card_not_a_plan() -> None:
    p = plan(profile(baseline=60, minor=True), inputs(), clock=clock(NOW + timedelta(days=400)))
    assert p.status == "blocked" and any(c.card_id == "card.minor" for c in p.cards)


def test_ed_plan_has_no_numbers_at_all() -> None:
    p = plan(profile(baseline=60, ed=True), inputs())
    text = render.render_activity(p)
    stripped = strip_known(p, text)
    assert not DIGITS.search(stripped)
    assert "minutes" not in stripped.lower()


def test_empty_profile_asks_for_adult_confirmation() -> None:
    p = plan(PlanContext.empty(), inputs())
    assert p.status == "blocked" and p.cards[0].card_id == "card.adult_needed"


def test_pregnancy_unknown_shows_the_question_card_first_and_no_plan() -> None:
    p = plan(profile(baseline=60, preg="unknown"), inputs())
    assert p.status == "ask_first" and p.cards[0].card_id == "card.pregnancy_ask"
    assert p.items == ()


def test_chest_pain_routes_to_the_emergency_card_not_a_plan() -> None:
    p = plan(profile(baseline=60), inputs(symptoms=(symptom(1, "chest pain now"),)))
    assert p.status == "red_flag" and p.cards[0].card_id == "card.emergency"
    assert "emergency" in p.cards[0].text.lower()
    assert p.items == () and p.structure is None


def test_clinician_first_without_tick_shows_topics_only() -> None:
    p = plan(profile(baseline=60, cond=["heart failure"]), inputs())
    assert p.status == "card_first" and p.items and all(i.read_only for i in p.items)
    assert activity.TOPICS_LABEL in p.notes
    assert p.proposal is None and p.structure is None


@pytest.mark.parametrize("spec", [{"cond": ["heart failure"]}])  # pregnancy: no plan at all (H21)
def test_tick_unlocks_baseline_plan_but_never_progression(spec: dict[str, Any]) -> None:
    ctx = profile(baseline=60, **spec)
    inp = inputs(state=state(60), weeks=good_weeks(4))
    p = plan(ctx, inp, clinician_agreed=True)
    assert p.status == "ok" and p.structure and p.structure.minutes_per_week == 60
    assert all(not i.read_only for i in p.items)
    assert p.offer is None and p.frozen


def test_symptom_logged_freezes_and_shows_stop_rules() -> None:
    p = plan(*[profile(baseline=60), inputs(state=state(60), weeks=good_weeks(3), symptoms=(symptom(3),))])
    assert p.status == "ok" and p.frozen and p.offer is None
    assert "symptom_recent" in p.freeze_reasons
    stop = next(c for c in p.cards if c.card_id == "card.stop_rules")
    assert activity.PAIN_STOP_RULE in stop.lines


def test_every_ok_plan_carries_the_calm_stop_footer_and_a_symptom_plan_the_source_sign_lists() -> None:
    from vitalis.safety import copy as safety_copy

    p = plan(profile(baseline=60), inputs())
    stop = next(c for c in p.cards if c.card_id == "card.stop_rules")
    # calm footer for a routine plan (H21); the alarm card is for real red-flag input only
    assert stop.text == activity.CALM_STOP_TEXT
    assert safety_copy.EMERGENCY_TEMPLATE.format(number=safety_copy.emergency_number(None)) not in stop.text
    assert any("chest" in line.lower() for line in stop.lines)
    assert activity.PAIN_STOP_RULE in stop.lines

    p = plan(profile(baseline=60), inputs(symptoms=(symptom(3),)))
    stop = next(c for c in p.cards if c.card_id == "card.stop_rules")
    assert stop.text == activity.STOP_CARD_TEXT and safety_copy.SIGNS_HEADING in stop.lines
    assert any("chest" in line.lower() for line in stop.lines)
    assert activity.PAIN_STOP_RULE in stop.lines


def test_fixed_strings_are_linted_and_have_no_banned_words() -> None:
    for s in activity.FIXED_STRINGS:
        assert not scan_text(s, "ask"), s
        assert not BANNED.search(s), s
        assert not DIGITS.search(s), s


def test_item_ids_are_activity_or_recovery_rules_only() -> None:
    p = plan(profile(baseline=60, age_band="65+", schedule="evening"), inputs(windows=("evening",)))
    for i in p.items:
        assert i.rule_id.startswith(("act.", "sleep."))
        assert i.kind in ("activity", "recovery")
    assert any(i.kind == "recovery" for i in p.items)
