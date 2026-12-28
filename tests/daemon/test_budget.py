"""Quiet hours, the daily nudge budget (3), DND, and the 72 h crisis silence."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from dhelpers import add_crisis_event, epoch, open_db

from vitalis.config import Settings
from vitalis.daemon import budget
from vitalis.db import repo

D = datetime(2027, 1, 12, 12, 0, tzinfo=UTC)


@pytest.fixture
def db(tmp_path: Path) -> sqlite3.Connection:
    return open_db(tmp_path)


def soft_row(db: sqlite3.Connection, when: datetime, tz: str = "UTC", ok: int = 1, soft: int = 1) -> None:
    db.execute(
        "INSERT INTO notifications(kind, soft, local_date, title, body, channel, delivered_ok, created_utc)"
        " VALUES ('review_prompt',?,?,'Vitalis','b','capture',?,?)",
        (soft, budget.local_date(when, tz), ok, epoch(when)),
    )


def test_default_quiet_hours_are_2130_to_0800() -> None:
    s = Settings()
    assert (s.quiet_start, s.quiet_end) == ("21:30", "08:00")


@pytest.mark.parametrize(
    ("hour", "minute", "quiet"),
    [(21, 29, False), (21, 30, True), (23, 59, True), (0, 0, True), (7, 59, True), (8, 0, False), (12, 0, False)],
)
def test_quiet_window_crosses_midnight(hour: int, minute: int, quiet: bool) -> None:
    assert budget.in_quiet(datetime(2027, 1, 12, hour, minute, tzinfo=UTC), "UTC", Settings()) is quiet


def test_quiet_hours_use_the_local_zone_not_utc() -> None:
    instant = datetime(2027, 1, 12, 3, 0, tzinfo=UTC)  # 22:00 the evening before in New York
    assert budget.in_quiet(instant, "America/New_York", Settings()) is True
    assert budget.in_quiet(instant, "Asia/Kolkata", Settings()) is False  # 08:30 there


def test_budget_is_three_a_day_by_default(db: sqlite3.Connection) -> None:
    assert budget.NUDGE_BUDGET_MAX == 3
    assert budget.nudge_budget(db) == 3
    assert budget.soft_allowed(db, D, "UTC", Settings()) == 3


def test_fourth_nudge_is_blocked(db: sqlite3.Connection) -> None:
    for i in range(3):
        soft_row(db, D + timedelta(minutes=i))
    assert budget.soft_sent_today(db, D, "UTC") == 3
    assert budget.soft_allowed(db, D + timedelta(minutes=5), "UTC", Settings()) == 0


def test_two_sent_leaves_one(db: sqlite3.Connection) -> None:
    soft_row(db, D)
    soft_row(db, D)
    assert budget.soft_allowed(db, D, "UTC", Settings()) == 1


def test_failed_and_explicit_rows_do_not_count(db: sqlite3.Connection) -> None:
    soft_row(db, D, ok=0)
    soft_row(db, D, soft=0)
    assert budget.soft_sent_today(db, D, "UTC") == 0


def test_budget_cannot_be_raised_above_three_but_can_be_lowered(db: sqlite3.Connection) -> None:
    repo.set_setting(db, "nudge_budget", 10, epoch(D))
    assert budget.nudge_budget(db) == 3
    repo.set_setting(db, "nudge_budget", 1, epoch(D))
    assert budget.nudge_budget(db) == 1
    soft_row(db, D)
    assert budget.soft_allowed(db, D, "UTC", Settings()) == 0


@pytest.mark.parametrize("bad", ["many", -2, None, 2.5, True])
def test_garbage_budget_setting_falls_back_to_the_cap_or_zero(db: sqlite3.Connection, bad: object) -> None:
    repo.set_setting(db, "nudge_budget", bad, epoch(D))
    assert 0 <= budget.nudge_budget(db) <= 3


def test_budget_resets_on_the_next_local_day(db: sqlite3.Connection) -> None:
    for _ in range(3):
        soft_row(db, D)
    assert budget.soft_allowed(db, D + timedelta(hours=1), "UTC", Settings()) == 0
    assert budget.soft_allowed(db, D + timedelta(days=1), "UTC", Settings()) == 3


def test_budget_day_is_the_local_day(db: sqlite3.Connection) -> None:
    # 23:30 UTC is already the next day in Kolkata (05:00), so yesterday's three rows there do not count.
    late = datetime(2027, 1, 12, 23, 30, tzinfo=UTC)
    for _ in range(3):
        soft_row(db, late - timedelta(hours=10), tz="Asia/Kolkata")
    assert budget.soft_allowed(db, late, "Asia/Kolkata", Settings(quiet_start="00:00", quiet_end="00:00")) == 3


def test_no_soft_nudge_in_quiet_hours_even_with_budget(db: sqlite3.Connection) -> None:
    assert budget.soft_allowed(db, datetime(2027, 1, 12, 22, 0, tzinfo=UTC), "UTC", Settings()) == 0


def test_dnd_blocks_soft_but_unknown_dnd_does_not(db: sqlite3.Connection) -> None:
    assert budget.soft_allowed(db, D, "UTC", Settings(), dnd=True) == 0
    assert budget.soft_allowed(db, D, "UTC", Settings(), dnd=None) == 3
    assert budget.soft_allowed(db, D, "UTC", Settings(), dnd=False) == 3


def test_crisis_capture_silences_soft_prompts_for_72_hours(db: sqlite3.Connection) -> None:
    add_crisis_event(db, D)
    assert budget.crisis_silenced(db, epoch(D) + 60) is True
    assert budget.soft_allowed(db, D + timedelta(hours=1), "UTC", Settings()) == 0
    assert budget.crisis_silenced(db, epoch(D) + 72 * 3600 - 1) is True
    assert budget.crisis_silenced(db, epoch(D) + 72 * 3600) is False
    assert (
        budget.soft_allowed(
            db, D + timedelta(hours=72, minutes=1), "UTC", Settings(quiet_start="00:00", quiet_end="00:00")
        )
        == 3
    )


def test_soft_crisis_variant_and_other_detectors_do_not_silence(db: sqlite3.Connection) -> None:
    add_crisis_event(db, D, variant="soft")
    add_crisis_event(db, D, detector="red_flag")
    assert budget.crisis_silenced(db, epoch(D) + 60) is False


def test_silence_constant_is_72_hours() -> None:
    assert budget.SILENCE_S == 72 * 3600
