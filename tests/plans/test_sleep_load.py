# ruff: noqa: E501
"""Reading sleep nights from the database (phase H15): read-only, deleted rows ignored, bad rows skipped."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from vitalis.clock import FakeClock
from vitalis.db import connection as dbc
from vitalis.db import migrate, repo
from vitalis.plans import sleep

NOW_DT = datetime(2027, 1, 20, 12, 0, tzinfo=UTC)
NOW = int(NOW_DT.timestamp())
CLOCK = FakeClock(NOW_DT)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    path = tmp_path / "data" / "app.db"
    connection = dbc.connect(path)
    migrate.migrate(connection, backups_dir=path.parent / "backups", now=NOW_DT)
    yield connection
    connection.close()


def add(conn: sqlite3.Connection, night_of: str, **values: object) -> int:
    row = {"night_of": night_of, "original_text": "x", "tz": "UTC", "origin": "user"} | values
    return repo.insert_row(conn, "sleep_log", row, now_utc=NOW)


def test_empty_database_gives_no_nights(conn: sqlite3.Connection) -> None:
    assert sleep.load_sleep_nights(conn, CLOCK) == ()


def test_rows_become_nights_oldest_first_with_text(conn: sqlite3.Connection) -> None:
    add(conn, "2027-01-18", bed_local="2027-01-18T23:10", wake_local="2027-01-19T07:05", quality=2, notes="loud snoring")
    add(conn, "2027-01-17", bed_local="23:40", wake_local="07:00", quality=4, awakenings_text="up twice")
    got = sleep.load_sleep_nights(conn, CLOCK)
    assert [n.night_of for n in got] == [date(2027, 1, 17), date(2027, 1, 18)]
    assert got[1].bed == "23:10" and got[1].wake == "07:05" and got[1].quality == 2
    assert "loud snoring" in got[1].text and "up twice" in got[0].text


def test_deleted_rows_and_old_rows_are_ignored(conn: sqlite3.Connection) -> None:
    gone = add(conn, "2027-01-18", quality=1)
    add(conn, "2026-10-01", quality=1)
    repo.soft_delete(conn, "sleep_log", gone, NOW)
    assert sleep.load_sleep_nights(conn, CLOCK) == ()


def test_bad_values_become_none_not_errors(conn: sqlite3.Connection) -> None:
    add(conn, "2027-01-18", bed_local="late", wake_local="", quality=None)
    (n,) = sleep.load_sleep_nights(conn, CLOCK)
    assert n.bed is None and n.wake is None and n.quality is None


def test_loader_never_writes(conn: sqlite3.Connection) -> None:
    add(conn, "2027-01-18", quality=3)
    before = conn.total_changes
    sleep.load_sleep_nights(conn, CLOCK)
    assert conn.total_changes == before
