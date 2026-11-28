"""The few writes no service covers yet: settings, reminders and appointments the person sets (origin 'user', audited).

Every function is one transaction with a user audit row. Nothing here ever creates a record from model output.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from vitalis import paths
from vitalis.config import ConfigError, load_settings
from vitalis.db import repo
from vitalis.db.connection import write_tx
from vitalis.timeutil.quiet import parse_hhmm
from vitalis.timeutil.zones import local_to_utc

__all__ = ["add_appointment", "add_reminder", "parse_local", "save_quiet_hours", "set_user_setting", "stop_reminder"]

_LOCAL = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
MAX_TITLE = 200
MAX_BODY = 500


def parse_local(value: str | None, what: str) -> str:
    """`YYYY-MM-DDTHH:MM` (the browser's datetime-local value), validated."""
    if value is None or not _LOCAL.fullmatch(value.strip()):
        raise ValueError(f"{what} must look like 2027-01-05T18:00")
    text = value.strip()
    datetime.strptime(text, "%Y-%m-%dT%H:%M")
    return text


def _title(value: str | None, what: str) -> str:
    if value is None or not value.strip() or len(value) > MAX_TITLE:
        raise ValueError(f"{what} is 1 to {MAX_TITLE} characters")
    return value.strip()


def set_user_setting(conn: sqlite3.Connection, now_utc: int, key: str, value: Any) -> None:
    with write_tx(conn):
        repo.set_setting(conn, key, value, now_utc)
        repo.write_audit(
            conn, now_utc, table_name="settings", row_id=0, action="update", actor="user", diff={"key": key}
        )


def add_reminder(
    conn: sqlite3.Connection, now_utc: int, tz: str, *, title: str | None, body: str | None, when: str | None
) -> int:
    label = _title(title, "a reminder title")
    note = body.strip() if body and body.strip() else None
    if note is not None and len(note) > MAX_BODY:
        raise ValueError(f"the note is at most {MAX_BODY} characters")
    fire = parse_local(when, "the time")
    with write_tx(conn):
        rid = repo.insert_reminder(
            conn,
            now_utc,
            target_table="none",
            title=label,
            body_as_entered=note,
            fire_local=fire,
            tz=tz,
            time_mode="floating",
            **{"class": "explicit"},
            active=1,
            origin="user",
        )
        repo.write_audit(
            conn, now_utc, table_name="reminders", row_id=rid, action="insert", actor="user", diff={"kind": "reminder"}
        )
    return rid


def stop_reminder(conn: sqlite3.Connection, now_utc: int, reminder_id: int) -> bool:
    with write_tx(conn):
        if repo.get_row(conn, "reminders", reminder_id) is None:
            return False
        repo.update_row(conn, "reminders", reminder_id, {"active": 0})
        repo.write_audit(
            conn, now_utc, table_name="reminders", row_id=reminder_id, action="update", actor="user", diff={"active": 0}
        )
    return True


def add_appointment(conn: sqlite3.Connection, now_utc: int, tz: str, *, title: str | None, when: str | None) -> int:
    label = _title(title, "an appointment title")
    start = parse_local(when, "the time")
    resolved = local_to_utc(datetime.strptime(start, "%Y-%m-%dT%H:%M"), tz)
    with write_tx(conn):
        rid = repo.insert_appointment(
            conn,
            now_utc,
            title=label,
            start_local=start,
            tz=tz,
            time_mode="fixed_zone",
            start_utc=int(resolved.utc.timestamp()),
            updated_utc=now_utc,
            origin="user",
        )
        repo.write_audit(
            conn,
            now_utc,
            table_name="appointments",
            row_id=rid,
            action="insert",
            actor="user",
            diff={"kind": "appointment"},
        )
    return rid


def save_quiet_hours(config_path: Path | None, start: str, end: str) -> None:
    """Write `[reminders] quiet_start/quiet_end` to config.toml (mode 0600), keeping the region. Atomic replace."""
    import os
    import tempfile

    parse_hhmm(start)
    parse_hhmm(end)
    target = config_path if config_path is not None else paths.config_file()
    try:
        region = load_settings(target).region
    except ConfigError:
        region = "US"
    text = f'[profile]\nregion = "{region}"\n\n[reminders]\nquiet_start = "{start}"\nquiet_end = "{end}"\n'
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".config-", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
