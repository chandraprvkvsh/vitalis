"""Read-only queries for display. Nothing here writes. Text is returned exactly as stored (the templates escape it)."""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from vitalis.db import repo

__all__ = [
    "appointments",
    "clinician_questions",
    "count_by_day",
    "profile_lists",
    "recent_entries",
    "reminders",
    "safety_event_counts",
    "trend_series",
    "upcoming_reminders",
]

ENTRY_TABLES = {
    "symptoms": ("symptom_log", "created_utc DESC, id DESC"),
    "meals": ("diet_log", "created_utc DESC, id DESC"),
    "activities": ("activity_log", "created_utc DESC, id DESC"),
    "sleep": ("sleep_log", "night_of DESC, id DESC"),
    "moods": ("mood_log", "created_utc DESC, id DESC"),
    "measurements": ("measurements", "created_utc DESC, id DESC"),
    "labs": ("lab_results", "created_utc DESC, id DESC"),
}


def _rows(db: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    return list(db.execute(sql, params).fetchall())


def recent_entries(db: sqlite3.Connection, limit: int = 8) -> dict[str, list[sqlite3.Row]]:
    out: dict[str, list[sqlite3.Row]] = {}
    for key, (table, order) in ENTRY_TABLES.items():
        out[key] = _rows(db, f"SELECT * FROM {table} WHERE deleted_utc IS NULL ORDER BY {order} LIMIT ?", (limit,))  # noqa: S608
    return out


def profile_lists(db: sqlite3.Connection) -> dict[str, Any]:
    def live(table: str) -> list[sqlite3.Row]:
        return _rows(db, f"SELECT * FROM {table} WHERE deleted_utc IS NULL ORDER BY id")  # noqa: S608

    notes = live("diet_notes")
    return {
        "profile": repo.get_profile(db),
        "goals": live("goals"),
        "issues": live("issues"),
        "conditions": live("conditions"),
        "medications": live("medications"),
        "allergies": [n for n in notes if n["kind"] == "allergy_as_stated"],
        "preferences": [n for n in notes if n["kind"] == "preference"],
        "diet_notes": [n for n in notes if n["kind"] in ("note", "restriction_as_stated")],
        "extras": repo.get_activity_extras(db),
    }


def reminders(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return _rows(db, "SELECT * FROM reminders WHERE class='explicit' OR class='soft' ORDER BY active DESC, id DESC")


def upcoming_reminders(db: sqlite3.Connection, local_now: datetime, limit: int = 3) -> list[sqlite3.Row]:
    stamp = local_now.strftime("%Y-%m-%dT%H:%M")
    return _rows(
        db,
        "SELECT * FROM reminders WHERE active=1 AND (fire_local >= ? OR recurrence_id IS NOT NULL)"
        " ORDER BY COALESCE(fire_local, '9999') LIMIT ?",
        (stamp, limit),
    )


def appointments(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return _rows(db, "SELECT * FROM appointments ORDER BY start_utc")


def clinician_questions(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return _rows(db, "SELECT * FROM clinician_questions WHERE status IN ('open','asked') ORDER BY id")


def safety_event_counts(db: sqlite3.Connection) -> list[tuple[str, int]]:
    """Counts per detector. Event rows hold hashes only, never text."""
    rows = _rows(db, "SELECT detector, count(*) AS n FROM safety_events GROUP BY detector ORDER BY detector")
    return [(str(r["detector"]), int(r["n"])) for r in rows]


def count_by_day(db: sqlite3.Connection, days: int, now: datetime) -> list[tuple[str, int]]:
    """Counts of entries logged per kind in the last `days` days (counts only)."""
    since = int((now - timedelta(days=days)).timestamp())
    out: list[tuple[str, int]] = []
    for label, table in (
        ("Symptom entries", "symptom_log"),
        ("Meals", "diet_log"),
        ("Activity entries", "activity_log"),
        ("Sleep nights", "sleep_log"),
        ("Mood entries", "mood_log"),
        ("Measurements", "measurements"),
        ("Lab results added", "lab_results"),
    ):
        n = db.execute(
            f"SELECT count(*) FROM {table} WHERE deleted_utc IS NULL AND created_utc>=?",  # noqa: S608
            (since,),
        ).fetchone()[0]
        out.append((label, int(n)))
    return out


BODY_MEASURE = re.compile(
    r"\b(weigh\w*|weight|waist\w*|hips?|bmi|body[ _-]?(?:fat|mass|weight|composition|measure\w*)|bodyfat|"
    r"muscle|lean mass|girth|circumference|skinfold|thigh|chest size|neck size|kg|kgs|lbs?|stone|st|"
    r"kg/m2|kg/m\u00b2|pounds?|kilos?)\b|%\s*fat|fat\s*%",
    re.IGNORECASE,
)
"""Weight and body measurements are never drawn as a chart or a trend line: a line through a body measurement invites
judgement the app does not make, and for people at risk of an eating disorder it is harmful. A table is
shown instead."""


def _is_body_measurement(kind: str, *texts: str | None) -> bool:
    if kind == "weight":
        return True
    return kind == "other" and any(t and BODY_MEASURE.search(t) for t in texts)


def trend_series(db: sqlite3.Connection) -> list[dict[str, Any]]:
    """Numeric series grouped by (name, exact unit text). Different units are never merged. Each series says whether
    it is `table_only`: labs, weight and body measurements (waist, BMI, body fat, hips) get a table, never a chart."""
    series: dict[tuple[str, str, str], list[tuple[str, float]]] = defaultdict(list)
    table_only: set[tuple[str, str, str]] = set()

    day = _utc_day

    for r in _rows(
        db,
        "SELECT symptom_as_stated, severity, created_utc FROM symptom_log"
        " WHERE deleted_utc IS NULL AND severity IS NOT NULL ORDER BY created_utc, id",
    ):
        series[("Symptom: " + r["symptom_as_stated"].strip().lower(), "severity 0 to 10 as you rated it", "")].append(
            (day(r["created_utc"]), float(r["severity"]))
        )
    for r in _rows(
        db,
        "SELECT night_of, quality FROM sleep_log WHERE deleted_utc IS NULL AND quality IS NOT NULL"
        " ORDER BY night_of, id",
    ):
        series[("Sleep rating", "1 to 5 as you rated it", "")].append((r["night_of"], float(r["quality"])))
    for r in _rows(
        db,
        "SELECT activity_as_stated, duration_min, created_utc, start_local FROM activity_log"
        " WHERE deleted_utc IS NULL AND duration_min IS NOT NULL ORDER BY created_utc, id",
    ):
        when = (r["start_local"] or "")[:10] or day(r["created_utc"])
        series[("Activity minutes", "minutes as you entered them", "")].append((when, float(r["duration_min"])))
    for r in _rows(
        db,
        "SELECT analyte_as_printed, unit_as_printed, value_num, collected_date, created_utc, range_as_printed"
        " FROM lab_results WHERE deleted_utc IS NULL AND value_num IS NOT NULL ORDER BY created_utc, id",
    ):
        key = (
            "Lab: " + r["analyte_as_printed"].strip(),
            r["unit_as_printed"] or "no unit printed",
            r["range_as_printed"] or "",
        )
        table_only.add(key)
        series[key].append((r["collected_date"] or day(r["created_utc"]), float(r["value_num"])))
    for r in _rows(
        db,
        "SELECT kind, unit_as_stated, value_num, measured_local, created_utc, value_as_stated, context_as_stated"
        " FROM measurements"
        " WHERE deleted_utc IS NULL AND value_num IS NOT NULL ORDER BY created_utc, id",
    ):
        key = ("Measurement: " + r["kind"], r["unit_as_stated"] or "no unit entered", "")
        if _is_body_measurement(r["kind"], r["unit_as_stated"], r["value_as_stated"], r["context_as_stated"]):
            table_only.add(key)
        series[key].append(((r["measured_local"] or "")[:10] or day(r["created_utc"]), float(r["value_num"])))
    out: list[dict[str, Any]] = []
    for key, points in series.items():
        name, unit, printed_range = key
        out.append(
            {
                "name": name, "unit": unit, "printed_range": printed_range, "points": points,
                "table_only": key in table_only,
            }
        )
    return out


def _utc_day(utc: int) -> str:
    from datetime import UTC

    return datetime.fromtimestamp(utc, UTC).strftime("%Y-%m-%d")
