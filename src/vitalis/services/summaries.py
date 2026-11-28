"""Weekly summary: code-computed counts, phrased by the model only if every check passes, else a code template.

`weekly_facts` counts rows (it never judges or compares). `Tasks.weekly_summary` lets the model phrase those facts;
its validators reject an invented number, a term that is not in the facts, a judgement word or any lint hit, and the
result then falls back to the deterministic template (`fixed.WEEKLY_TEMPLATE_HEADING` plus one line per fact). The
summary is shown, never stored as a record, and this module writes nothing but safety events.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from vitalis.db import repo
from vitalis.db.connection import write_tx
from vitalis.llm.tasks import Tasks
from vitalis.safety.copy import Card
from vitalis.services import profile as svc_profile

__all__ = ["SummaryOutcome", "weekly_facts", "weekly_summary"]


@dataclass(frozen=True)
class SummaryOutcome:
    text: str
    used_template: bool
    status: str
    facts: Mapping[str, Any]
    prompts: tuple[str, ...] = ()
    cards: tuple[Card, ...] = ()


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def weekly_facts(conn: sqlite3.Connection, *, week_start: str) -> dict[str, Any]:
    """Counts for the Monday-to-Sunday week starting `week_start` (YYYY-MM-DD). Counts only."""
    start = date.fromisoformat(week_start)
    lo = int(datetime.combine(start, datetime.min.time(), tzinfo=UTC).timestamp())
    hi = lo + 7 * 86400
    days = {(start + timedelta(days=i)).isoformat() for i in range(7)}

    def created(table: str) -> int:
        sql = f"SELECT count(*) FROM {table} WHERE deleted_utc IS NULL AND created_utc>=? AND created_utc<?"  # noqa: S608
        return int(conn.execute(sql, (lo, hi)).fetchone()[0])

    meals = sum(
        1 for r in conn.execute("SELECT eaten_local FROM diet_log WHERE deleted_utc IS NULL") if r[0][:10] in days
    )
    nights = sum(1 for r in conn.execute("SELECT night_of FROM sleep_log WHERE deleted_utc IS NULL") if r[0] in days)
    sessions = minutes = 0
    for r in conn.execute("SELECT start_local, created_utc, duration_min FROM activity_log WHERE deleted_utc IS NULL"):
        day = (
            r["start_local"][:10]
            if r["start_local"]
            else datetime.fromtimestamp(r["created_utc"], UTC).date().isoformat()
        )
        if day in days:
            sessions += 1
            minutes += r["duration_min"] if isinstance(r["duration_min"], int) else 0
    return {
        "week_start": week_start, "week_end": (start + timedelta(days=6)).isoformat(),
        "symptom_entries_logged": created("symptom_log"), "meals_logged": meals,
        "activity_sessions_logged": sessions, "activity_minutes_logged": minutes, "sleep_nights_logged": nights,
        "measurements_logged": created("measurements"), "lab_results_added": created("lab_results"),
    }  # fmt: skip


def weekly_summary(
    conn: sqlite3.Connection, *, tasks: Tasks, now_utc: int, week_start: str | None = None
) -> SummaryOutcome:
    week = week_start or _monday(datetime.fromtimestamp(now_utc, UTC).date()).isoformat()
    facts = weekly_facts(conn, week_start=week)
    result = tasks.weekly_summary(facts, gate_ctx=svc_profile.gate_context(conn, now_utc))
    if result.events:
        with write_tx(conn):
            for event in result.events:
                repo.record_safety_event(conn, event, now_utc)
    data = result.data
    return SummaryOutcome(
        text=str(data["summary"]), used_template=bool(data.get("used_template", True)), status=result.status,
        facts=facts, prompts=tuple(data.get("prompts", ())), cards=result.cards,
    )  # fmt: skip
