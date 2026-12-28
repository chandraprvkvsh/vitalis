"""The neutral log prompts, habit check-in and weekly review, and the settings that govern every soft nudge:
master switch, snooze, minimum gap, quiet hours and the budget. Safety holds keep food, movement and habit prompts
quiet while a safety rule is holding that area."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from dhelpers import Env, add_capture, epoch, make_env

from vitalis.daemon import budget, copy, nudges
from vitalis.db import repo, sticky

TUESDAY_EVENING = datetime(2027, 1, 12, 19, 5, tzinfo=UTC)
SUNDAY_EVENING = datetime(2027, 1, 17, 17, 5, tzinfo=UTC)
NEW_DAILY = ("log_sleep", "log_activity", "log_meals", "habit_checkin")


def on(env: Env, *kinds: str) -> None:
    for kind in kinds:
        env.setting(f"nudge_{kind}", True)


def profile(env: Env, **fields: Any) -> None:
    repo.upsert_profile(
        env.db, epoch(env.clock.now_utc()), adult_confirmed=1, age_band="18-64", region="UK", **fields
    )


def add_habit(env: Env) -> None:
    now = epoch(env.clock.now_utc())
    env.db.execute(
        "INSERT INTO habits(action, original_text, tz, created_utc, updated_utc)"
        " VALUES ('stretch','stretch','UTC',?,?)",
        (now, now),
    )


def bodies(env: Env) -> list[str]:
    return [x["body"] for x in env.lines()]


def test_every_new_kind_is_off_until_switched_on(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=SUNDAY_EVENING + timedelta(hours=3))
    add_habit(env)
    assert env.tick().nudges_sent == 0 and env.lines() == []


@pytest.mark.parametrize("kind", ["log_sleep", "log_activity", "log_meals", "habit_checkin"])
def test_a_daily_prompt_is_sent_once_with_its_own_wording(tmp_path: Path, kind: str) -> None:
    env = make_env(tmp_path, start=TUESDAY_EVENING, **{"quiet_start": "23:00", "quiet_end": "07:00"})
    add_habit(env)
    on(env, kind)
    env.setting("habit_checkin_time", "19:00")
    assert env.tick().nudges_sent == 1
    env.advance(30)
    assert env.tick().nudges_sent == 0
    assert bodies(env) == [copy.nudge(kind)[1]]


def test_prompts_wait_for_their_time_and_stop_once_logged(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=datetime(2027, 1, 12, 9, 0, tzinfo=UTC))
    on(env, "log_sleep")
    assert env.tick().nudges_sent == 0  # 09:30 default not reached
    env.at(datetime(2027, 1, 12, 9, 40, tzinfo=UTC))
    now = epoch(env.clock.now_utc())
    env.db.execute(
        "INSERT INTO sleep_log(night_of, original_text, tz, created_utc, updated_utc)"
        " VALUES ('2027-01-11','slept','UTC',?,?)",
        (now - 60, now - 60),
    )
    assert env.tick().nudges_sent == 0  # already logged today


def test_habit_checkin_needs_an_active_habit_without_a_checkin_today(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=TUESDAY_EVENING + timedelta(hours=1))
    on(env, "habit_checkin")
    assert env.tick().nudges_sent == 0  # no habit
    add_habit(env)
    hid = env.db.execute("SELECT id FROM habits").fetchone()["id"]
    env.db.execute(
        "INSERT INTO habit_events(habit_id, local_date, event, created_utc) VALUES (?, '2027-01-12', 'done', ?)",
        (hid, epoch(env.clock.now_utc())),
    )
    assert env.tick().nudges_sent == 0  # already checked in


def test_weekly_review_only_on_sunday_once_per_week(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=TUESDAY_EVENING)
    on(env, "weekly_review")
    assert env.tick().nudges_sent == 0
    env.at(SUNDAY_EVENING)
    assert env.tick().nudges_sent == 1
    env.advance(3600)
    assert env.tick().nudges_sent == 0


def test_a_time_set_in_settings_is_used(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=datetime(2027, 1, 12, 10, 0, tzinfo=UTC))
    on(env, "log_meals")
    env.setting("log_meals_time", "10:30")
    assert env.tick().nudges_sent == 0
    env.at(datetime(2027, 1, 12, 10, 31, tzinfo=UTC))
    assert env.tick().nudges_sent == 1


# ------------------------------------------------------------------ safety holds


@pytest.mark.parametrize("kind", ["log_activity", "log_meals", "habit_checkin"])
def test_eating_disorder_caution_keeps_food_movement_and_habit_prompts_quiet(tmp_path: Path, kind: str) -> None:
    env = make_env(tmp_path, start=TUESDAY_EVENING, quiet_start="23:00", quiet_end="07:00")
    add_habit(env)
    on(env, kind, "log_sleep")
    sticky.mark_ed(env.db, epoch(env.clock.now_utc()) - 3600)
    env.tick()
    assert bodies(env) == [copy.nudge("log_sleep")[1]]  # only the sleep prompt may arrive


@pytest.mark.parametrize("status", ["pregnant", "trying", "planning", "postpartum", "breastfeeding"])
def test_pregnancy_related_status_keeps_food_and_movement_prompts_quiet(tmp_path: Path, status: str) -> None:
    env = make_env(tmp_path, start=TUESDAY_EVENING, quiet_start="23:00", quiet_end="07:00")
    profile(env, pregnancy_status=status)
    on(env, "log_activity", "log_meals")
    assert env.tick().nudges_sent == 0


def test_a_symptom_entry_today_pauses_food_and_movement_prompts(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=TUESDAY_EVENING, quiet_start="23:00", quiet_end="07:00")
    now = epoch(env.clock.now_utc())
    env.db.execute(
        "INSERT INTO symptom_log(symptom_as_stated, original_text, tz, created_utc, updated_utc)"
        " VALUES ('tired','tired','UTC',?,?)",
        (now - 600, now - 600),
    )
    on(env, "log_activity", "log_meals")
    assert env.tick().nudges_sent == 0


def test_a_possible_minor_signal_silences_every_new_prompt(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=SUNDAY_EVENING, quiet_start="23:00", quiet_end="07:00")
    profile(env, llm_paused_reason="possible_minor")
    add_habit(env)
    on(env, *NEW_DAILY, "weekly_review")
    assert env.tick().nudges_sent == 0


def test_safety_hold_is_limited_to_the_new_kinds() -> None:
    assert {"log_sleep", "log_activity", "log_meals", "habit_checkin", "weekly_review"} == nudges.NEW_KINDS
    assert {"log_today", "daily_actions", "weekly_summary"}.isdisjoint(nudges.NEW_KINDS)


# ------------------------------------------------------------------ shared controls


def test_master_switch_off_stops_every_nudge_but_not_the_kind_settings(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=TUESDAY_EVENING, quiet_start="23:00", quiet_end="07:00")
    on(env, "log_today", "log_meals")
    env.setting("notify_master", False)
    assert env.tick().nudges_sent == 0 and not budget.master_on(env.db)
    env.setting("notify_master", True)
    assert env.tick().nudges_sent >= 1


def test_snooze_pauses_nudges_until_it_ends(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=TUESDAY_EVENING, quiet_start="23:00", quiet_end="07:00")
    on(env, "log_today")
    env.setting("notify_snooze_until_utc", epoch(TUESDAY_EVENING) + 3600)
    assert env.tick().nudges_sent == 0
    env.advance(3601)
    assert env.tick().nudges_sent == 1


def test_minimum_gap_spaces_two_nudges_apart(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=TUESDAY_EVENING, quiet_start="23:00", quiet_end="07:00")
    on(env, "log_today", "log_meals")
    env.setting("notify_min_gap_min", 60)
    assert env.tick().nudges_sent == 1  # the second one has to wait
    env.advance(30 * 60)
    assert env.tick().nudges_sent == 0
    env.advance(31 * 60)
    assert env.tick().nudges_sent == 1


def test_quiet_hours_default_blocks_a_late_nudge(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=datetime(2027, 1, 12, 22, 0, tzinfo=UTC))
    on(env, "log_today", "log_activity")
    assert env.tick().nudges_sent == 0  # 21:30 to 08:00 by default


def test_budget_caps_the_new_kinds_too(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=TUESDAY_EVENING, quiet_start="23:00", quiet_end="07:00")
    add_habit(env)
    on(env, "log_today", *NEW_DAILY)
    env.setting("nudge_budget", 2)
    env.setting("notify_min_gap_min", 0)
    env.tick()
    assert len(env.lines()) == 2


def test_bad_stored_values_fall_back_safely(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.setting("notify_min_gap_min", "soon")
    env.setting("notify_snooze_until_utc", "later")
    env.setting("log_meals_time", "25:99")
    assert budget.min_gap_minutes(env.db) == budget.DEFAULT_MIN_GAP_MIN
    assert budget.snooze_until(env.db) == 0
    assert nudges.time_text(env.db, "log_meals") == nudges.DEFAULT_TIMES["log_meals"]


def test_existing_prompt_still_skipped_when_something_was_logged(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=TUESDAY_EVENING)
    on(env, "log_today")
    add_capture(env.db, TUESDAY_EVENING - timedelta(hours=1))
    assert env.tick().nudges_sent == 0
