"""Export, import and forget.

- `export_json` writes every table (soft-deleted rows and the audit log included) with the fixed health-information
  notice, mode 0600, never through a symlink, refusing to overwrite (`db.repo.export_all`).
- `import_data` restores such a file into an EMPTY database in one transaction. The confirm gate still applies: a row
  that cites a proposal needs that proposal accepted or edited in the file, or the whole import is refused and rolled
  back. Proposals are inserted open and then given their recorded decision (the triggers allow a decision exactly once).
- `export_markdown` is a readable copy of the person's own words (labs as printed).
- `forget` needs the exact typed phrase `FORGET EVERYTHING` (`db.repo.forget_everything`).
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from pathlib import Path
from typing import Any

from vitalis.db import migrate, plan_repo, repo
from vitalis.db.connection import write_tx
from vitalis.plans import activity, daily, loader

__all__ = [
    "FORGET_PHRASE",
    "ExportError",
    "ImportRefused",
    "export_json",
    "export_markdown",
    "forget",
    "import_data",
    "read_export",
]

FORGET_PHRASE = repo.FORGET_PHRASE
MAX_FILE_BYTES = 256 * 1024 * 1024


class ExportError(Exception):
    """A file could not be written."""


class ImportRefused(ExportError):
    """The file was refused; nothing was imported."""


def export_json(conn: sqlite3.Connection, dest: str | Path, *, now_utc: int, overwrite: bool = False) -> Path:
    return repo.export_all(conn, dest, now_utc, overwrite=overwrite)


def forget(conn: sqlite3.Connection, *, confirm: str, backups_dir: Path | None = None) -> repo.ForgetReport:
    """Delete everything. `confirm` must be exactly `FORGET_PHRASE`; anything else raises and deletes nothing."""
    return repo.forget_everything(conn, confirm=confirm, backups_dir=backups_dir)


def read_export(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    if target.stat().st_size > MAX_FILE_BYTES:
        raise ImportRefused("The export file is too large.")
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ImportRefused("The file is not valid JSON.") from exc
    if not isinstance(data, dict):
        raise ImportRefused("The export file must hold a JSON object.")
    return data


def _validate(conn: sqlite3.Connection, data: Any) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(data, dict) or not isinstance(data.get("notice"), str):
        raise ImportRefused("This is not a Vitalis export.")
    version = data.get("schema_version")
    if isinstance(version, bool) or not isinstance(version, int):
        raise ImportRefused("The export has no valid schema_version.")
    if version > migrate.current_version(conn):
        raise ImportRefused(f"The export is from a newer version of the app (schema {version}); update the app first.")
    tables = data.get("tables")
    if not isinstance(tables, dict):
        raise ImportRefused("The export's tables must be an object.")
    for name, rows in tables.items():
        if name not in repo.TABLES:
            raise ImportRefused(f"unknown table {name!r} in the export")
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ImportRefused(f"The rows of {name} must be a list of objects.")
        columns = {r["name"] for r in conn.execute(f"PRAGMA table_info({name})")}
        for row in rows:
            for column, value in row.items():
                if column not in columns:
                    raise ImportRefused(f"unknown column {column!r} in {name}")
                if value is not None and not isinstance(value, int | float | str):
                    raise ImportRefused(f"unsupported value in {name}.{column}")
    return tables


def _items_ok(items: Any, rules: dict[str, Any], area: str) -> bool:
    if not isinstance(items, list):
        return False
    for entry in items:
        rule = rules.get(str(entry.get("rule_id"))) if isinstance(entry, dict) else None
        allowed = {rule.text, daily.shown_text(rule.list, rule.text)} if rule is not None and area == "daily" else (
            {rule.text} if rule is not None else set()
        )
        if (rule is None or entry.get("text") not in allowed or entry.get("quoted_line") != rule.quoted_line
                or entry.get("source_url") != rule.source_url or entry.get("source_id") != rule.source_id
                or entry.get("checked_on") != rule.checked_on.isoformat()):  # fmt: skip
            return False
    return True


def _check_plan_content(tables: dict[str, list[dict[str, Any]]], now_utc: int) -> None:
    """Plan text and levels in a file are checked against the guideline data and the step rules, not trusted.

    Every plan item and every plan proposal item must be the guideline item for its `rule_id` (wording, source, quote,
    check date); levels must start at or below the starting cap and move by valid steps (the database triggers check
    the rest as the rows go in). A tampered or shared file is refused whole."""
    ruleset = loader.load_ruleset()
    rules = {r.id: r for r in ruleset.rules}
    ceiling = activity._ceiling(ruleset)
    plan_rows = tables.get("plans", [])
    area_of = {row.get("id"): row.get("area") for row in plan_rows}
    for row in tables.get("plan_items", []):
        area = str(area_of.get(row.get("plan_id")))
        if not _items_ok([row], rules, area):
            raise ImportRefused("A plan item in the file does not match the guideline data.")
    for row in tables.get("proposals", []):
        kind = plan_repo.PLAN_KINDS.get(str(row.get("kind")))
        if row.get("origin") == "plan" and kind is not None:
            try:
                payload = json.loads(row.get("payload_json") or "{}")
            except (TypeError, ValueError) as exc:
                raise ImportRefused("A plan proposal in the file is not valid.") from exc
            if not isinstance(payload, dict) or not _items_ok(payload.get("items"), rules, kind):
                raise ImportRefused("A plan proposal in the file does not match the guideline data.")
    previous: dict[str, Any] | None = None
    for level in sorted(tables.get("activity_levels", []), key=lambda r: r.get("level_id", 0)):
        minutes, strength = level.get("minutes"), level.get("strength_days")
        if not isinstance(minutes, int) or not isinstance(strength, int):
            raise ImportRefused("A level in the file is not valid.")
        if previous is None:
            if level.get("change_kind") != "start" or minutes > activity.FIRST_LEVEL_MINUTES \
                    or strength > activity.FIRST_LEVEL_STRENGTH:  # fmt: skip
                raise ImportRefused("The first level in the file is above the starting cap.")
        else:
            d_min, d_str = minutes - previous["minutes"], strength - previous["strength_days"]
            if level.get("change_kind") == "increase" and not (
                0 <= d_min <= activity.STEP_MINUTES and 0 <= d_str <= 1 and (d_min or d_str)
            ):
                raise ImportRefused("A level in the file jumps further than one small step.")
            if minutes > ceiling.minutes or strength > ceiling.days:
                raise ImportRefused("A level in the file is above the public guidance ceiling.")
        previous = level


def _order(conn: sqlite3.Connection) -> list[str]:
    """Tables in foreign-key order, parents first."""
    deps = {t: {r["table"] for r in conn.execute(f"PRAGMA foreign_key_list({t})") if r["table"] != t} & repo.TABLES
            for t in sorted(repo.TABLES)}  # fmt: skip
    out: list[str] = []
    while deps:
        ready = sorted(t for t, d in deps.items() if d <= set(out))
        if not ready:  # a cycle: keep the rest in name order (deferred foreign keys cover it)
            ready = sorted(deps)
        for t in ready:
            out.append(t)
            del deps[t]
    return out


def _is_empty(conn: sqlite3.Connection) -> bool:
    return all(conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] == 0 for t in repo.TABLES)  # noqa: S608


def import_data(conn: sqlite3.Connection, data: Any, *, now_utc: int) -> int:
    """Restore an export into an empty database. Returns the number of rows written. All or nothing."""
    tables = _validate(conn, data)
    _check_plan_content(tables, now_utc)
    if not _is_empty(conn):
        raise ImportRefused("The database is not empty; import into a fresh database.")
    written = 0
    try:
        with write_tx(conn):
            conn.execute("PRAGMA defer_foreign_keys=ON")
            for name in _order(conn):
                rows = tables.get(name, [])
                for row in rows:
                    values = dict(row)
                    if name == "proposals":  # a proposal starts open; its recorded decision is applied below
                        values.update(status="proposed", decided_utc=None)
                    repo.insert_row(conn, name, values)
                    written += 1
                if name == "proposals":
                    for row in rows:
                        if row.get("status") != "proposed":
                            conn.execute("UPDATE proposals SET status=?, decided_utc=? WHERE id=?",
                                         (row["status"], row.get("decided_utc"), row["id"]))  # fmt: skip
            if conn.execute("PRAGMA foreign_key_check").fetchall():
                raise ImportRefused("The export breaks a link between rows.")
    except sqlite3.IntegrityError as exc:
        raise ImportRefused(f"The export breaks a database rule: {exc}") from exc
    return written


# --------------------------------------------------------------------------- markdown


def _line(*parts: object) -> str:
    return " ".join(str(p).replace("\n", " ") for p in parts if p not in (None, ""))


def export_markdown(conn: sqlite3.Connection, dest: str | Path, *, now_utc: int) -> Path:
    """A readable copy of what the person recorded, in their own words (labs exactly as printed)."""
    sections: list[tuple[str, str, Any]] = [
        ("Symptoms", "symptom_log", lambda r: _line(r["symptom_as_stated"], r["body_site_as_stated"], r["severity"] if r["severity"] is not None else "", r["notes"])),  # noqa: E501
        ("Meals", "diet_log", lambda r: _line(r["eaten_local"], r["meal_text"])),
        ("Activity", "activity_log", lambda r: _line(r["start_local"], r["activity_as_stated"], r["duration_min"])),
        ("Sleep", "sleep_log", lambda r: _line(r["night_of"], r["bed_local"], r["wake_local"], r["quality"], r["notes"])),  # noqa: E501
        ("Mood", "mood_log", lambda r: _line(r["logged_local"], r["mood_as_stated"])),
        ("Measurements", "measurements", lambda r: _line(r["measured_local"], r["kind"], r["value_as_stated"], r["unit_as_stated"])),  # noqa: E501
        ("Lab results (as printed)", "lab_results", lambda r: _line(r["analyte_as_printed"], r["value_as_printed"], r["unit_as_printed"], r["range_as_printed"], r["flag_as_printed"])),  # noqa: E501
        ("Medicines (as stated)", "medications", lambda r: _line(r["name_as_stated"], r["dose_as_stated"], r["schedule_as_stated"])),  # noqa: E501
        ("Conditions (as stated)", "conditions", lambda r: _line(r["name_as_stated"], r["since_text"])),
        ("Goals", "goals", lambda r: _line(r["statement"])),
        ("Questions for my clinician", "clinician_questions", lambda r: _line(r["question"])),
    ]  # fmt: skip
    out = ["# Health logbook export", "", repo.EXPORT_NOTICE, ""]
    for title, table, fmt in sections:
        rows = repo.list_rows(conn, table)
        if rows:
            out += [f"## {title}", "", *[f"- {fmt(r)}" for r in rows], ""]
    target = Path(dest)
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        info = None
    if info is not None and (stat.S_ISLNK(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise ExportError(f"{target} is a symlink or a directory")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("\n".join(out) + "\n")
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target
