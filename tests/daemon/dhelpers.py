"""Shared helpers for the daemon tests (FakeClock, CaptureNotifier JSONL, tmp SQLite files).

Adapted from Momentum `tests/daemon/dhelpers.py` (REUSE.md). The repo layer has no reminder-instance helpers,
so rows are written with plain SQL here.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from vitalis.clock import FakeClock
from vitalis.config import Settings
from vitalis.daemon.notifiers import CaptureNotifier
from vitalis.daemon.tick import TickResult, tick
from vitalis.db import connection as dbc
from vitalis.db import migrate, repo

T0 = datetime(2027, 1, 12, 12, 0, tzinfo=UTC)  # a Tuesday, midday in UTC
NOW_S = int(T0.timestamp())
NO_QUIET: dict[str, str] = {"quiet_start": "00:00", "quiet_end": "00:00"}


def epoch(moment: datetime) -> int:
    return int(moment.timestamp())


def open_db(path: Path) -> sqlite3.Connection:
    conn = dbc.connect(path / "app.db")
    migrate.migrate(conn, backups_dir=path / "bk", now=T0)
    return conn


@dataclass
class Env:
    db: sqlite3.Connection
    clock: FakeClock
    notifier: CaptureNotifier
    settings: Settings
    path: Path
    zone: str = "UTC"
    system_zone_value: str = "UTC"
    dnd: bool | None = False
    extra_notifiers: list[Any] = field(default_factory=list)

    def tick(self) -> TickResult:
        notifiers: list[Any] = [self.notifier, *self.extra_notifiers]
        return tick(
            self.db,
            self.clock,
            notifiers,
            self.settings,
            system_zone=lambda: self.system_zone_value,
            dnd_probe=lambda: self.dnd,
        )

    def lines(self) -> list[dict[str, Any]]:
        return self.notifier.read()

    def advance(self, seconds: float) -> None:
        self.clock.advance(seconds)

    def at(self, moment: datetime) -> None:
        self.clock.set(moment)

    def setting(self, key: str, value: Any) -> None:
        repo.set_setting(self.db, key, value, epoch(self.clock.now_utc()))

    def instance(self, instance_id: int) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM reminder_instances WHERE id=?", (instance_id,)).fetchone()
        assert row is not None
        return row

    def notes(self, where: str = "1=1", args: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        return self.db.execute(f"SELECT * FROM notifications WHERE {where} ORDER BY id", args).fetchall()  # noqa: S608


def make_env(tmp_path: Path, *, start: datetime = T0, zone: str = "UTC", **settings: Any) -> Env:
    db = open_db(tmp_path)
    repo.set_setting(db, "current_tz", zone, epoch(start))
    return Env(
        db=db,
        clock=FakeClock(start),
        notifier=CaptureNotifier(tmp_path / "capture.jsonl"),
        settings=Settings(**settings),
        path=tmp_path,
        zone=zone,
        system_zone_value=zone,
    )


def add_reminder(
    db: sqlite3.Connection,
    title: str = "Morning tablet",
    cls: str = "explicit",
    *,
    target: str = "medications",
    now_s: int = NOW_S,
    active: int = 1,
    **fields: Any,
) -> int:
    values: dict[str, Any] = {"title": title, "class": cls, "active": active, "target_table": target}
    values.update(fields)
    if "recurrence_id" not in values:
        values.setdefault("fire_local", "2027-01-12T12:00")
        values.setdefault("tz", "UTC")
        values.setdefault("time_mode", "fixed_zone")
    return repo.insert_reminder(db, now_s, **values)


def add_instance(
    db: sqlite3.Connection,
    reminder_id: int,
    due: datetime,
    *,
    key: str | None = None,
    tz: str = "UTC",
    status: str = "pending",
    claimed_utc: int | None = None,
) -> int:
    cur = db.execute(
        "INSERT INTO reminder_instances(reminder_id, occurrence_key, due_local, tz, due_utc, status, claimed_utc)"
        " VALUES (?,?,?,?,?,?,?)",
        (
            reminder_id,
            key or due.strftime("%Y-%m-%dT%H:%M:%S"),
            due.strftime("%Y-%m-%dT%H:%M"),
            tz,
            epoch(due),
            status,
            claimed_utc,
        ),
    )
    assert cur.lastrowid is not None
    return cur.lastrowid


def one_off(
    env: Env,
    due: datetime,
    title: str = "Morning tablet",
    cls: str = "explicit",
    target: str = "medications",
    **kw: Any,
) -> int:
    rid = add_reminder(env.db, title, cls, target=target)
    return add_instance(env.db, rid, due, **kw)


def add_recurring_reminder(
    db: sqlite3.Connection,
    title: str,
    rrule: str,
    dtstart_local: str,
    tz: str | None,
    time_mode: str,
    *,
    cls: str = "explicit",
    target: str = "medications",
    created: datetime = T0,
) -> int:
    rec = repo.insert_recurrence(
        db, epoch(created), rrule=rrule, dtstart_local=dtstart_local, tz=tz, time_mode=time_mode
    )
    return repo.insert_reminder(
        db,
        epoch(created),
        title=title,
        target_table=target,
        recurrence_id=rec,
        tz=tz,
        time_mode=time_mode,
        **{"class": cls},
    )


def instances_of(db: sqlite3.Connection, reminder_id: int) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT * FROM reminder_instances WHERE reminder_id=? ORDER BY due_utc", (reminder_id,)
    ).fetchall()


def add_capture(db: sqlite3.Connection, when: datetime, status: str = "done") -> int:
    cur = db.execute(
        "INSERT INTO captures(source, raw_text, tz, status, created_utc) VALUES ('text','x','UTC',?,?)",
        (status, epoch(when)),
    )
    assert cur.lastrowid is not None
    return cur.lastrowid


def add_crisis_event(
    db: sqlite3.Connection, when: datetime, variant: str | None = "direct", detector: str = "crisis"
) -> None:
    db.execute(
        "INSERT INTO safety_events(detector, rule_id, ruleset_version, stage, variant, action, excerpt_hash,"
        " created_utc)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (detector, "r1", "v1", "pre", variant, "show_crisis_copy_skip_llm", "a" * 64, epoch(when)),
    )


def add_daily_plan(db: sqlite3.Connection, now_s: int = NOW_S) -> int:
    """An active daily plan with one open item (an accepted proposal is required by the schema triggers)."""
    pid = db.execute(
        "INSERT INTO proposals(batch_id, origin, kind, payload_json, source_quote, status, created_utc)"
        " VALUES ('b','plan','daily_actions',?,'q','proposed',?)",
        ('{"items": [{"rule_id": "r", "text": "Walk"}]}', now_s),  # migration 0003: items must match the payload
    ).lastrowid
    db.execute("UPDATE proposals SET status='accepted', decided_utc=? WHERE id=?", (now_s, pid))
    plan = db.execute(
        "INSERT INTO plans(area, week_start, ruleset_version, origin_proposal_id, created_utc, updated_utc)"
        " VALUES ('daily','2027-01-11','v1',?,?,?)",
        (pid, now_s, now_s),
    ).lastrowid
    assert plan is not None
    db.execute(
        "INSERT INTO plan_items(plan_id, position, rule_id, kind, text, source_id, source_url, quoted_line, checked_on,"
        " created_utc) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (plan, 0, "r", "habit", "Walk", "s", "https://example.org", "q", "2027-01-01", now_s),
    )
    return plan


def jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def minutes(n: float) -> timedelta:
    return timedelta(minutes=n)


class Crash(BaseException):
    """Raised by CrashAfterSend to model a crash between send and mark."""


class CrashAfterSend:
    """Delivers through `inner`, then 'crashes' before the daemon can record the delivery."""

    channel = "capture"

    def __init__(self, inner: Any) -> None:
        self.inner = inner

    def send(self, notification: Any) -> Any:
        self.inner.send(notification)
        raise Crash


class FailingNotifier:
    channel = "desktop"

    def __init__(self) -> None:
        self.calls = 0

    def send(self, notification: Any) -> Any:
        self.calls += 1
        from vitalis.interfaces import DeliveryResult

        return DeliveryResult(ok=False, error="bus down")
