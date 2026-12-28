"""Timeline export: everything the person logged, oldest first, as CSV or Markdown. Read-only.

Only stored text is written: medicines and conditions as stated, labs exactly as printed, no flags or comments of
ours, no interpretation. Soft-deleted rows are left out. Files are written 0600, atomically, never through a symlink.
CSV cells that a spreadsheet could read as a formula (leading `=`, `+`, `-`, `@`, tab or carriage return) get a
leading apostrophe, so an entry that starts with one of those characters is shown with the apostrophe in front.
"""

from __future__ import annotations

import csv
import io
import os
import sqlite3
import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from vitalis.db import repo
from vitalis.timeutil import zones

__all__ = [
    "FORMULA_LEADS",
    "TimelineExportError",
    "TimelineRow",
    "csv_cell",
    "export_timeline",
    "render_csv",
    "render_markdown",
    "timeline_rows",
]

FORMULA_LEADS = ("=", "+", "-", "@", "\t", "\r")
FORMATS = {"csv": "csv", "md": "md", "markdown": "md"}
HEADER = ("when", "type", "entry")


class TimelineExportError(Exception):
    """The file could not be written or the format is unknown."""


@dataclass(frozen=True)
class TimelineRow:
    when: str
    kind: str
    text: str
    row_id: int = 0


def _join(*parts: object) -> str:
    return " ".join(str(p) for p in parts if p not in (None, ""))


def _labelled(label: str, value: object) -> str:
    return "" if value in (None, "") else f"{label} {value}"


def _created_local(r: sqlite3.Row) -> str:
    """When the row was saved, in the zone it was saved in (used only when the entry has no date of its own)."""
    try:
        return zones.utc_to_local(datetime.fromtimestamp(r["created_utc"], UTC), r["tz"]).strftime("%Y-%m-%dT%H:%M")
    except (ValueError, KeyError, OSError):
        return datetime.fromtimestamp(r["created_utc"], UTC).strftime("%Y-%m-%dT%H:%M")


_Source = tuple[str, str, Callable[[sqlite3.Row], str], Callable[[sqlite3.Row], str]]

_SOURCES: tuple[_Source, ...] = (
    ("Symptom", "symptom_log", lambda r: r["onset_local"] or _created_local(r),
     lambda r: _join(r["symptom_as_stated"], r["body_site_as_stated"], _labelled("severity", r["severity"]),
                     r["duration_text"], r["notes"])),
    ("Meal", "diet_log", lambda r: r["eaten_local"], lambda r: _join(r["meal_text"])),
    ("Activity", "activity_log", lambda r: r["start_local"] or _created_local(r),
     lambda r: _join(r["activity_as_stated"], _labelled("minutes", r["duration_min"]),
                     r["effort_as_stated"], r["notes"])),
    ("Sleep", "sleep_log", lambda r: r["night_of"],
     lambda r: _join(_labelled("bed", r["bed_local"]), _labelled("wake", r["wake_local"]),
                     _labelled("quality", r["quality"]), r["awakenings_text"], r["notes"])),
    ("Mood", "mood_log", lambda r: r["logged_local"],
     lambda r: _join(r["mood_as_stated"], _labelled("rating", r["rating"]), r["notes"])),
    ("Measurement", "measurements", lambda r: r["measured_local"],
     lambda r: _join(r["kind"], r["value_as_stated"], r["unit_as_stated"], r["context_as_stated"])),
    ("Lab result", "lab_results", lambda r: r["collected_date"] or _created_local(r),
     lambda r: _join(r["analyte_as_printed"], r["value_as_printed"], r["unit_as_printed"], r["range_as_printed"],
                     r["flag_as_printed"])),
    ("Medicine", "medications", _created_local,
     lambda r: _join(r["name_as_stated"], r["dose_as_stated"], r["schedule_as_stated"])),
    ("Condition", "conditions", _created_local, lambda r: _join(r["name_as_stated"], r["since_text"])),
)  # fmt: skip


def timeline_rows(conn: sqlite3.Connection) -> list[TimelineRow]:
    """Every live entry, oldest first (ties by type, then id)."""
    rows: list[TimelineRow] = []
    for kind, table, when, text in _SOURCES:
        for r in repo.list_rows(conn, table):
            rows.append(TimelineRow(str(when(r)), kind, text(r), int(r["id"])))
    rows.sort(key=lambda t: (t.when, t.kind, t.row_id))
    return rows


def csv_cell(value: str) -> str:
    """Stop a spreadsheet from running a cell as a formula."""
    return "'" + value if value.startswith(FORMULA_LEADS) else value


def render_csv(rows: list[TimelineRow]) -> str:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(HEADER)
    for r in rows:
        writer.writerow([csv_cell(r.when), csv_cell(r.kind), csv_cell(r.text)])
    return buf.getvalue()


def render_markdown(rows: list[TimelineRow]) -> str:
    out = ["# Health timeline export", "", repo.EXPORT_NOTICE, ""]
    for r in rows:
        text = " ".join(r.text.split("\n"))
        out.append(f"- {r.when} | {r.kind} | {text}")
    return "\n".join(out) + "\n"


def render(conn: sqlite3.Connection, fmt: str) -> str:
    key = FORMATS.get(fmt.lower())
    if key is None:
        raise TimelineExportError(f"unknown format {fmt!r}; use csv or md")
    rows = timeline_rows(conn)
    return render_csv(rows) if key == "csv" else render_markdown(rows)


def export_timeline(conn: sqlite3.Connection, dest: str | Path, fmt: str, *, overwrite: bool = False) -> Path:
    """Write the timeline to `dest` (0600, atomic). Refuses a symlink, a directory, or an existing file unless asked."""
    text = render(conn, fmt)
    target = Path(dest)
    try:
        info: os.stat_result | None = os.lstat(target)
    except FileNotFoundError:
        info = None
    if info is not None and (stat.S_ISLNK(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise TimelineExportError(f"{target} is a symlink or a directory")
    if info is not None and not overwrite:
        raise TimelineExportError(f"{target} already exists (pass --overwrite to replace it)")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target
