"""Mutation checks: each guard is broken on purpose and the scenario that protects it must notice.

A guard whose removal changes nothing is not tested. Each test runs the scenario twice: unmodified (the invariant
holds) and with the guard mutated (the invariant is violated). The mutants are monkeypatches: nothing on disk changes.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from dhelpers import (
    T0,
    Env,
    add_crisis_event,
    add_instance,
    add_reminder,
    make_env,
    one_off,
)

from vitalis.daemon import budget, store
from vitalis.daemon import tick as tick_mod
from vitalis.daemon.notifiers import CaptureNotifier
from vitalis.db import connection as dbc
from vitalis.interfaces import DeliveryResult, Notification

EVENING = datetime(2027, 1, 12, 19, 5, tzinfo=UTC)


def budget_scenario(tmp_path: Path) -> int:
    """Five soft reminders fall due one after another through one evening; returns how many were sent."""
    env = make_env(tmp_path, start=EVENING)
    for i in range(5):
        rid = add_reminder(env.db, f"S{i}", "soft", target="habits")
        add_instance(env.db, rid, EVENING + timedelta(seconds=30 * i - 1), key=f"k{i}")
    for _ in range(5):
        env.tick()
        env.advance(30)
    return len(env.notes("soft=1 AND delivered_ok=1"))


def quiet_scenario(tmp_path: Path) -> int:
    env = make_env(tmp_path, start=datetime(2027, 1, 12, 23, 0, tzinfo=UTC))
    env.setting("nudge_log_today", True)
    one_off(env, env.clock.now_utc() - timedelta(minutes=1), "Stretch", cls="soft", target="habits")
    env.tick()
    return len(env.notes("soft=1 AND delivered_ok=1"))


def crisis_scenario(tmp_path: Path) -> int:
    env = make_env(tmp_path, start=EVENING)
    env.setting("nudge_log_today", True)
    add_crisis_event(env.db, EVENING - timedelta(hours=1))
    env.tick()
    return len(env.notes("soft=1 AND delivered_ok=1"))


class RacingNotifier:
    """While the first daemon is between claim and mark, a second daemon ticks on its own connection."""

    channel = "capture"

    def __init__(self, env: Env, other: sqlite3.Connection) -> None:
        self.env, self.other, self.sent = env, other, 0
        self.inner = CaptureNotifier(env.path / "race.jsonl")
        self.nested = False

    def send(self, notification: Notification) -> DeliveryResult:
        self.sent += 1
        if not self.nested:
            self.nested = True
            tick_mod.tick(
                self.other,
                self.env.clock,
                [self],
                self.env.settings,
                system_zone=lambda: "UTC",
                dnd_probe=lambda: False,
            )
        return DeliveryResult(ok=True)


def claim_scenario(tmp_path: Path) -> int:
    env = make_env(tmp_path)
    one_off(env, T0 - timedelta(seconds=10))
    racer = RacingNotifier(env, dbc.connect(tmp_path / "app.db"))
    tick_mod.tick(env.db, env.clock, [racer], env.settings, system_zone=lambda: "UTC", dnd_probe=lambda: False)
    return racer.sent


def stale_scenario(tmp_path: Path) -> str:
    env = make_env(tmp_path)
    iid = add_instance(
        env.db,
        add_reminder(env.db, "Tablet"),
        T0 - timedelta(minutes=30),
        status="claimed",
        claimed_utc=int((T0 - timedelta(minutes=20)).timestamp()),
    )
    env.tick()
    return str(env.instance(iid)["status"])


def privacy_scenario(tmp_path: Path) -> str:
    env = make_env(tmp_path)
    one_off(env, T0 - timedelta(seconds=5), "Insulin glargine 12 units")
    env.tick()
    return str(env.lines()[0]["body"])


def run_pair(
    scenario: Callable[[Path], Any], tmp_path: Path, patch: Callable[[pytest.MonkeyPatch], None]
) -> tuple[Any, Any]:
    clean = scenario(tmp_path / "clean")
    with pytest.MonkeyPatch.context() as mp:
        patch(mp)
        mutated = scenario(tmp_path / "mutant")
    return clean, mutated


@pytest.fixture
def dirs(tmp_path: Path) -> Path:
    (tmp_path / "clean").mkdir()
    (tmp_path / "mutant").mkdir()
    return tmp_path


def test_mutating_the_nudge_budget_lets_more_than_three_through(dirs: Path) -> None:
    clean, mutated = run_pair(
        budget_scenario, dirs, lambda mp: mp.setattr(budget, "soft_remaining", lambda *a, **k: 99)
    )
    assert clean == 3
    assert mutated > 3


def test_mutating_quiet_hours_lets_a_night_prompt_through(dirs: Path) -> None:
    clean, mutated = run_pair(quiet_scenario, dirs, lambda mp: mp.setattr(budget, "in_quiet", lambda *a, **k: False))
    assert clean == 0
    assert mutated >= 1


def test_mutating_the_crisis_silence_lets_a_prompt_through(dirs: Path) -> None:
    clean, mutated = run_pair(
        crisis_scenario, dirs, lambda mp: mp.setattr(budget, "crisis_silenced", lambda *a, **k: False)
    )
    assert clean == 0
    assert mutated >= 1


def test_mutating_the_claim_makes_a_racing_daemon_send_twice(dirs: Path) -> None:
    clean, mutated = run_pair(
        claim_scenario, dirs, lambda mp: mp.setattr(store, "claim_instance", lambda *a, **k: True)
    )
    assert clean == 1
    assert mutated > 1


def test_mutating_stale_claim_release_loses_the_reminder_after_a_crash(dirs: Path) -> None:
    clean, mutated = run_pair(
        stale_scenario, dirs, lambda mp: mp.setattr(store, "release_stale_claims", lambda *a, **k: 0)
    )
    assert clean == "delivered"
    assert mutated == "claimed"


def test_mutating_the_label_switch_puts_health_text_on_the_lock_screen(dirs: Path) -> None:
    clean, mutated = run_pair(privacy_scenario, dirs, lambda mp: mp.setattr(tick_mod, "_show_label", lambda db: True))
    assert "Insulin" not in clean
    assert "Insulin" in mutated
