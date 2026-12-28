"""One tick: heartbeat, materialise, policy, claim-then-send, crash safety, DST, lock-screen privacy."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from dhelpers import (
    NO_QUIET,
    T0,
    Crash,
    CrashAfterSend,
    FailingNotifier,
    add_instance,
    add_recurring_reminder,
    add_reminder,
    epoch,
    instances_of,
    make_env,
    one_off,
)

from vitalis.daemon import tick as tick_mod
from vitalis.daemon.notifiers import CaptureNotifier
from vitalis.db import connection as dbc
from vitalis.db import repo


def test_due_explicit_reminder_is_delivered_once_with_generic_body(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    iid = one_off(env, T0 - timedelta(seconds=10), "Metformin 500 mg with lunch")
    result = env.tick()
    assert result.individual == 1
    assert env.lines()[0]["title"] == "Vitalis"
    assert env.lines()[0]["body"] == "You have a reminder"
    assert env.lines()[0]["soft"] is False
    assert env.instance(iid)["status"] == "delivered"
    assert [n["delivered_ok"] for n in env.notes()] == [1]


def test_label_shown_only_when_the_user_opts_in(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.setting("reminder_show_label", True)
    one_off(env, T0 - timedelta(seconds=10), "Vitamin D with breakfast")
    env.tick()
    assert env.lines()[0]["body"] == "Reminder: Vitamin D with breakfast"


def test_no_notification_text_or_row_leaks_health_details_by_default(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    rid = add_reminder(
        env.db,
        "Insulin glargine 12 units",
        "explicit",
        target="medications",
        body_as_entered="Insulin glargine 12 units at 8",
    )
    add_instance(env.db, rid, T0 - timedelta(seconds=10))
    aid = add_reminder(env.db, "Cardiology with Dr Rao", "explicit", target="appointments")
    add_instance(env.db, aid, T0 - timedelta(seconds=5))
    env.tick()
    blob = repr(env.lines()) + repr([dict(n) for n in env.notes()])
    for secret in ("Insulin", "glargine", "units", "Cardiology", "Rao"):
        assert secret not in blob


def test_appointment_reminder_uses_the_same_generic_or_label_rule(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.setting("reminder_show_label", True)
    aid = add_reminder(env.db, "Dentist 14:30", "explicit", target="appointments")
    add_instance(env.db, aid, T0 - timedelta(seconds=5))
    env.tick()
    assert env.lines()[0]["body"] == "Reminder: Dentist 14:30"


def test_markup_in_a_label_is_not_trusted_text_cleaned(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.setting("reminder_show_label", True)
    one_off(env, T0 - timedelta(seconds=10), "A\nB\x00C")
    env.tick()
    assert env.lines()[0]["body"] == "Reminder: A BC"


def test_not_yet_due_is_left_alone(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    iid = one_off(env, T0 + timedelta(minutes=5))
    assert env.tick().individual == 0
    assert env.instance(iid)["status"] == "pending" and env.lines() == []


def test_second_tick_does_not_resend(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    one_off(env, T0 - timedelta(seconds=10))
    env.tick()
    env.advance(30)
    env.tick()
    assert len(env.lines()) == 1


def test_two_daemons_on_one_database_send_once(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    one_off(env, T0 - timedelta(seconds=10))
    second = dbc.connect(tmp_path / "app.db")  # a second process ticking at the same instant
    note2 = CaptureNotifier(tmp_path / "capture2.jsonl")
    env.tick()
    tick_mod.tick(second, env.clock, [note2], env.settings, system_zone=lambda: "UTC", dnd_probe=lambda: False)
    assert len(env.lines()) + len(note2.read()) == 1


def test_crash_between_send_and_mark_leaves_claimed_and_retries_after_five_minutes(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    iid = one_off(env, T0 - timedelta(seconds=10))
    env.extra_notifiers = []
    crashing = CrashAfterSend(env.notifier)
    with pytest.raises(Crash):
        tick_mod.tick(env.db, env.clock, [crashing], env.settings, system_zone=lambda: "UTC", dnd_probe=lambda: False)
    assert env.instance(iid)["status"] == "claimed"
    assert len(env.lines()) == 1
    env.advance(60)
    env.tick()
    assert env.instance(iid)["status"] == "claimed" and len(env.lines()) == 1  # not yet stale
    env.advance(300)
    result = env.tick()
    assert result.released_stale == 1
    assert env.instance(iid)["status"] == "delivered"
    assert len(env.lines()) == 2  # at-least-once: the reminder is never lost


def test_failed_send_retries_and_gives_up_to_the_inbox_after_three(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    failing = FailingNotifier()
    iid = one_off(env, T0 - timedelta(seconds=10))
    for _ in range(3):
        tick_mod.tick(env.db, env.clock, [failing], env.settings, system_zone=lambda: "UTC", dnd_probe=lambda: False)
        env.advance(301)
    assert failing.calls == 3
    assert env.instance(iid)["status"] == "delivered"
    assert env.notes("channel='inbox_only'")
    assert [n["delivered_ok"] for n in env.notes()] == [0, 0, 0]


def test_falls_back_to_the_second_notifier(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    failing = FailingNotifier()
    one_off(env, T0 - timedelta(seconds=10))
    tick_mod.tick(
        env.db, env.clock, [failing, env.notifier], env.settings, system_zone=lambda: "UTC", dnd_probe=lambda: False
    )
    assert len(env.lines()) == 1 and env.notes()[0]["channel"] == "capture"


def test_medication_reminder_marked_soft_is_still_treated_as_explicit(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=datetime(2027, 1, 12, 23, 0, tzinfo=UTC))
    env.setting("nudge_budget", 0)
    iid = one_off(env, env.clock.now_utc() - timedelta(seconds=10), "Evening tablet", cls="soft")
    env.tick()
    assert env.instance(iid)["status"] == "delivered"
    assert env.lines()[0]["soft"] is False


def test_explicit_reminder_overrides_quiet_hours_and_is_marked(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=datetime(2027, 1, 12, 23, 0, tzinfo=UTC))
    one_off(env, env.clock.now_utc() - timedelta(seconds=10))
    env.tick()
    body = env.lines()[0]["body"]
    assert body.splitlines()[0] == "You have a reminder" and "quiet hours" in body.splitlines()[1]


def test_outside_quiet_hours_there_is_no_marker(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    one_off(env, T0 - timedelta(seconds=10))
    env.tick()
    assert "quiet" not in env.lines()[0]["body"]


def test_soft_reminder_waits_through_quiet_hours_then_arrives(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=datetime(2027, 1, 12, 22, 0, tzinfo=UTC))
    iid = one_off(env, env.clock.now_utc() - timedelta(minutes=1), "Stretch", cls="soft", target="habits")
    result = env.tick()
    assert result.deferred_soft == 1 and env.lines() == []
    assert env.instance(iid)["status"] == "pending"
    env.at(datetime(2027, 1, 13, 8, 1, tzinfo=UTC))
    env.tick()
    assert env.instance(iid)["status"] == "delivered" and env.lines()[0]["soft"] is True


def test_soft_reminder_deferred_while_dnd_is_on_but_explicit_is_not(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.dnd = True
    soft = one_off(env, T0 - timedelta(seconds=10), "Stretch", cls="soft", target="habits")
    hard = one_off(env, T0 - timedelta(seconds=10), "Tablet")
    env.tick()
    assert env.instance(soft)["status"] == "pending"
    assert env.instance(hard)["status"] == "delivered"
    assert env.notes("soft=0")[0]["dnd_active"] == 1


def test_dnd_state_is_recorded_on_the_notification_row(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    one_off(env, T0 - timedelta(seconds=10))
    env.dnd = None
    env.tick()
    assert env.notes()[0]["dnd_active"] is None


def test_stale_soft_reminder_is_cancelled_quietly_with_no_missed_card(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    iid = one_off(env, T0 - timedelta(hours=25), "Stretch", cls="soft", target="habits")
    result = env.tick()
    assert env.instance(iid)["status"] == "cancelled" and result.cancelled == 1
    assert env.notes() == [] and env.lines() == []


def test_stale_explicit_reminder_becomes_missed_in_the_inbox_only(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    iid = one_off(env, T0 - timedelta(hours=25))
    env.tick()
    row = env.instance(iid)
    assert row["status"] == "missed" and row["late_by_s"] >= 25 * 3600
    assert env.lines() == []
    note = env.notes()[0]
    assert note["channel"] == "inbox_only" and note["body"] == "A reminder was not shown at the time"


def test_two_due_together_arrive_as_one_generic_digest(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    a = one_off(env, T0 - timedelta(seconds=30), "A")
    b = one_off(env, T0 - timedelta(seconds=20), "B")
    result = env.tick()
    assert result.digests == 1 and len(env.lines()) == 1
    assert env.lines()[0]["body"] == "You have 2 reminders"
    assert env.instance(a)["status"] == env.instance(b)["status"] == "delivered"


def test_inactive_reminder_is_cancelled_not_sent(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    rid = add_reminder(env.db, "Old", active=0)
    iid = add_instance(env.db, rid, T0 - timedelta(seconds=5))
    env.tick()
    assert env.instance(iid)["status"] == "cancelled" and env.lines() == []


def test_heartbeat_and_resume_detection(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    assert env.tick().resumed is False
    assert repo.get_setting(env.db, "daemon_heartbeat_utc") == epoch(T0)
    env.advance(30)
    assert env.tick().resumed is False
    env.advance(3600)
    assert env.tick().resumed is True
    assert tick_mod.daemon_down(env.db, env.clock) is False
    env.advance(600)
    assert tick_mod.daemon_down(env.db, env.clock) is True


def test_zone_change_asks_once_and_never_switches_by_itself(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.system_zone_value = "Europe/Berlin"
    assert env.tick().zone_prompted is True
    env.advance(30)
    assert env.tick().zone_prompted is False
    assert [n["kind"] for n in env.notes("kind='system'")] == ["system"]
    assert repo.get_setting(env.db, "current_tz") == "UTC"


def test_recurring_reminder_materialises_one_instance_at_a_time(tmp_path: Path) -> None:
    env = make_env(tmp_path, **NO_QUIET)
    rid = add_recurring_reminder(env.db, "Morning tablet", "FREQ=DAILY", "2027-01-12T09:00", None, "floating")
    env.tick()
    assert [r["occurrence_key"] for r in instances_of(env.db, rid)] == ["2027-01-13"]
    env.at(datetime(2027, 1, 13, 9, 0, 5, tzinfo=UTC))
    env.tick()
    keys = [(r["occurrence_key"], r["status"]) for r in instances_of(env.db, rid)]
    assert keys == [("2027-01-13", "delivered"), ("2027-01-14", "pending")]


def test_dst_spring_forward_gap_shifts_forward_and_fires_once(tmp_path: Path) -> None:
    start = datetime(2027, 3, 13, 12, 0, tzinfo=UTC)
    env = make_env(tmp_path, start=start, zone="America/New_York", **NO_QUIET)
    rid = add_recurring_reminder(env.db, "Tablet", "FREQ=DAILY", "2027-03-10T02:30", None, "floating", created=start)
    env.tick()
    pending = instances_of(env.db, rid)[0]
    assert pending["occurrence_key"] == "2027-03-14" and pending["due_local"] == "2027-03-14T03:30"
    assert pending["dst_adjusted"] == 1
    assert pending["due_utc"] == epoch(datetime(2027, 3, 14, 7, 30, tzinfo=UTC))
    env.at(datetime(2027, 3, 14, 7, 29, tzinfo=UTC))
    env.tick()
    assert env.lines() == []
    env.at(datetime(2027, 3, 14, 7, 31, tzinfo=UTC))
    env.tick()
    assert len(env.lines()) == 1  # an hour "late" by the clock, never skipped


def test_dst_fall_back_overlap_fires_once_at_the_first_occurrence(tmp_path: Path) -> None:
    start = datetime(2027, 11, 6, 12, 0, tzinfo=UTC)
    env = make_env(tmp_path, start=start, zone="America/New_York", **NO_QUIET)
    rid = add_recurring_reminder(env.db, "Tablet", "FREQ=DAILY", "2027-11-01T01:30", None, "floating", created=start)
    env.tick()
    first = instances_of(env.db, rid)[0]
    assert first["occurrence_key"] == "2027-11-07"
    assert first["due_utc"] == epoch(datetime(2027, 11, 7, 5, 30, tzinfo=UTC))  # the first 01:30 (EDT)
    for minutes in range(0, 180, 30):  # tick across both 01:30s
        env.at(datetime(2027, 11, 7, 5, 0, tzinfo=UTC) + timedelta(minutes=minutes))
        env.tick()
    assert len(env.lines()) == 1


def test_floating_instances_move_with_a_confirmed_zone_change(tmp_path: Path) -> None:
    env = make_env(tmp_path, **NO_QUIET)
    rid = add_recurring_reminder(env.db, "Tablet", "FREQ=DAILY", "2027-01-12T20:00", None, "floating")
    env.tick()
    before = instances_of(env.db, rid)[0]["due_utc"]
    env.setting("current_tz", "Asia/Kolkata")
    env.system_zone_value = "Asia/Kolkata"
    env.tick()
    after = instances_of(env.db, rid)[0]
    assert after["tz"] == "Asia/Kolkata" and after["due_utc"] == before - int(5.5 * 3600)


def test_fixed_zone_reminder_keeps_its_own_zone(tmp_path: Path) -> None:
    env = make_env(tmp_path, zone="Asia/Kolkata", **NO_QUIET)
    rid = add_reminder(
        env.db,
        "Clinic call",
        target="appointments",
        fire_local="2027-01-12T20:00",
        tz="Europe/London",
        time_mode="fixed_zone",
    )
    env.tick()
    inst = instances_of(env.db, rid)[0]
    assert inst["tz"] == "Europe/London" and inst["due_utc"] == epoch(datetime(2027, 1, 12, 20, 0, tzinfo=UTC))


def test_a_broken_reminder_does_not_stop_the_others(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    add_reminder(env.db, "Bad", fire_local="2027-01-12T12:00", tz="Not/AZone", time_mode="fixed_zone")
    one_off(env, T0 - timedelta(seconds=5), "Good")
    env.tick()
    assert len(env.lines()) == 1
