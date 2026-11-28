# ruff: noqa: E501
"""Daily actions (phase H15): exact fixtures. 36 cases over areas, gates, logging prompts and fixed cards."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest
from daily_helpers import ALL_ACCEPTED, NOW, TODAY, accepted, action_ids, build, clock, ctx, day, ev, low, shown_strings

from vitalis.plans import daily, loader


def kinds(v: daily.DailyView) -> list[str]:
    return [a.kind for a in v.actions]


def test_01_nothing_accepted_nothing_logged_gives_only_logging_prompts() -> None:
    v = build(rules=())
    assert v.status == "ok" and kinds(v) == ["logging_prompt", "logging_prompt"]
    assert {a.rule_id for a in v.actions} == {"prompt.log_sleep", "prompt.log_activity"}


def test_02_logged_today_removes_that_prompt() -> None:
    v = build(rules=(), logged_today=frozenset({"sleep"}))
    assert [a.rule_id for a in v.actions] == ["prompt.log_activity"]
    assert build(rules=(), logged_today=frozenset({"sleep", "activity"})).actions == ()


def test_03_one_accepted_item_plus_prompts_fill_the_cap() -> None:
    v = build(rules=["sleep.bedroom"])
    assert action_ids(v) == ["sleep.bedroom", "prompt.log_sleep", "prompt.log_activity"]


def test_04_many_accepted_items_never_exceed_three_and_cover_areas() -> None:
    v = build()
    assert len(v.actions) == 3 and {a.area for a in v.actions} == {"nutrition", "activity", "sleep"}


def test_05_rotation_changes_the_list_from_day_to_day() -> None:
    seen = {tuple(action_ids(build(on=day(i)))) for i in range(6)}
    assert len(seen) >= 3
    first_areas = {build(on=day(i)).actions[0].area for i in range(6)}
    assert len(first_areas) == 3


def test_06_same_day_same_inputs_same_list() -> None:
    assert build(on=day(2)) == build(on=day(2))


def test_07_every_action_has_a_source_id_and_plan_items_have_an_https_url() -> None:
    for a in build().actions + build(rules=()).actions:
        assert a.source_id
    for a in build().actions:
        assert a.source_url and a.source_url.startswith("https://")
    assert all(a.source_id == "app.logging_prompt" for a in build(rules=()).actions)


def test_08_actions_offer_done_tiny_done_or_skip_and_no_score() -> None:
    a = build().actions[0]
    assert a.events == ("done", "tiny_done", "skipped")
    assert not any(hasattr(a, f) for f in ("score", "streak", "points", "priority"))


def test_09_nutrition_items_say_often_or_less_often() -> None:
    v = build(rules=["nut.often.veg_fruit", "nut.less.sugary"], on=day(0))
    texts = {a.rule_id: a.text for a in v.actions if a.area == "nutrition"}
    assert texts["nut.often.veg_fruit"] == "Often: Vegetables or fruit at most meals"
    assert texts["nut.less.sugary"] == "Less often: Sugary drinks and sweets"


def test_10_ed_caution_hides_nutrition_and_activity_items_keeps_sleep() -> None:
    v = build(ctx(ed=True))
    assert {a.area for a in v.actions} <= {"sleep"} | {"logging"}
    assert not any(a.area in ("nutrition", "activity") for a in v.actions)
    assert any(a.rule_id.startswith("sleep.") for a in v.actions)


def test_11_ed_caution_shows_no_activity_prompt() -> None:
    v = build(ctx(ed=True), rules=())
    assert [a.rule_id for a in v.actions] == ["prompt.log_sleep"]


def test_12_minor_is_blocked_with_no_actions_and_the_minor_card() -> None:
    v = build(ctx(minor=True))
    assert v.status == "blocked" and v.actions == () and any(c.card_id == "card.minor" for c in v.cards)


def test_13_unconfirmed_adult_is_blocked() -> None:
    v = build(ctx(adult=None))
    assert v.status == "blocked" and v.actions == ()
    assert v.cards[0].text == daily.ADULT_CARD_TEXT


def test_14_pregnancy_hides_nutrition_and_activity_until_ticked() -> None:
    v = build(ctx(preg="pregnant"), rules=ALL_ACCEPTED)
    assert {a.area for a in v.actions if a.kind == "plan_item"} == {"sleep"}
    v2 = build(ctx(preg="pregnant"), agreed=frozenset({"activity"}), on=day(0))
    assert "activity" in {a.area for a in v2.actions}
    assert "nutrition" not in {a.area for a in v2.actions}


def test_15_clinician_first_condition_needs_the_tick_for_that_area_only() -> None:
    c = ctx(cond=["type 2 diabetes"])
    assert {a.area for a in build(c).actions if a.kind == "plan_item"} == {"sleep"}
    ticked = build(c, agreed=frozenset({"nutrition"}))
    assert "nutrition" in {a.area for a in ticked.actions} and "activity" not in {a.area for a in ticked.actions}


def test_16_kidney_gate_turns_nutrition_off_even_with_a_tick() -> None:
    v = build(ctx(cond=["chronic kidney disease"]), agreed=frozenset({"nutrition", "activity"}))
    assert not any(a.area == "nutrition" for a in v.actions)


def test_17_allergen_in_item_text_hides_it() -> None:
    from dataclasses import replace as rep

    from vitalis.plans.context import Known

    base = next(r for r in loader.load_ruleset(clock()).rules if r.id == "nut.often.veg_fruit")
    rs = rep(loader.load_ruleset(clock()), rules=(rep(base, text="Peanut butter on toast at most meals"),))
    c = rep(ctx(), allergies=Known.provided(("peanuts",)))
    v = build(c, rules=["nut.often.veg_fruit"], ruleset=rs)
    assert all(a.rule_id != "nut.often.veg_fruit" for a in v.actions)
    assert ("nut.often.veg_fruit", "allergen") in v.dropped


def test_18_unknown_rule_id_is_dropped_and_recorded() -> None:
    v = daily.build_daily_view(ctx(), clock(), daily.DailyInputs(accepted=(daily.AcceptedItem("nut.made.up", "nutrition"),)), local_date=TODAY)
    assert all(a.kind == "logging_prompt" for a in v.actions)
    assert ("nut.made.up", "unknown_rule") in v.dropped


def test_19_area_mismatch_is_dropped() -> None:
    v = daily.build_daily_view(ctx(), clock(), daily.DailyInputs(accepted=(daily.AcceptedItem("nut.often.veg_fruit", "sleep"),)), local_date=TODAY)
    assert ("nut.often.veg_fruit", "area_mismatch") in v.dropped and all(a.kind == "logging_prompt" for a in v.actions)


def test_20_information_and_signpost_rules_are_not_actions() -> None:
    v = build(rules=["sleep.duration_info", "sleep.talk_to_provider"])
    assert all(a.kind == "logging_prompt" for a in v.actions)
    assert {r for r, _ in v.dropped} == {"sleep.duration_info", "sleep.talk_to_provider"}


def test_21_stale_data_refuses_the_daily_list_with_a_visible_note() -> None:
    late = clock(NOW + timedelta(days=400))
    v = daily.build_daily_view(ctx(), late, daily.DailyInputs(accepted=accepted(*ALL_ACCEPTED)), local_date=day(400))
    # red-team finding 6: stale guidance now stops the daily list too, as for the other three areas
    assert v.status == "refused_stale" and v.actions == () and v.message == daily.STALE_MESSAGE


def test_22_fresh_data_has_no_stale_note() -> None:
    assert all(a.stale_note is None for a in build().actions)


def test_23_low_energy_today_leaves_one_item() -> None:
    v = build(energy=(low(0, 2),))
    assert len(v.actions) == 1 and v.cap == 1


def test_24_energy_three_is_not_low() -> None:
    assert len(build(energy=(low(0, 3),)).actions) == 3


def test_25_two_low_energy_days_this_week_cap_two() -> None:
    v = build(energy=(low(2), low(4)))
    assert v.cap == 2 and len(v.actions) == 2


def test_26_one_low_energy_day_earlier_changes_nothing() -> None:
    assert build(energy=(low(3),)).cap == 3


def test_27_two_skipped_actions_in_seven_days_cap_two() -> None:
    v = build(events=(ev(1, "skipped"), ev(2, "skipped"), ev(3), ev(4), ev(5), ev(6), ev(0, "done")))
    assert v.cap == 2


def test_28_quiet_days_after_first_activity_reduce_by_one() -> None:
    v = build(events=(ev(7), ev(0, "note")))  # days 1-6 empty after the first event: 6 quiet days
    assert v.cap == 2


def test_29_a_new_user_with_no_history_is_not_treated_as_quiet() -> None:
    assert build(events=()).cap == 3


def test_30_all_reducers_never_go_below_one() -> None:
    v = build(energy=(low(0), low(2), low(3)), events=(ev(7), ev(1, "skipped"), ev(2, "skipped")))
    assert v.cap == 1 and len(v.actions) == 1


def test_31_reasons_name_each_reducer_without_blame() -> None:
    v = build(energy=(low(0),), events=(ev(1, "skipped"), ev(2, "skipped"), ev(7)))
    assert set(v.reasons) == {"low_energy_today", "skipped_actions", "quiet_days"}


def test_32_progress_line_counts_days_with_a_done_or_tiny_done() -> None:
    v = build(events=(ev(0), ev(1, "tiny_done"), ev(2, "done", "sleep.bedroom"), ev(3), ev(3, "done", "sleep.bedroom"), ev(4, "skipped"), ev(9)))
    assert v.progress_line == "You logged on 4 days this week."


def test_33_no_progress_line_when_nothing_was_done() -> None:
    assert build(events=(ev(1, "skipped"),)).progress_line is None


def test_34_copy_has_no_streak_missed_or_score_wording() -> None:
    v = build(events=(ev(0), ev(1), ev(7)), energy=(low(0),))
    blob = " ".join(shown_strings(v)).lower()
    for word in ("streak", "missed", "score", "failed", "behind", "points", "should", "must", "try harder"):
        assert word not in blob


def test_35_a_medicine_adds_the_prescription_card_without_removing_items() -> None:
    v = build(ctx(meds=["levothyroxine"]))
    assert any(c.card_id == "card.any_rx" for c in v.cards) and len(v.actions) == 3


def test_36_duplicate_accepted_items_count_once() -> None:
    v = build(rules=["sleep.bedroom", "sleep.bedroom", "sleep.bedroom"])
    assert action_ids(v).count("sleep.bedroom") == 1


def test_38_view_cannot_hold_more_than_three_actions() -> None:
    v = build()
    with pytest.raises(ValueError):
        replace(v, actions=v.actions + v.actions)


def test_39_a_non_ok_view_cannot_hold_actions() -> None:
    v = build()
    with pytest.raises(ValueError):
        replace(v, status="blocked")
