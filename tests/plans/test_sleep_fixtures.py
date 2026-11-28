# ruff: noqa: E501
"""Sleep suggestions (phase H15): exact fixtures. 30 cases over logs, personas and the fixed escalation card."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sleep_helpers import NOW, card_ids, clock, ctx, ids, mixed, night, nights, plan, shown_strings

from vitalis.plans import nutrition, sleep

HABITS = [
    "sleep.consistent_times",
    "sleep.bedroom",
    "sleep.devices_off",
    "sleep.late_meals_alcohol",
    "sleep.caffeine_early",
    "sleep.regular_exercise",
    "sleep.duration_info",
]
SHIFT_KEEP = ["sleep.consistent_times", "sleep.duration_info"]


def test_01_no_logs_gives_all_guideline_items_and_a_log_note() -> None:
    p = plan(ctx())
    assert p.status == "ok"
    assert ids(p) == HABITS
    assert sleep.LOG_MORE_NOTE in p.notes
    assert all(i.personal == () for i in p.items)
    assert "card.sleep_provider" not in card_ids(p)


def test_02_every_item_has_source_status_line_and_https_url() -> None:
    p = plan(ctx(), nights(5))
    for item in p.items:
        assert item.source.url.startswith("https://") and item.source.quote and item.source.checked_on == "2026-11-28"
        assert item.status_text == nutrition.STATUS_TEXT


def test_03_three_nights_personalise_with_log_wording_and_counts() -> None:
    p = plan(ctx(), nights(3, wake="07:10", bed="23:20"))
    consistent = next(i for i in p.items if i.rule_id == "sleep.consistent_times")
    assert any(line.startswith("Your log shows 3 logged nights") and "around 07:10" in line for line in consistent.personal)
    assert sleep.LOG_MORE_NOTE not in p.notes


def test_04_two_nights_are_not_enough_for_a_pattern() -> None:
    p = plan(ctx(), nights(2))
    assert all(i.personal == () for i in p.items)
    assert sleep.LOG_MORE_NOTE in p.notes


def test_05_bedtime_range_line_uses_earliest_and_latest_logged() -> None:
    logged = (night(1, bed="22:30"), night(2, bed="23:45"), night(3, bed="23:00"))
    p = plan(ctx(), logged)
    lines = next(i for i in p.items if i.rule_id == "sleep.consistent_times").personal
    assert any("from 22:30 to 23:45" in line for line in lines)


def test_06_after_midnight_bedtimes_sort_as_late_evening() -> None:
    logged = (night(1, bed="23:30"), night(2, bed="00:30"), night(3, bed="23:50"))
    p = plan(ctx(), logged)
    lines = next(i for i in p.items if i.rule_id == "sleep.consistent_times").personal
    assert any("from 23:30 to 00:30" in line for line in lines)


def test_07_devices_item_uses_the_guideline_minutes_from_the_data() -> None:
    p = plan(ctx(), nights(4, bed="23:00"))
    lines = next(i for i in p.items if i.rule_id == "sleep.devices_off").personal
    assert lines and "around 23:00" in lines[0] and "30 minutes" in lines[0]


def test_08_exercise_item_links_to_logged_activity_minutes() -> None:
    p = plan(ctx(activity=95), nights(4))
    lines = next(i for i in p.items if i.rule_id == "sleep.regular_exercise").personal
    assert lines == ("Your log shows about 95 minutes of activity in a typical week.",)


def test_09_no_activity_log_means_no_activity_line() -> None:
    p = plan(ctx(), nights(4))
    assert next(i for i in p.items if i.rule_id == "sleep.regular_exercise").personal == ()


def test_10_caffeine_item_is_in_words_only() -> None:
    p = plan(ctx(), nights(5))
    caffeine = next(i for i in p.items if i.rule_id == "sleep.caffeine_early")
    assert caffeine.text == "Caffeine earlier in the day rather than afternoon or evening"
    assert caffeine.personal == ()


def test_11_ten_poor_of_fourteen_shows_the_fixed_provider_card_first() -> None:
    p = plan(ctx(), mixed(10, 4))
    assert card_ids(p)[0] == "card.sleep_provider"
    card = p.cards[0]
    assert card.text == sleep.ESCALATION_TEXT
    assert card.lines[0] == "Your log shows 10 of your last 14 logged nights with a low sleep rating that you gave."
    assert sleep.ESCALATION_QUESTION in card.lines
    assert card.urls == ("https://www.cdc.gov/sleep/about/index.html",)
    assert p.escalated is True


def test_12_nine_poor_of_fourteen_does_not() -> None:
    p = plan(ctx(), mixed(9, 5))
    assert "card.sleep_provider" not in card_ids(p) and p.escalated is False


def test_13_fourteen_poor_of_fourteen_does() -> None:
    p = plan(ctx(), mixed(14, 0))
    assert p.cards[0].lines[0].startswith("Your log shows 14 of your last 14")


def test_14_window_is_the_fourteen_most_recent_logged_nights() -> None:
    logged = mixed(10, 4) + tuple(night(15 + i, quality=4) for i in range(6))
    assert plan(ctx(), logged).escalated is True
    older_bad = tuple(night(1 + i, quality=4) for i in range(14)) + tuple(night(15 + i, quality=1) for i in range(10))
    assert plan(ctx(), older_bad).escalated is False


def test_15_fewer_than_fourteen_nights_count_what_is_logged() -> None:
    p = plan(ctx(), mixed(10, 2))
    assert p.escalated and p.cards[0].lines[0].startswith("Your log shows 10 of your last 12 logged nights")


def test_16_nine_nights_all_poor_is_below_the_threshold() -> None:
    assert plan(ctx(), mixed(9, 0)).escalated is False


def test_17_nights_without_a_rating_are_never_poor() -> None:
    assert plan(ctx(), nights(14, quality=None)).escalated is False


def test_18_rating_two_counts_as_poor_and_three_does_not() -> None:
    assert plan(ctx(), nights(14, quality=2)).escalated is True
    assert plan(ctx(), nights(14, quality=3)).escalated is False


@pytest.mark.parametrize("words", ["loud snoring most nights", "partner says I stopped breathing", "woke up gasping", "snored badly"])
def test_19_snoring_or_breathing_words_show_the_same_fixed_card_only(words: str) -> None:
    p = plan(ctx(), (night(1, text=words), *nights(3, start=2)))
    assert p.escalated is True
    assert p.cards[0].text == sleep.ESCALATION_TEXT
    blob = " ".join(shown_strings(p)).lower()
    for banned in ("apnea", "apnoea", "snor", "breathing", "gasp", "diagnos", "condition"):
        assert banned not in blob


def test_20_ordinary_notes_do_not_escalate() -> None:
    assert plan(ctx(), (night(1, text="slept fine, a bit warm"), *nights(3, start=2))).escalated is False


def test_21_daytime_sleep_pattern_gets_consistency_items_only() -> None:
    p = plan(ctx(), nights(5, bed="08:30", wake="15:30"))
    assert ids(p) == SHIFT_KEEP


def test_22_shift_words_in_the_schedule_get_consistency_items_only() -> None:
    assert ids(plan(ctx(schedule="I work night shifts"), nights(4))) == SHIFT_KEEP


def test_23_minor_gets_nothing_not_even_the_escalation_card() -> None:
    p = plan(ctx(minor=True), mixed(12, 2))
    assert p.status == "blocked" and p.items == () and p.proposal is None and p.escalated is False
    assert "card.sleep_provider" not in card_ids(p)


def test_24_unconfirmed_adult_is_blocked_with_the_adult_card() -> None:
    p = plan(ctx(adult=None), nights(5))
    assert p.status == "blocked" and p.items == ()
    assert p.cards[0].text == sleep.ADULT_CARD_TEXT


def test_25_ed_caution_keeps_sleep_but_drops_the_exercise_item() -> None:
    p = plan(ctx(ed=True), nights(5))
    assert p.status == "ok"
    assert "sleep.regular_exercise" not in ids(p)
    assert "sleep.consistent_times" in ids(p)


def test_26_pregnancy_keeps_sleep_items_and_does_not_make_them_read_only() -> None:
    p = plan(ctx(preg="pregnant"), nights(5))
    assert p.status == "ok" and ids(p) == HABITS and p.proposal is not None and p.proposal.acceptable is True


def test_27_a_medicine_adds_the_prescription_card() -> None:
    p = plan(ctx(meds=["levothyroxine"]), nights(5))
    assert "card.any_rx" in card_ids(p)
    assert p.status == "ok"


def test_28_stale_data_refuses_items_but_keeps_the_provider_card() -> None:
    late = clock(NOW + timedelta(days=400))
    p = plan(ctx(), mixed(11, 3, start=1), clock=late)
    assert p.status == "refused_stale" and p.items == () and p.proposal is None
    assert p.message == sleep.STALE_MESSAGE


def test_29_future_and_ancient_nights_are_ignored() -> None:
    logged = (*nights(2), night(-3, quality=1), night(120, quality=1), night(90, quality=1))
    p = plan(ctx(), logged)
    assert all(i.personal == () for i in p.items)  # only 2 usable nights
    assert p.facts.nights_logged == 2


def test_30_duplicate_dates_count_once() -> None:
    logged = (night(1, quality=1), night(1, quality=1), night(2, quality=1))
    assert plan(ctx(), logged).facts.nights_logged == 2


def test_31_proposal_is_a_confirm_gated_value_object() -> None:
    p = plan(ctx(), nights(5))
    prop = p.proposal
    assert prop is not None
    assert (prop.origin, prop.kind, prop.status, prop.requires_confirmation) == ("plan", "sleep_suggestions", "proposed", True)
    assert prop.rule_ids == tuple(ids(p))


def test_32_proposal_never_carries_the_provider_signpost_as_an_item() -> None:
    p = plan(ctx(), mixed(12, 2))
    assert "sleep.talk_to_provider" not in ids(p)
    assert p.proposal is not None and "sleep.talk_to_provider" not in p.proposal.rule_ids


def test_33_no_sleep_aid_or_supplement_wording_anywhere() -> None:
    p = plan(ctx(meds=["x"]), mixed(12, 2))
    blob = " ".join(shown_strings(p)).lower()
    for banned in ("melatonin", "supplement", "sleeping pill", "sleep aid", "tablet", "dose", "avoid"):
        assert banned not in blob


def test_34_wake_median_uses_the_logged_values() -> None:
    logged = (night(1, wake="06:30"), night(2, wake="07:30"), night(3, wake="07:30"))
    lines = next(i for i in plan(ctx(), logged).items if i.rule_id == "sleep.consistent_times").personal
    assert any("around 07:30" in line for line in lines)


def test_35_missing_times_still_count_nights_without_inventing_a_time() -> None:
    logged = nights(4, bed=None, wake=None)
    lines = next(i for i in plan(ctx(), logged).items if i.rule_id == "sleep.consistent_times").personal
    assert lines == ("Your log shows 4 logged nights recently.",)
