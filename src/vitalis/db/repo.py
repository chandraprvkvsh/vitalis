"""Plain-sqlite3 data helpers (no ORM). Callers own transactions (`connection.write_tx`).

Conventions:
- Every function takes the connection first. Times are passed in as epoch seconds (`now_utc`); nothing here reads a
  clock, so FakeClock-driven tests stay deterministic.
- Table and column names are checked against the real schema before they reach SQL; values are bound parameters.
- Health text is stored verbatim. Nothing here trims, normalises, converts units or interprets a value.
- The confirm-gate triggers still apply: a row with `origin='llm'` or an `origin_proposal_id` needs an accepted or
  edited proposal, or SQLite raises `IntegrityError("unconfirmed proposal")`.
- `safety_events` accepts a 64-hex keyed hash only; `search_log` accepts the minimised query and source URLs only.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from vitalis.safety import events as safety_events

__all__ = [
    "ACTIVITY_EXTRAS_KEY",
    "FORGET_PHRASE",
    "ConfirmationRequiredError",
    "ForgetReport",
    "decide_proposal",
    "export_all",
    "forget_everything",
    "get_activity_extras",
    "get_context_section",
    "get_profile",
    "get_row",
    "get_setting",
    "hard_delete",
    "insert_row",
    "list_rows",
    "llm_rows_without_accepted_proposal",
    "record_safety_event",
    "record_search",
    "restore",
    "set_activity_extras",
    "set_context_section",
    "set_setting",
    "soft_delete",
    "update_row",
    "upsert_profile",
    "write_audit",
]

FORGET_PHRASE = "FORGET EVERYTHING"
EXPORT_NOTICE = "This file contains your health information. Keep it private and store it somewhere safe."
SEARCH_STATUSES = frozenset({"ok", "no_verified_sources", "failed", "blocked_by_safety"})
MAX_QUERY = 500
MAX_URL = 2048
_HEX64 = re.compile(r"[0-9a-f]{64}")
_BACKUP_NAME = re.compile(r"app-\d+-\d{8}T\d{6}Z(-\d+)?\.db")

TABLES = frozenset(
    {
        "settings", "profile", "context_sections", "captures", "llm_calls", "proposals", "safety_events",
        "recurrences", "source_docs", "care_team", "conditions", "goals", "issues", "medications", "symptom_log",
        "diet_log", "diet_notes", "activity_log", "sleep_log", "mood_log", "lab_results", "measurements", "habits",
        "med_events", "diet_items", "habit_events", "appointments", "clinician_questions", "reminders",
        "reminder_instances", "notifications", "search_log", "audit_log",
        "plans", "plan_items", "activity_levels", "plan_adaptations", "plan_progress_snapshots",
    }
)  # fmt: skip


class ConfirmationRequiredError(RuntimeError):
    """A destructive call was made without the exact confirmation phrase."""


def _columns(conn: sqlite3.Connection, table: str) -> frozenset[str]:
    if table not in TABLES:
        raise ValueError(f"unknown table: {table!r}")
    return frozenset(row["name"] for row in conn.execute(f"PRAGMA table_info({table})"))


def _check_columns(known: frozenset[str], table: str, names: Iterable[str]) -> None:
    for name in names:
        if name not in known:
            raise ValueError(f"unknown column {name!r} for table {table!r}")


# --------------------------------------------------------------------------- generic helpers


def insert_row(conn: sqlite3.Connection, table: str, values: Mapping[str, Any], *, now_utc: int | None = None) -> int:
    """Insert one row and return its rowid. Fills created_utc/updated_utc from `now_utc` when absent."""
    known = _columns(conn, table)
    data = dict(values)
    if now_utc is not None:
        for stamp in ("created_utc", "updated_utc"):
            if stamp in known:
                data.setdefault(stamp, now_utc)
    _check_columns(known, table, data)
    if not data:
        cur = conn.execute(f"INSERT INTO {table} DEFAULT VALUES")
    else:
        names = ", ".join(f'"{name}"' for name in data)
        marks = ", ".join("?" for _ in data)
        cur = conn.execute(f"INSERT INTO {table}({names}) VALUES ({marks})", tuple(data.values()))  # noqa: S608
    if cur.lastrowid is None:  # pragma: no cover - INSERT always sets it
        raise sqlite3.DatabaseError("insert returned no rowid")
    return cur.lastrowid


def get_row(conn: sqlite3.Connection, table: str, row_id: int) -> sqlite3.Row | None:
    _columns(conn, table)
    row: sqlite3.Row | None = conn.execute(f"SELECT * FROM {table} WHERE id=?", (row_id,)).fetchone()  # noqa: S608
    return row


def list_rows(
    conn: sqlite3.Connection,
    table: str,
    *,
    where: Mapping[str, Any] | None = None,
    order_by: str = "id",
    limit: int | None = None,
    include_deleted: bool = False,
) -> list[sqlite3.Row]:
    """Rows matching equality filters (`None` matches NULL), ascending by `order_by`.

    Soft-deleted rows are hidden unless `include_deleted` is true.
    """
    known = _columns(conn, table)
    conditions = dict(where or {})
    _check_columns(known, table, [order_by, *conditions])
    clauses = [f'"{name}" IS ?' for name in conditions]
    if "deleted_utc" in known and not include_deleted:
        clauses.append("deleted_utc IS NULL")
    sql = f"SELECT * FROM {table}"  # noqa: S608 - table and columns validated above
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += f' ORDER BY "{order_by}"'
    params: list[Any] = list(conditions.values())
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    return list(conn.execute(sql, params).fetchall())


def update_row(
    conn: sqlite3.Connection, table: str, row_id: int, values: Mapping[str, Any], *, now_utc: int | None = None
) -> bool:
    """Update columns of one row; sets updated_utc when the table has it and `now_utc` is given."""
    known = _columns(conn, table)
    data = dict(values)
    _check_columns(known, table, data)
    if not data:
        return False
    if now_utc is not None and "updated_utc" in known:
        data.setdefault("updated_utc", now_utc)
    assignments = ", ".join(f'"{name}"=?' for name in data)
    cur = conn.execute(f"UPDATE {table} SET {assignments} WHERE id=?", (*data.values(), row_id))  # noqa: S608
    return cur.rowcount == 1


def soft_delete(conn: sqlite3.Connection, table: str, row_id: int, now_utc: int) -> bool:
    """Hide a record (sets deleted_utc). False when it is missing or already deleted."""
    known = _columns(conn, table)
    if "deleted_utc" not in known:
        raise ValueError(f"table {table!r} has no soft delete")
    stamp = ", updated_utc=?" if "updated_utc" in known else ""
    params: tuple[Any, ...] = (now_utc, now_utc, row_id) if stamp else (now_utc, row_id)
    cur = conn.execute(
        f"UPDATE {table} SET deleted_utc=?{stamp} WHERE id=? AND deleted_utc IS NULL",  # noqa: S608
        params,
    )
    return cur.rowcount == 1


def restore(conn: sqlite3.Connection, table: str, row_id: int, now_utc: int) -> bool:
    """Undo a soft delete. False when the row is missing or not deleted."""
    known = _columns(conn, table)
    if "deleted_utc" not in known:
        raise ValueError(f"table {table!r} has no soft delete")
    stamp = ", updated_utc=?" if "updated_utc" in known else ""
    params: tuple[Any, ...] = (now_utc, row_id) if stamp else (row_id,)
    cur = conn.execute(
        f"UPDATE {table} SET deleted_utc=NULL{stamp} WHERE id=? AND deleted_utc IS NOT NULL",  # noqa: S608
        params,
    )
    return cur.rowcount == 1


def hard_delete(conn: sqlite3.Connection, table: str, row_id: int) -> bool:
    """Remove one row for good (secure_delete is on, so freed pages are zeroed). Honours foreign keys."""
    _columns(conn, table)
    return conn.execute(f"DELETE FROM {table} WHERE id=?", (row_id,)).rowcount == 1  # noqa: S608


# --------------------------------------------------------------------------- per-table wrappers
# Each takes the connection, `now_utc` and the column values as keyword arguments, and returns the new rowid.
# `class` is a Python keyword: pass it as `**{"class": "explicit"}` for reminders.


def insert_capture(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "captures", fields, now_utc=now_utc)


def insert_llm_call(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "llm_calls", fields, now_utc=now_utc)


def insert_proposal(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "proposals", fields, now_utc=now_utc)


def insert_condition(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "conditions", fields, now_utc=now_utc)


def insert_goal(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "goals", fields, now_utc=now_utc)


def insert_issue(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "issues", fields, now_utc=now_utc)


def insert_medication(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "medications", fields, now_utc=now_utc)


def insert_symptom(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "symptom_log", fields, now_utc=now_utc)


def insert_meal(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "diet_log", fields, now_utc=now_utc)


def insert_diet_note(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "diet_notes", fields, now_utc=now_utc)


def insert_activity(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "activity_log", fields, now_utc=now_utc)


def insert_sleep(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "sleep_log", fields, now_utc=now_utc)


def insert_mood(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "mood_log", fields, now_utc=now_utc)


def insert_lab_result(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    """Labs are stored exactly as printed: value, unit, range and flag text are never altered."""
    return insert_row(conn, "lab_results", fields, now_utc=now_utc)


def insert_measurement(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "measurements", fields, now_utc=now_utc)


def insert_habit(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "habits", fields, now_utc=now_utc)


def insert_appointment(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "appointments", fields, now_utc=now_utc)


def insert_clinician_question(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "clinician_questions", fields, now_utc=now_utc)


def insert_reminder(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "reminders", fields, now_utc=now_utc)


def insert_recurrence(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "recurrences", fields, now_utc=now_utc)


def insert_care_team(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> int:
    return insert_row(conn, "care_team", fields, now_utc=now_utc)


# --------------------------------------------------------------------------- settings, profile, context


def set_setting(conn: sqlite3.Connection, key: str, value: Any, now_utc: int) -> None:
    conn.execute(
        "INSERT INTO settings(key, value_json, updated_utc) VALUES (?, ?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_utc=excluded.updated_utc",
        (key, json.dumps(value), now_utc),
    )


def get_setting(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value_json FROM settings WHERE key=?", (key,)).fetchone()
    return default if row is None else json.loads(row["value_json"])


ACTIVITY_EXTRAS_KEY = "activity_inputs"
_EXTRAS_DEFAULT: dict[str, Any] = {
    "equipment": [], "windows": [], "available_days": [], "shift_worker": False, "injuries": []
}  # fmt: skip
MAX_INJURIES = 10
MAX_INJURY_CHARS = 200


def set_activity_extras(
    conn: sqlite3.Connection,
    now_utc: int,
    *,
    equipment: Iterable[str] = (),
    windows: Iterable[str] = (),
    available_days: Iterable[int] = (),
    shift_worker: bool = False,
    injuries: Iterable[str] = (),
) -> None:
    """Store the activity inputs the tables have no column for (equipment, time windows, days, shift work, injuries).

    They live in one `settings` row (key `activity_inputs`) as the person stated them: no migration, and export and
    forget already cover `settings`. Types and sizes are checked here; the vocabulary is checked by the service layer.
    """
    if not isinstance(shift_worker, bool):
        raise ValueError("shift_worker must be true or false")
    gear, slots, hurts = list(equipment), list(windows), list(injuries)
    days = sorted(set(available_days))
    if not all(isinstance(x, str) and 0 < len(x) <= 40 for x in [*gear, *slots]):
        raise ValueError("equipment and windows must be short words")
    if not all(type(d) is int and 0 <= d <= 6 for d in days):
        raise ValueError("available_days are weekday numbers 0 (Monday) to 6 (Sunday)")
    if len(hurts) > MAX_INJURIES or not all(isinstance(x, str) and 0 < len(x) <= MAX_INJURY_CHARS for x in hurts):
        raise ValueError(f"at most {MAX_INJURIES} injuries of up to {MAX_INJURY_CHARS} characters")
    set_setting(
        conn,
        ACTIVITY_EXTRAS_KEY,
        {"equipment": sorted(set(gear)), "windows": slots, "available_days": days, "shift_worker": shift_worker,
         "injuries": hurts},
        now_utc,
    )  # fmt: skip


def get_activity_extras(conn: sqlite3.Connection) -> dict[str, Any]:
    """The stored activity inputs, or the cautious defaults for any key that is missing or malformed."""
    raw = get_setting(conn, ACTIVITY_EXTRAS_KEY, None)
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in _EXTRAS_DEFAULT.items()}
    if isinstance(raw, dict):
        for key in out:
            value = raw.get(key)
            if isinstance(value, type(out[key])):
                out[key] = value
    return out


def get_profile(conn: sqlite3.Connection) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM profile WHERE id=1").fetchone()
    return row


def upsert_profile(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> None:
    """Create the single profile row or change the given columns (the rest keep their values or defaults)."""
    known = _columns(conn, "profile")
    if "id" in fields or "updated_utc" in fields:
        raise ValueError("id and updated_utc are managed here")
    _check_columns(known, "profile", fields)
    names = ["id", *fields, "updated_utc"]
    marks = ", ".join("?" for _ in names)
    updates = ", ".join(f'"{n}"=excluded."{n}"' for n in [*fields, "updated_utc"])
    quoted = ", ".join(f'"{n}"' for n in names)
    conn.execute(
        f"INSERT INTO profile({quoted}) VALUES ({marks})"  # noqa: S608
        f" ON CONFLICT(id) DO UPDATE SET {updates}",
        (1, *fields.values(), now_utc),
    )


def set_context_section(conn: sqlite3.Connection, section: str, body: str, now_utc: int) -> None:
    """Create or replace a context section, bumping its version."""
    conn.execute(
        "INSERT INTO context_sections(section, body, version, updated_utc) VALUES (?, ?, 1, ?)"
        " ON CONFLICT(section) DO UPDATE SET body=excluded.body, version=version+1, updated_utc=excluded.updated_utc",
        (section, body, now_utc),
    )


def get_context_section(conn: sqlite3.Connection, section: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM context_sections WHERE section=?", (section,)).fetchone()
    return row


# --------------------------------------------------------------------------- proposals and the confirm gate


def decide_proposal(
    conn: sqlite3.Connection,
    proposal_id: int,
    new_status: Literal["accepted", "edited", "rejected", "expired"],
    now_utc: int,
) -> bool:
    """Decide a still-open proposal. False when it was already decided (conditional update)."""
    if new_status not in ("accepted", "edited", "rejected", "expired"):
        raise ValueError(f"cannot decide a proposal with status {new_status!r}")
    cur = conn.execute(
        "UPDATE proposals SET status=?, decided_utc=? WHERE id=? AND status='proposed'",
        (new_status, now_utc, proposal_id),
    )
    return cur.rowcount == 1


def llm_rows_without_accepted_proposal(conn: sqlite3.Connection) -> dict[str, list[int]]:
    """Audit query: ids of rows that are model-originated or cite a proposal that is not accepted or edited.

    Always `{}` while the triggers are intact. A non-empty result means the gate was bypassed.
    """
    found: dict[str, list[int]] = {}
    for table in sorted(TABLES):
        known = _columns(conn, table)
        if not {"origin", "origin_proposal_id"} <= known:
            continue
        # A plan proposal may only be the origin of a plan (never of a record), see migration 0003.
        not_plan = "" if table == "plans" else " AND p.origin<>'plan'"
        rows = conn.execute(
            f"SELECT id FROM {table} WHERE (origin='llm' OR origin_proposal_id IS NOT NULL) AND NOT EXISTS"  # noqa: S608
            f" (SELECT 1 FROM proposals p WHERE p.id=origin_proposal_id AND p.status IN('accepted','edited'){not_plan})"
            " ORDER BY id"
        ).fetchall()
        if rows:
            found[table] = [int(r["id"]) for r in rows]
    return found


# --------------------------------------------------------------------------- safety, search and audit logs


def record_safety_event(conn: sqlite3.Connection, event: safety_events.SafetyEvent, now_utc: int) -> int:
    """Store one safety event. The hash must already be a 64-hex keyed digest; text is refused."""
    if not _HEX64.fullmatch(event.excerpt_hash):
        raise ValueError("excerpt_hash must be a 64-character lowercase hex digest (never the text)")
    return insert_row(
        conn,
        "safety_events",
        {
            "detector": event.detector,
            "rule_id": event.rule_id,
            "ruleset_version": event.ruleset_version,
            "stage": event.stage,
            "variant": event.variant,
            "action": event.action,
            "excerpt_hash": event.excerpt_hash,
            "created_utc": now_utc,
        },
    )


def record_search(
    conn: sqlite3.Connection,
    now_utc: int,
    *,
    outgoing_query: str,
    source_urls: Sequence[str],
    redaction_summary: Mapping[str, int],
    user_approved: bool,
    mode: str,
    status: str,
) -> int:
    """Log one search: the minimised query that left the machine and the source URLs. Never the user's question.

    `redaction_summary` is counts per kind of thing removed, so it cannot carry the removed text.
    """
    if not outgoing_query.strip() or len(outgoing_query) > MAX_QUERY:
        raise ValueError(f"outgoing_query must be 1 to {MAX_QUERY} characters")
    if status not in SEARCH_STATUSES:
        raise ValueError(f"unknown search status {status!r}")
    for url in source_urls:
        if not (isinstance(url, str) and url.startswith(("https://", "http://")) and len(url) <= MAX_URL):
            raise ValueError("source_urls must be http(s) URLs")
    for key, count in redaction_summary.items():
        if not isinstance(key, str) or type(count) is not int or count < 0:
            raise ValueError("redaction_summary must map a label to a non-negative count")
    return insert_row(
        conn,
        "search_log",
        {
            "outgoing_query": outgoing_query,
            "redaction_summary_json": json.dumps(dict(redaction_summary), sort_keys=True),
            "source_urls_json": json.dumps(list(source_urls)),
            "user_approved": int(user_approved),
            "mode": mode,
            "status": status,
            "created_utc": now_utc,
        },
    )


def write_audit(
    conn: sqlite3.Connection,
    now_utc: int,
    *,
    table_name: str,
    row_id: int,
    action: Literal["insert", "update", "delete"],
    actor: Literal["user", "system", "user_confirmed_proposal"],
    proposal_id: int | None = None,
    diff: Mapping[str, Any] | None = None,
) -> int:
    return insert_row(
        conn,
        "audit_log",
        {
            "table_name": table_name,
            "row_id": row_id,
            "action": action,
            "actor": actor,
            "proposal_id": proposal_id,
            "diff_json": None if diff is None else json.dumps(diff),
            "created_utc": now_utc,
        },
    )


# --------------------------------------------------------------------------- export and forget


def _all_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
    return [str(r[0]) for r in rows]


def _json_default(value: object) -> str:
    if isinstance(value, bytes):
        return value.hex()
    raise TypeError(f"cannot export {type(value).__name__}")


def export_all(conn: sqlite3.Connection, dest: str | Path, now_utc: int, *, overwrite: bool = False) -> Path:
    """Write every table (soft-deleted rows included) to one JSON file, mode 0600.

    Refuses to overwrite unless asked, and never writes through a symlink. A missing parent directory is
    created 0700. The file starts with a notice that it contains health information.
    """
    target = Path(dest)
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        pass
    else:
        if stat.S_ISLNK(info.st_mode):
            raise OSError(f"{target} is a symlink; refusing to write through it")
        if not overwrite:
            raise FileExistsError(str(target))
    if not target.parent.exists():
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = {
        "notice": EXPORT_NOTICE,
        "schema_version": int(conn.execute("PRAGMA user_version").fetchone()[0]),
        "exported_utc": now_utc,
        "tables": {t: [dict(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in _all_tables(conn)},  # noqa: S608
    }
    temp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, default=_json_default)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, 0o600)
        os.replace(temp, target)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return target


@dataclass(frozen=True, slots=True)
class ForgetReport:
    rows_deleted: int
    backups_removed: int
    vacuumed: bool
    event_key_removed: bool


def _db_file(conn: sqlite3.Connection) -> Path | None:
    for row in conn.execute("PRAGMA database_list"):
        if row["name"] == "main" and row["file"]:
            return Path(str(row["file"]))
    return None


def _wipe_file(path: Path) -> None:
    """Overwrite a file with zeros, then remove it. Best effort: flash storage can keep old blocks."""
    size = path.stat().st_size
    with path.open("r+b") as handle:
        remaining = size
        while remaining > 0:
            chunk = min(remaining, 1 << 20)
            handle.write(b"\x00" * chunk)
            remaining -= chunk
        handle.flush()
        os.fsync(handle.fileno())
    path.unlink()


_DELETE_GUARDS = ("trg_plan_items_no_delete", "trg_activity_levels_no_delete")


def forget_everything(
    conn: sqlite3.Connection,
    *,
    confirm: str,
    backups_dir: Path | None = None,
    rotate_event_key: bool = True,
) -> ForgetReport:
    """Delete every row in every table, remove migration backups, then checkpoint and VACUUM.

    `confirm` must be exactly `FORGET_PHRASE`. The schema and version stay, so the app can start fresh. With
    secure_delete on, deleted content is zeroed in the database pages; the VACUUM rebuilds the file. Backups
    are overwritten with zeros and removed. The safety-event HMAC key is removed too (a new one is made on next
    use), because the old hashes are gone. Storage hardware can retain old blocks; full-disk encryption is the
    real protection (docs/STORAGE.md).
    """
    if not isinstance(confirm, str) or confirm != FORGET_PHRASE:
        raise ConfirmationRequiredError(f"pass confirm={FORGET_PHRASE!r} to delete everything")
    if conn.in_transaction:
        raise RuntimeError("forget_everything cannot run inside a transaction")
    db_file = _db_file(conn)
    conn.execute("PRAGMA secure_delete=ON")
    deleted = 0
    conn.execute("PRAGMA foreign_keys=OFF")  # cannot change inside a transaction; rows go in one unit
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            # The delete guards (migration 0003) go inside this transaction and come back with it.
            guards = conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='trigger' AND name IN(?, ?)", _DELETE_GUARDS
            ).fetchall()
            for guard in guards:
                conn.execute(f"DROP TRIGGER {guard['name']}")
            for table in _all_tables(conn):
                deleted += conn.execute(f"DELETE FROM {table}").rowcount  # noqa: S608
            for guard in guards:
                conn.execute(guard["sql"])
            if conn.execute("PRAGMA foreign_key_check").fetchall():  # pragma: no cover - all tables are empty
                raise sqlite3.IntegrityError("foreign key check failed after delete")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.execute("VACUUM")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    removed = 0
    folder = backups_dir if backups_dir is not None else (db_file.parent / "backups" if db_file else None)
    if folder is not None and folder.is_dir():
        for entry in sorted(folder.iterdir()):
            if _BACKUP_NAME.fullmatch(entry.name) and entry.is_file() and not entry.is_symlink():
                _wipe_file(entry)
                removed += 1
    key_removed = False
    if rotate_event_key:
        key = safety_events.secret_path()
        if key.is_file() and not key.is_symlink():
            _wipe_file(key)
            key_removed = True
    return ForgetReport(rows_deleted=deleted, backups_removed=removed, vacuumed=True, event_key_removed=key_removed)
