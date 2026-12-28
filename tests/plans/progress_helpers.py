# ruff: noqa: E501
"""Builders for the progress view tests (phase H16)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from adapt_helpers import TODAY

from vitalis.plans import progress

MONDAY = TODAY - timedelta(days=TODAY.weekday())


def week(ago: int = 0, **kw: Any) -> progress.WeekCounts:
    base: dict[str, Any] = {
        "planned_minutes": None, "logged_minutes": 0, "activity_days": 0, "sleep_nights": 0, "energy_entries": 0,
        "symptom_entries": 0, "items_total": 0, "items_ticked": 0, "items_skipped": 0, "sessions_planned": 0,
        "sessions_done": 0, "has_snapshot": False,
    }  # fmt: skip
    return progress.WeekCounts(week_start=MONDAY - timedelta(days=7 * ago), **(base | kw))


def inputs(*weeks: progress.WeekCounts, adaptations: tuple[progress.AdaptationEvent, ...] = (), labs: tuple[progress.LabRow, ...] = (), show_plan: bool = True) -> progress.ProgressInputs:
    return progress.ProgressInputs(today=TODAY, weeks=tuple(weeks), adaptations=adaptations, labs=labs, show_plan=show_plan)


def event(ago: int, adaptation: str, code: str) -> progress.AdaptationEvent:
    return progress.AdaptationEvent(TODAY - timedelta(days=ago), adaptation, code)


def lab(name: str = "Ferritin", value: str = "12", unit: str | None = "ug/L", rng: str | None = "15 - 150", when: date | None = None) -> progress.LabRow:
    return progress.LabRow(name, value, unit, rng, (when or TODAY).isoformat())


def busy() -> progress.ProgressInputs:
    return inputs(
        week(3, planned_minutes=60, logged_minutes=45, activity_days=3, sleep_nights=5, energy_entries=2, symptom_entries=0, items_total=6, items_ticked=4, items_skipped=1, sessions_planned=4, sessions_done=3, has_snapshot=True),
        week(2, planned_minutes=60, logged_minutes=30, activity_days=2, sleep_nights=6, energy_entries=3, symptom_entries=1, items_total=6, items_ticked=2, items_skipped=2, sessions_planned=4, sessions_done=2, has_snapshot=True),
        week(1, planned_minutes=50, logged_minutes=50, activity_days=3, sleep_nights=7, energy_entries=4, symptom_entries=2, items_total=6, items_ticked=5, items_skipped=0, sessions_planned=3, sessions_done=3, has_snapshot=True),
        week(0, planned_minutes=50, logged_minutes=20, activity_days=1, sleep_nights=2, energy_entries=1, symptom_entries=0),
        adaptations=(event(10, "hold", "low_energy"), event(3, "reduce_offered", "poor_sleep"), event(1, "frozen", "symptom_recent")),
        labs=(lab(), lab("Vitamin D", "48", "nmol/L", "50 - 125", TODAY - timedelta(days=30))),
    )
