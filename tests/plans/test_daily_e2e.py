# ruff: noqa: E501
"""End to end (phase H15): real migrated database, real context, nutrition + sleep plans accepted, 30 simulated days.

The daily view never exceeds 3 items, and it drops items on and after days the person reports low energy.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from vitalis.clock import FakeClock
from vitalis.db import connection as dbc
from vitalis.db import migrate, repo
from vitalis.plans import context as cx
from vitalis.plans import daily, nutrition, render_daily, sleep

START = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)
ACTIVITY_RULES = ("act.move_more", "act.some_better", "act.spread_out", "act.start_low")


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    path = tmp_path / "data" / "app.db"
    connection = dbc.connect(path)
    migrate.migrate(connection, backups_dir=path.parent / "backups", now=START)
    repo.upsert_profile(connection, int(START.timestamp()), adult_confirmed=1, region="UK", pregnancy_status="not_pregnant")
    yield connection
    connection.close()


def log_sleep(conn: sqlite3.Connection, night_of: date, quality: int) -> None:
    repo.insert_row(
        conn,
        "sleep_log",
        {"night_of": night_of.isoformat(), "bed_local": "23:10", "wake_local": "07:05", "quality": quality,
         "original_text": "x", "tz": "UTC", "origin": "user"},
        now_utc=int(START.timestamp()),
    )


def accepted_from_plans(ctx: cx.PlanContext, nights: tuple[sleep.SleepNight, ...], clock: FakeClock) -> tuple[daily.AcceptedItem, ...]:
    """What the person accepted: every item of the real nutrition and sleep plans plus four activity rules."""
    nut = nutrition.build_nutrition_plan(ctx, clock)
    slp = sleep.build_sleep_plan(ctx, nights, clock)
    items = [daily.AcceptedItem(i.rule_id, "nutrition") for i in nut.items]
    items += [daily.AcceptedItem(i.rule_id, "sleep") for i in slp.items if i.rule_id != "sleep.duration_info"]
    items += [daily.AcceptedItem(r, "activity") for r in ACTIVITY_RULES]
    return tuple(items)


def test_thirty_days_never_exceed_three_and_drop_items_after_low_energy(conn: sqlite3.Connection) -> None:
    clock = FakeClock(START)
    for i in range(1, 8):
        log_sleep(conn, (START - timedelta(days=i)).date(), 3)
    ctx = cx.build_context(conn, clock)
    nights = sleep.load_sleep_nights(conn, clock)
    accepted = accepted_from_plans(ctx, nights, clock)
    assert len({a.area for a in accepted}) == 3 and len(accepted) >= 6

    energy: list[daily.EnergyEntry] = []
    events: list[daily.ActionEvent] = []
    counts: dict[int, int] = {}
    for offset in range(30):
        clock.set(START + timedelta(days=offset)) if hasattr(clock, "set") else None
        today = (START + timedelta(days=offset)).date()
        if offset in (10, 11, 20):
            energy.append(daily.EnergyEntry(today, 2))
        view = daily.build_daily_view(
            ctx, clock, daily.DailyInputs(accepted=accepted, events=tuple(events), energy=tuple(energy)), local_date=today
        )
        counts[offset] = len(view.actions)
        assert view.status == "ok" and len(view.actions) <= 3
        text = render_daily.render_daily(view)
        assert text.count("[ ]") == len(view.actions)
        for a in view.actions:  # the person ticks what is shown; skips on some days
            events.append(daily.ActionEvent(today, a.rule_id, "skipped" if offset % 9 == 5 else "done"))

    assert counts[0] == 3 and counts[5] == 3
    assert counts[10] == 1 and counts[20] == 1  # low energy that very day
    assert counts[11] == 1
    assert counts[12] <= 2  # two low-energy days inside the last seven
    assert max(counts.values()) <= 3
    # reduced days never have more items than the same day without the energy signal
    baseline = daily.build_daily_view(
        ctx, clock, daily.DailyInputs(accepted=accepted), local_date=(START + timedelta(days=10)).date()
    )
    assert counts[10] < len(baseline.actions)


def test_a_symptom_logged_on_day_five_empties_that_day_only(conn: sqlite3.Connection) -> None:
    clock = FakeClock(START)
    ctx = cx.build_context(conn, clock)
    accepted = accepted_from_plans(ctx, (), clock)
    inputs = daily.DailyInputs(accepted=accepted)
    today = START.date()
    assert len(daily.build_daily_view(ctx, clock, inputs, local_date=today).actions) == 3
    paused = daily.build_daily_view(
        ctx, clock, daily.DailyInputs(accepted=accepted, new_symptom_entries=("sore knee after the run",)), local_date=today
    )
    assert paused.actions == () and paused.status == "paused_symptom"
    assert len(daily.build_daily_view(ctx, clock, inputs, local_date=today + timedelta(days=1)).actions) == 3
