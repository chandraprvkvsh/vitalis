"""Soft nudges: log today, weekly summary ready, daily actions. Opt-in, budgeted (3 a day), claim-then-send."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from dhelpers import (
    Crash,
    CrashAfterSend,
    FailingNotifier,
    add_capture,
    add_crisis_event,
    add_daily_plan,
    add_instance,
    add_reminder,
    make_env,
)

from vitalis.daemon import tick as tick_mod

EVENING = datetime(2027, 1, 12, 19, 5, tzinfo=UTC)  # after the default 19:00 log prompt, before quiet hours
MORNING = datetime(2027, 1, 12, 9, 5, tzinfo=UTC)


def texts(env) -> list[str]:  # type: ignore[no-untyped-def]
    return [x["body"] for x in env.lines()]


def test_nothing_is_sent_unless_the_person_opted_in(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    env.setting("weekly_summary_ready_week", "2027-01-11")
    add_daily_plan(env.db)
    assert env.tick().nudges_sent == 0 and env.lines() == []


def test_log_today_prompt_is_sent_once_in_the_evening(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    env.setting("nudge_log_today", True)
    assert env.tick().nudges_sent == 1
    env.advance(30)
    assert env.tick().nudges_sent == 0
    assert texts(env) == ["Want to log today? Only if it suits you."]
    note = env.notes()[0]
    assert note["soft"] == 1 and note["kind"] == "review_prompt" and note["delivered_ok"] == 1


def test_log_today_waits_for_its_time(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING - timedelta(hours=2))
    env.setting("nudge_log_today", True)
    assert env.tick().nudges_sent == 0


def test_log_today_skipped_when_something_was_already_logged_today(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    env.setting("nudge_log_today", True)
    add_capture(env.db, EVENING - timedelta(hours=3))
    assert env.tick().nudges_sent == 0


def test_log_today_not_skipped_by_yesterdays_capture(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    env.setting("nudge_log_today", True)
    add_capture(env.db, EVENING - timedelta(days=1))
    assert env.tick().nudges_sent == 1


def test_log_today_never_sent_in_quiet_hours(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=datetime(2027, 1, 12, 22, 0, tzinfo=UTC))
    env.setting("nudge_log_today", True)
    assert env.tick().nudges_sent == 0


def test_custom_log_prompt_time_is_respected(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=datetime(2027, 1, 12, 17, 0, tzinfo=UTC))
    env.setting("nudge_log_today", True)
    env.setting("log_prompt_time", "16:30")
    assert env.tick().nudges_sent == 1


def test_log_today_sent_again_the_next_day(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    env.setting("nudge_log_today", True)
    env.tick()
    env.at(EVENING + timedelta(days=1))
    assert env.tick().nudges_sent == 1


def test_weekly_summary_ready_is_sent_once_per_week_value(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=MORNING)
    env.setting("nudge_weekly_summary", True)
    assert env.tick().nudges_sent == 0  # nothing ready yet
    env.setting("weekly_summary_ready_week", "2027-01-11")
    assert env.tick().nudges_sent == 1
    env.advance(30)
    assert env.tick().nudges_sent == 0
    env.at(MORNING + timedelta(days=1))
    assert env.tick().nudges_sent == 0  # same week value: still only once
    env.setting("weekly_summary_ready_week", "2027-01-18")
    env.at(MORNING + timedelta(days=7))
    assert env.tick().nudges_sent == 1
    assert texts(env) == ["Your weekly summary is ready."] * 2


def test_daily_actions_nudge_needs_an_active_daily_plan(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=MORNING)
    env.setting("nudge_daily_actions", True)
    assert env.tick().nudges_sent == 0
    add_daily_plan(env.db)
    assert env.tick().nudges_sent == 1
    assert texts(env) == ["Today's actions are ready to look at."]


def test_daily_actions_waits_for_its_time_and_is_once_a_day(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=datetime(2027, 1, 12, 8, 30, tzinfo=UTC))
    env.setting("nudge_daily_actions", True)
    add_daily_plan(env.db)
    assert env.tick().nudges_sent == 0
    env.at(MORNING)
    assert env.tick().nudges_sent == 1
    env.advance(3600)
    assert env.tick().nudges_sent == 0


def test_fourth_soft_item_in_a_day_is_blocked(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    env.setting("nudge_log_today", True)
    env.setting("nudge_daily_actions", True)
    env.setting("nudge_weekly_summary", True)
    env.setting("weekly_summary_ready_week", "2027-01-11")
    add_daily_plan(env.db)
    rid = add_reminder(env.db, "Stretch", "soft", target="habits")
    iid = add_instance(env.db, rid, EVENING - timedelta(minutes=1))
    result = env.tick()
    # the person's own soft reminder goes first, then two of the three nudges; the third nudge is the fourth item
    assert env.instance(iid)["status"] == "delivered"
    assert result.nudges_sent == 2 and result.nudges_blocked == 1
    assert len(env.notes("soft=1 AND delivered_ok=1")) == 3
    assert len(env.lines()) == 3
    env.advance(30)
    assert env.tick().nudges_sent == 0 and len(env.lines()) == 3  # still blocked later the same day
    env.at(EVENING + timedelta(days=1) - timedelta(hours=10))  # next local day, 09:05
    assert env.tick().nudges_sent >= 1  # the blocked prompt may come tomorrow


def test_budget_counts_soft_reminders_and_nudges_together(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    env.setting("nudge_log_today", True)
    for i in range(3):
        rid = add_reminder(env.db, f"S{i}", "soft", target="habits")
        add_instance(env.db, rid, EVENING - timedelta(minutes=i + 1))
    env.tick()
    # the three soft reminders arrive as one digest (one notification), leaving two for the log prompt
    assert len(env.notes("soft=1 AND delivered_ok=1")) == 2


def test_lowered_budget_of_one_is_respected(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    env.setting("nudge_budget", 1)
    env.setting("nudge_log_today", True)
    env.setting("nudge_weekly_summary", True)
    env.setting("weekly_summary_ready_week", "2027-01-11")
    assert env.tick().nudges_sent == 1


def test_crisis_hold_silences_nudges_and_soft_reminders_but_not_explicit(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    env.setting("nudge_log_today", True)
    add_crisis_event(env.db, EVENING - timedelta(hours=2))
    soft = add_reminder(env.db, "Stretch", "soft", target="habits")
    soft_i = add_instance(env.db, soft, EVENING - timedelta(minutes=1))
    med = add_reminder(env.db, "Tablet", "explicit")
    add_instance(env.db, med, EVENING - timedelta(minutes=1))
    result = env.tick()
    assert result.nudges_sent == 0 and result.silenced is True
    assert env.instance(soft_i)["status"] == "cancelled"  # dropped quietly, no card, no 'missed'
    assert [x["soft"] for x in env.lines()] == [False]  # only the explicit medication reminder


def test_nudges_resume_after_the_72_hour_silence(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    env.setting("nudge_log_today", True)
    add_crisis_event(env.db, EVENING - timedelta(hours=60))
    assert env.tick().nudges_sent == 0
    env.at(datetime(2027, 1, 15, 19, 5, tzinfo=UTC))
    assert env.tick().nudges_sent == 1


def test_dnd_defers_a_nudge_without_using_it_up(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    env.setting("nudge_log_today", True)
    env.dnd = True
    assert env.tick().nudges_sent == 0
    env.dnd = False
    env.advance(30)
    assert env.tick().nudges_sent == 1


def test_crash_after_send_of_a_nudge_retries_after_five_minutes(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    env.setting("nudge_log_today", True)
    with pytest.raises(Crash):
        tick_mod.tick(
            env.db,
            env.clock,
            [CrashAfterSend(env.notifier)],
            env.settings,
            system_zone=lambda: "UTC",
            dnd_probe=lambda: False,
        )
    assert len(env.lines()) == 1
    env.advance(60)
    assert env.tick().nudges_sent == 0 and len(env.lines()) == 1  # claim still fresh: no duplicate
    env.advance(300)
    env.tick()
    assert len(env.lines()) == 2 and env.notes("soft=1 AND delivered_ok=1")


def test_failed_nudge_sends_give_up_quietly_after_three_tries(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    env.setting("nudge_log_today", True)
    failing = FailingNotifier()
    for _ in range(5):
        tick_mod.tick(env.db, env.clock, [failing], env.settings, system_zone=lambda: "UTC", dnd_probe=lambda: False)
        env.advance(301)
    assert failing.calls == 3
    assert not env.notes("soft=1 AND delivered_ok=1")


def test_nudge_copy_never_contains_health_details_or_pressure(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=EVENING)
    for key in ("nudge_log_today", "nudge_weekly_summary", "nudge_daily_actions"):
        env.setting(key, True)
    env.setting("weekly_summary_ready_week", "2027-01-11")
    add_daily_plan(env.db)
    env.tick()
    blob = " ".join(texts(env)).lower()
    for word in ("streak", "score", "missed", "overdue", "behind", "take", "dose", "symptom", "blood"):
        assert word not in blob
