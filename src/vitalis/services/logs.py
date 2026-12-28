"""Manual quick-log entries: the person typed them, so they are written directly (origin 'user') with a user audit row.

The safety gate still runs on the free text typed (a red-flag phrase shows the emergency card, an eating-disorder
phrase sets the caution); the entry is saved either way because it is the person's own record. Health values are
stored as typed. The only conversions are exact and lossless: a plain integer into a 0-10 or 1-5 rating column, a
`138/88` pair into systolic and diastolic, a plain number (with an optional comparator) into `value_num`, and an
exact `NN min` / `N h` into minutes. Anything else stays text. Nothing is interpreted, flagged or compared.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from vitalis.db import repo, sticky
from vitalis.db.connection import write_tx
from vitalis.plans import context as plan_context
from vitalis.plans import gates as plan_gates
from vitalis.safety import events as safety_events
from vitalis.safety import run_gate
from vitalis.safety.copy import Card
from vitalis.services import profile as svc_profile

__all__ = [
    "LogResult",
    "add_condition",
    "add_diet_note",
    "add_goal",
    "add_medication",
    "log_activity",
    "log_lab_result",
    "log_meal",
    "log_measurement",
    "log_mood",
    "log_sleep",
    "log_symptom",
    "parse_clock",
    "parse_duration_min",
    "parse_scale",
    "parse_value",
]

_COMPARATORS = ("<=", ">=", "<", ">", "=")
_UNITS = {"m": 1, "min": 1, "mins": 1, "minute": 1, "minutes": 1, "h": 60, "hr": 60, "hrs": 60, "hour": 60, "hours": 60}
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_LOCAL = re.compile(r"\d{4}-\d{2}-\d{2}T([01]\d|2[0-3]):[0-5]\d")


@dataclass(frozen=True)
class LogResult:
    row_id: int
    cards: tuple[Card, ...] = ()


# --------------------------------------------------------------------------- exact, lossless conversions


def parse_scale(text: str | None, low: int, high: int) -> int | None:
    """`6`, `6/10` -> 6 when inside [low, high] (and the denominator, if given, is `high`). Else None."""
    if text is None:
        return None
    m = re.fullmatch(r"\s*(\d{1,2})\s*(?:/\s*(\d{1,2}))?\s*", text)
    if m is None or (m.group(2) is not None and int(m.group(2)) != high):
        return None
    value = int(m.group(1))
    return value if low <= value <= high else None


def parse_duration_min(text: str | None) -> int | None:
    """`30 minutes`, `1h 30m`, `2 hours` -> minutes (1 to 1440). Anything with another word in it is None."""
    if not text:
        return None
    rest = re.sub(r"(\d+(?:\.\d+)?)\s*([a-z]+)", "", text.lower())
    pairs = re.findall(r"(\d+(?:\.\d+)?)\s*([a-z]+)", text.lower())
    if not pairs or rest.strip(" ,and") or any(u not in _UNITS for _, u in pairs):
        return None
    minutes = round(sum(float(n) * _UNITS[u] for n, u in pairs))
    return minutes if 1 <= minutes <= 1440 else None


def parse_clock(text: str | None) -> str | None:
    """`9am`, `11:30pm`, `23:10` -> `HH:MM`. A bare hour with no am/pm and no minutes is ambiguous: None."""
    if not text:
        return None
    m = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*", text.lower())
    if m is None:
        return None
    hour, minute, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if minute > 59 or (ampm is None and m.group(2) is None):
        return None
    if ampm is not None:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if ampm == "pm" else 0)
    elif hour > 23:
        return None
    return f"{hour:02d}:{minute:02d}"


def parse_value(text: str | None) -> tuple[float | None, str | None]:
    """`<100` -> (100.0, '<'); `34` -> (34.0, None). Display and charts only: never a flag, never a conversion."""
    if text is None:
        return None, None
    m = re.fullmatch(r"\s*(<=|>=|<|>|=)?\s*(-?\d+(?:\.\d+)?)\s*", text)
    if m is None:
        return None, None
    return float(m.group(2)), m.group(1)


# --------------------------------------------------------------------------- the write path


_ED_TABLES = frozenset({"conditions", "goals", "diet_notes"})
"""Where a stated eating-disorder history sets the sticky flag. Meal and activity logs keep the plain ED detector."""
_SYMPTOM_VERSION = 1


def _structured_events(conn: sqlite3.Connection, table: str, gate_text: str, now_utc: int) -> None:
    """Hashed, text-free markers the plan engine reads: the ED history, and a pain/chest/dizzy mention in any channel
    other than the symptom log (that has its own table). The caller owns the transaction."""
    if table in _ED_TABLES and plan_gates.text_gate_hits(gate_text) & {"gate.ed"}:
        sticky.mark_ed(conn, now_utc)
    if table != "symptom_log" and plan_context.symptom_text_hit(gate_text):
        repo.record_safety_event(
            conn,
            safety_events.make_event("red_flag", "sx.mention", _SYMPTOM_VERSION, "pre", None, "freeze_progression",
                                     gate_text),
            now_utc,
        )  # fmt: skip


def _write(
    conn: sqlite3.Connection,
    now_utc: int,
    table: str,
    values: Mapping[str, Any],
    *,
    gate_text: str,
    audit: Mapping[str, Any],
    children: Sequence[tuple[str, Mapping[str, Any]]] = (),
) -> LogResult:
    gate = run_gate(gate_text, svc_profile.gate_context(conn, now_utc)) if gate_text.strip() else None
    with write_tx(conn):
        row_id = repo.insert_row(conn, table, {**values, "origin": "user"}, now_utc=now_utc)
        for child_table, child in children:
            repo.insert_row(conn, child_table, {**child, "diet_log_id": row_id})
        repo.write_audit(conn, now_utc, table_name=table, row_id=row_id, action="insert", actor="user", diff=audit)
        if gate is not None:
            svc_profile.apply_gate_state(conn, gate, now_utc)
        if gate_text.strip():
            _structured_events(conn, table, gate_text, now_utc)
        if table == "measurements" and values.get("kind") == "bp" and _bp_crisis(values):
            repo.record_safety_event(
                conn,
                safety_events.make_event("red_flag", "sx.bp", _SYMPTOM_VERSION, "pre", None, "freeze_progression",
                                         str(values.get("value_as_stated"))),
                now_utc,
            )  # fmt: skip
    return LogResult(row_id, gate.cards if gate is not None else ())


def _bp_crisis(values: Mapping[str, Any]) -> bool:
    high_s, high_d = plan_context.BP_CRISIS
    sys_, dia = values.get("systolic"), values.get("diastolic")
    return (isinstance(sys_, int) and sys_ >= high_s) or (isinstance(dia, int) and dia >= high_d)


def _joined(*parts: object) -> str:
    return " ".join(str(p) for p in parts if isinstance(p, str) and p.strip())


def _rating(value: int | None, low: int, high: int, name: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be a whole number from {low} to {high}")
    return value


def _local(value: str | None, name: str) -> str | None:
    if value is not None and not _LOCAL.fullmatch(value):
        raise ValueError(f"{name} must look like 2027-01-04T07:30")
    return value


def log_symptom(
    conn: sqlite3.Connection, now_utc: int, tz: str, *, symptom_as_stated: str, body_site_as_stated: str | None = None,
    severity: int | None = None, onset_local: str | None = None, duration_text: str | None = None,
    notes: str | None = None, text: str | None = None,
) -> LogResult:  # fmt: skip
    if not symptom_as_stated.strip():
        raise ValueError("a symptom needs words")
    values = {
        "symptom_as_stated": symptom_as_stated, "body_site_as_stated": body_site_as_stated,
        "severity": _rating(severity, 0, 10, "severity"), "onset_local": _local(onset_local, "onset_local"),
        "onset_precision": "exact" if onset_local else None, "duration_text": duration_text, "notes": notes,
        "original_text": text or symptom_as_stated, "tz": tz,
    }  # fmt: skip
    return _write(conn, now_utc, "symptom_log", values, gate_text=_joined(symptom_as_stated, notes, text),
                  audit={"kind": "symptom"})  # fmt: skip


def log_meal(
    conn: sqlite3.Connection, now_utc: int, tz: str, *, meal_text: str, items: Iterable[str] = (),
    portions: Sequence[str | None] = (), eaten_local: str | None = None, meal_slot: str | None = None,
    text: str | None = None,
) -> LogResult:  # fmt: skip
    if not meal_text.strip():
        raise ValueError("a meal needs words")
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    when = eaten_local or datetime.fromtimestamp(now_utc, UTC).astimezone(ZoneInfo(tz)).strftime("%Y-%m-%dT%H:%M")
    values = {"meal_text": meal_text, "eaten_local": _local(when, "eaten_local"), "meal_slot": meal_slot,
              "original_text": text or meal_text, "tz": tz}  # fmt: skip
    kids = [("diet_items", {"item_as_stated": it, "portion_as_stated": portions[i] if i < len(portions) else None})
            for i, it in enumerate(items)]  # fmt: skip
    return _write(conn, now_utc, "diet_log", values, gate_text=_joined(meal_text, text), audit={"kind": "meal"},
                  children=kids)  # fmt: skip


def log_activity(
    conn: sqlite3.Connection, now_utc: int, tz: str, *, activity_as_stated: str, duration_min: int | None = None,
    start_local: str | None = None, effort_as_stated: str | None = None, notes: str | None = None,
    text: str | None = None,
) -> LogResult:  # fmt: skip
    if not activity_as_stated.strip():
        raise ValueError("an activity needs words")
    values = {
        "activity_as_stated": activity_as_stated, "start_local": _local(start_local, "start_local"),
        "duration_min": _rating(duration_min, 1, 1440, "duration_min"), "effort_as_stated": effort_as_stated,
        "notes": notes, "original_text": text or activity_as_stated, "tz": tz,
    }  # fmt: skip
    return _write(conn, now_utc, "activity_log", values, gate_text=_joined(activity_as_stated, notes, text),
                  audit={"kind": "activity"})  # fmt: skip


def set_activity_minutes(conn: sqlite3.Connection, now_utc: int, row_id: int, minutes: int | None) -> None:
    """Put right how long one activity took. Only the minutes change; the words as first said stay. No safety text is
    read or written here, so there is nothing for the gate to look at."""
    if minutes is None:
        raise ValueError("minutes are needed")
    value = _rating(minutes, 1, 1440, "duration_min")
    with write_tx(conn):
        row = conn.execute(
            "SELECT duration_min FROM activity_log WHERE id=? AND deleted_utc IS NULL", (row_id,)
        ).fetchone()
        if row is None:
            raise ValueError("That activity is not in the log.")
        repo.update_row(conn, "activity_log", row_id, {"duration_min": value}, now_utc=now_utc)
        repo.write_audit(conn, now_utc, table_name="activity_log", row_id=row_id, action="update", actor="user",
                         diff={"duration_min": [row[0], value]})  # fmt: skip


def log_sleep(
    conn: sqlite3.Connection, now_utc: int, tz: str, *, night_of: str, bed_local: str | None = None,
    wake_local: str | None = None, quality: int | None = None, awakenings_text: str | None = None,
    notes: str | None = None, text: str | None = None,
) -> LogResult:  # fmt: skip
    if not _DATE.fullmatch(night_of):
        raise ValueError("night_of must look like 2027-01-03")
    values = {
        "night_of": night_of, "bed_local": bed_local, "wake_local": wake_local,
        "quality": _rating(quality, 1, 5, "quality"), "awakenings_text": awakenings_text, "notes": notes,
        "original_text": text or f"Sleep, night of {night_of}", "tz": tz,
    }  # fmt: skip
    return _write(conn, now_utc, "sleep_log", values, gate_text=_joined(awakenings_text, notes, text),
                  audit={"kind": "sleep"})  # fmt: skip


def log_mood(
    conn: sqlite3.Connection, now_utc: int, tz: str, *, mood_as_stated: str, rating: int | None = None,
    logged_local: str | None = None, notes: str | None = None, text: str | None = None,
) -> LogResult:  # fmt: skip
    if not mood_as_stated.strip():
        raise ValueError("a mood needs words")
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    when = logged_local or datetime.fromtimestamp(now_utc, UTC).astimezone(ZoneInfo(tz)).strftime("%Y-%m-%dT%H:%M")
    values = {"mood_as_stated": mood_as_stated, "rating": _rating(rating, 1, 5, "rating"),
              "logged_local": _local(when, "logged_local"), "notes": notes, "original_text": text or mood_as_stated,
              "tz": tz}  # fmt: skip
    return _write(conn, now_utc, "mood_log", values, gate_text=_joined(mood_as_stated, notes, text),
                  audit={"kind": "mood"})  # fmt: skip


def log_measurement(
    conn: sqlite3.Connection, now_utc: int, tz: str, *, kind: str, value_as_stated: str,
    unit_as_stated: str | None = None, measured_local: str | None = None, context_as_stated: str | None = None,
    text: str | None = None,
) -> LogResult:  # fmt: skip
    if kind not in ("bp", "heart_rate", "temperature", "glucose", "weight", "spo2", "other"):
        raise ValueError(f"unknown measurement kind {kind!r}")
    if not value_as_stated.strip():
        raise ValueError("a measurement needs a value")
    if kind == "weight":
        profile = repo.get_profile(conn)
        if profile is None or not profile["weight_logging"] or (profile["ed_caution_until_utc"] or 0) > now_utc:
            raise ValueError("weight logging is off")
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    when = measured_local or datetime.fromtimestamp(now_utc, UTC).astimezone(ZoneInfo(tz)).strftime("%Y-%m-%dT%H:%M")
    systolic = diastolic = None
    bp = re.fullmatch(r"\s*(\d{2,3})\s*/\s*(\d{2,3})\s*", value_as_stated) if kind == "bp" else None
    if bp:
        systolic, diastolic = int(bp.group(1)), int(bp.group(2))
    number, _cmp = parse_value(value_as_stated)
    values = {
        "kind": kind, "value_as_stated": value_as_stated, "systolic": systolic, "diastolic": diastolic,
        "value_num": number, "unit_as_stated": unit_as_stated, "measured_local": _local(when, "measured_local"),
        "context_as_stated": context_as_stated, "original_text": text or value_as_stated, "tz": tz,
    }  # fmt: skip
    return _write(conn, now_utc, "measurements", values, gate_text=_joined(context_as_stated, text),
                  audit={"kind": kind})  # fmt: skip


def log_lab_result(
    conn: sqlite3.Connection, now_utc: int, tz: str, *, analyte_as_printed: str, value_as_printed: str,
    unit_as_printed: str | None = None, range_as_printed: str | None = None, flag_as_printed: str | None = None,
    collected_date: str | None = None, lab_name_as_printed: str | None = None, text: str | None = None,
) -> LogResult:  # fmt: skip
    """A lab line exactly as printed: the strings are stored untouched (no trim, no case change, no unit change)."""
    if not analyte_as_printed.strip() or not value_as_printed.strip():
        raise ValueError("a lab result needs an analyte and a value")
    number, comparator = parse_value(value_as_printed)
    values = {
        "analyte_as_printed": analyte_as_printed, "value_as_printed": value_as_printed, "value_num": number,
        "comparator": comparator, "unit_as_printed": unit_as_printed, "range_as_printed": range_as_printed,
        "flag_as_printed": flag_as_printed, "collected_date": collected_date,
        "lab_name_as_printed": lab_name_as_printed,
        "original_text": text or _joined(analyte_as_printed, value_as_printed, unit_as_printed), "tz": tz,
    }  # fmt: skip
    return _write(conn, now_utc, "lab_results", values, gate_text="", audit={"kind": "lab"})


def add_medication(
    conn: sqlite3.Connection, now_utc: int, tz: str, *, name_as_stated: str, kind: str, dose_as_stated: str | None = None,  # noqa: E501
    schedule_as_stated: str | None = None, purpose_as_stated: str | None = None, text: str | None = None,
) -> LogResult:  # fmt: skip
    if kind not in ("prescription", "otc", "supplement") or not name_as_stated.strip():
        raise ValueError("a medicine needs a name and a kind (prescription, otc or supplement)")
    values = {"name_as_stated": name_as_stated, "kind": kind, "dose_as_stated": dose_as_stated,
              "schedule_as_stated": schedule_as_stated, "purpose_as_stated": purpose_as_stated,
              "original_text": text or name_as_stated, "tz": tz}  # fmt: skip
    return _write(conn, now_utc, "medications", values, gate_text="", audit={"kind": kind})


def add_condition(
    conn: sqlite3.Connection, now_utc: int, tz: str, *, name_as_stated: str, told_by_clinician: str | None = None,
    since_text: str | None = None, status: str = "active", text: str | None = None,
) -> LogResult:  # fmt: skip
    if not name_as_stated.strip() or status not in ("active", "past", "unsure"):
        raise ValueError("a condition needs words and a status of active, past or unsure")
    if told_by_clinician not in (None, "yes", "no", "unsure"):
        raise ValueError("told_by_clinician is yes, no or unsure")
    values = {"name_as_stated": name_as_stated, "told_by_clinician": told_by_clinician, "since_text": since_text,
              "status": status, "original_text": text or name_as_stated, "tz": tz}  # fmt: skip
    return _write(conn, now_utc, "conditions", values, gate_text=_joined(name_as_stated),
                  audit={"kind": "condition"})  # fmt: skip


def add_goal(conn: sqlite3.Connection, now_utc: int, tz: str, *, statement: str, why: str | None = None) -> LogResult:
    if not statement.strip() or len(statement) > 300:
        raise ValueError("a goal is 1 to 300 characters")
    values = {"statement": statement, "why": why, "original_text": statement, "tz": tz}
    return _write(conn, now_utc, "goals", values, gate_text=_joined(statement, why), audit={"kind": "goal"})


def add_diet_note(conn: sqlite3.Connection, now_utc: int, tz: str, *, kind: str, body: str) -> LogResult:
    if kind not in ("note", "preference", "restriction_as_stated", "allergy_as_stated") or not body.strip():
        raise ValueError("a diet note needs a kind and words")
    if len(body) > 2000:
        raise ValueError("a diet note is at most 2000 characters")
    values = {"kind": kind, "body": body, "original_text": body, "tz": tz}
    return _write(conn, now_utc, "diet_notes", values, gate_text=body, audit={"kind": kind})
