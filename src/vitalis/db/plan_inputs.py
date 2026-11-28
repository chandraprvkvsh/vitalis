"""Bridge between the database and the plan engine (read-only reader plus helpers that save generated plans).

`read_activity_inputs` builds the `plans.activity.ActivityInputs` the generator expects from stored logs. It only
reads: no write, no model, no network. Anything the tables cannot say stays at the cautious default, never a guess:

| ActivityInputs field | Source | Left at default when |
|---|---|---|
| `symptoms` | `symptom_log`, last 14 days, all of the person's wording (red-flag scan) | none logged |
| `weeks` | last 4 complete weeks of `activity_log`; sessions planned and done from snapshots | no data that week |
| `strength_days_baseline` | median strength days per 7-day window over 21 days (keywords) | none (None) |
| `low_energy_days` | days in the last 14 with a tired/exhausted/drained wording in symptoms or mood text | none |
| `poor_sleep_nights` | `sleep_log` nights in the last 14 days with quality 1 or 2 | none |
| `state` | `activity_levels` history | no accepted level |
| `equipment`, `windows`, `available_days`, `shift_worker`, `injuries` | `settings` `activity_inputs` | never saved |

When no snapshot says how many sessions were planned, `WeekLog.planned` is 0, so the adherence rule cannot pass and
no step up is offered (fail closed).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from statistics import median_low
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from vitalis.db import plan_repo, repo
from vitalis.interfaces import Clock
from vitalis.plans import loader
from vitalis.plans.activity import ActivityInputs, ActivityPlan, PlanState, SymptomEntry, WeekLog
from vitalis.plans.daily import AcceptedItem, ActionEvent, DailyInputs, DailyView, EnergyEntry
from vitalis.plans.loader import Ruleset
from vitalis.plans.nutrition import NutritionPlan, SuggestionItem, monday_of
from vitalis.plans.sleep import SleepPlan
from vitalis.safety.normalize import tokenize

__all__ = [
    "read_activity_inputs",
    "read_daily_inputs",
    "read_plan_state",
    "save_activity_plan",
    "save_daily_plan",
    "save_nutrition_plan",
    "save_sleep_plan",
]

SYMPTOM_DAYS = 14
LOW_ENERGY_DAYS = 14
POOR_SLEEP_DAYS = 14
POOR_SLEEP_QUALITY = 2
STRENGTH_WEEKS = 3
WEEKS_BACK = 4

_STRENGTH_WORDS = frozenset(
    {
        "strength", "strengthening", "resistance", "weights", "weightlifting", "lifting", "dumbbell", "dumbbells",
        "kettlebell", "kettlebells", "pushups", "situps", "squats", "bodyweight", "calisthenics",
    }
)  # fmt: skip
_LOW_ENERGY_WORDS = frozenset(
    {"tired", "exhausted", "exhaustion", "fatigue", "fatigued", "drained", "lethargic", "lethargy", "wiped"}
)
_LOW_ENERGY_PAIRS = frozenset({("low", "energy"), ("no", "energy")})


def _row_day(created_utc: object, tz: object) -> date | None:
    if not isinstance(created_utc, int):
        return None
    try:
        zone = ZoneInfo(tz) if isinstance(tz, str) and tz else UTC
    except (ZoneInfoNotFoundError, ValueError, OSError):
        zone = UTC
    return datetime.fromtimestamp(created_utc, tz=zone).date()


def _date_text(value: object) -> date | None:
    if isinstance(value, str) and len(value) >= 10:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _joined(*parts: object) -> str:
    return " ".join(str(p) for p in dict.fromkeys(parts) if isinstance(p, str) and p.strip())


def _is_low_energy(text: str) -> bool:
    tokens = tokenize(text)
    if _LOW_ENERGY_WORDS & set(tokens):
        return True
    return any(pair in _LOW_ENERGY_PAIRS for pair in pairwise(tokens))


def _symptom_rows(conn: sqlite3.Connection, today: date) -> list[tuple[date, str]]:
    start = datetime.combine(today, datetime.min.time(), tzinfo=UTC)
    since = int((start - timedelta(days=SYMPTOM_DAYS + 2)).timestamp())
    rows = conn.execute(
        "SELECT symptom_as_stated, body_site_as_stated, notes, original_text, created_utc, tz FROM symptom_log"
        " WHERE deleted_utc IS NULL AND created_utc >= ? ORDER BY created_utc",
        (since,),
    ).fetchall()
    out: list[tuple[date, str]] = []
    for r in rows:
        day = _row_day(r["created_utc"], r["tz"])
        if day is not None and (today - day).days <= SYMPTOM_DAYS:  # a future-dated entry counts as recent
            text = _joined(r["symptom_as_stated"], r["body_site_as_stated"], r["notes"], r["original_text"])
            out.append((day, text))
    return out


def _mood_rows(conn: sqlite3.Connection, today: date) -> list[tuple[date, str]]:
    rows = conn.execute(
        "SELECT mood_as_stated, notes, original_text, logged_local, created_utc, tz FROM mood_log"
        " WHERE deleted_utc IS NULL"
    ).fetchall()
    out: list[tuple[date, str]] = []
    for r in rows:
        day = _date_text(r["logged_local"]) or _row_day(r["created_utc"], r["tz"])
        if day is not None and (today - day).days <= LOW_ENERGY_DAYS:
            out.append((day, _joined(r["mood_as_stated"], r["notes"], r["original_text"])))
    return out


def _activity_rows(conn: sqlite3.Connection) -> list[tuple[date, int, str]]:
    rows = conn.execute(
        "SELECT start_local, created_utc, tz, duration_min, activity_as_stated, notes FROM activity_log"
        " WHERE deleted_utc IS NULL"
    ).fetchall()
    out: list[tuple[date, int, str]] = []
    for r in rows:
        day = _date_text(r["start_local"]) or _row_day(r["created_utc"], r["tz"])
        if day is not None:
            minutes = r["duration_min"] if isinstance(r["duration_min"], int) else 0
            out.append((day, minutes, _joined(r["activity_as_stated"], r["notes"])))
    return out


def _weeks(conn: sqlite3.Connection, today: date, activity: list[tuple[date, int, str]]) -> tuple[WeekLog, ...]:
    monday = today - timedelta(days=today.weekday())
    starts = [monday - timedelta(days=7 * n) for n in range(WEEKS_BACK, 0, -1)]
    snapshots: dict[date, tuple[int, int, int]] = {}
    for r in conn.execute(
        "SELECT s.week_start, s.sessions_planned, s.sessions_done, s.logged_minutes FROM plan_progress_snapshots s"
        " JOIN plans p ON p.id=s.plan_id WHERE p.area='activity' ORDER BY s.id"
    ):
        week = _date_text(r["week_start"])
        if week is not None:
            snapshots[week] = (r["sessions_planned"], r["sessions_done"], r["logged_minutes"])
    out: list[WeekLog] = []
    for start in starts:
        rows = [(m) for d, m, _ in activity if start <= d < start + timedelta(days=7)]
        snap = snapshots.get(start)
        if not rows and snap is None:
            continue
        minutes = sum(rows) if rows else (snap[2] if snap else 0)
        planned, done = (snap[0], snap[1]) if snap else (0, len(rows))
        out.append(WeekLog(week_start=start, planned=planned, done=done, minutes=minutes))
    return tuple(out)


def _strength_baseline(today: date, activity: Iterable[tuple[date, int, str]]) -> int | None:
    windows: list[set[date]] = [set() for _ in range(STRENGTH_WEEKS)]
    for day, _, text in activity:
        age = (today - day).days
        if 0 <= age < 7 * STRENGTH_WEEKS and _STRENGTH_WORDS & set(tokenize(text)):
            windows[age // 7].add(day)
    if not any(windows):
        return None
    return int(median_low([len(w) for w in windows]))


def _poor_sleep(conn: sqlite3.Connection, today: date) -> tuple[date, ...]:
    rows = conn.execute(
        "SELECT night_of FROM sleep_log WHERE deleted_utc IS NULL AND quality IS NOT NULL AND quality<=?"
        " ORDER BY night_of",
        (POOR_SLEEP_QUALITY,),
    ).fetchall()
    nights = (_date_text(r["night_of"]) for r in rows)
    return tuple(n for n in nights if n is not None and (today - n).days <= POOR_SLEEP_DAYS)


def _state(conn: sqlite3.Connection) -> PlanState | None:
    levels = plan_repo.activity_levels(conn)
    if not levels:
        return None
    started = date.fromisoformat(levels[0].set_on)
    last = levels[-1]
    stepped = date.fromisoformat(last.set_on) if last.change_kind != "start" else None
    return PlanState(last.minutes, last.strength_days, stepped, started)


def read_activity_inputs(conn: sqlite3.Connection, clock: Clock) -> ActivityInputs:
    """Build `ActivityInputs` from the database as of `clock`. Read-only; see the module table for each field."""
    today = clock.now_utc().date()
    extras = repo.get_activity_extras(conn)
    symptoms = _symptom_rows(conn, today)
    activity = _activity_rows(conn)
    low_energy = {day for day, text in [*symptoms, *_mood_rows(conn, today)] if _is_low_energy(text)}
    return ActivityInputs(
        strength_days_baseline=_strength_baseline(today, activity),
        symptoms=tuple(SymptomEntry(day, text) for day, text in symptoms),
        weeks=_weeks(conn, today, activity),
        low_energy_days=tuple(sorted(low_energy)),
        poor_sleep_nights=_poor_sleep(conn, today),
        state=_state(conn),
        equipment=frozenset(extras["equipment"]),
        windows=tuple(extras["windows"]),
        available_days=frozenset(extras["available_days"]),
        shift_worker=bool(extras["shift_worker"]),
        injuries=tuple(extras["injuries"]),
    )


def read_plan_state(conn: sqlite3.Connection) -> PlanState | None:
    """The accepted activity level as the plan engine's `PlanState` (None before the first accepted plan)."""
    return _state(conn)


# --------------------------------------------------------------------------- saving generated plans as proposals


def save_activity_plan(conn: sqlite3.Connection, plan: ActivityPlan, clock: Clock) -> int:
    """Save an acceptable activity plan as an open proposal; returns the proposal id.

    Raises `PlanNotAcceptableError` for anything that is not an acceptable `ok` plan (cards only, topics to discuss).
    """
    prop = plan.proposal
    if plan.status != "ok" or prop is None or not prop.acceptable or plan.structure is None:
        raise plan_repo.PlanNotAcceptableError("this activity plan is not an acceptable proposal")
    items = [
        plan_repo.PlanItemRecord(i.rule_id, i.kind, i.text, i.source.source_id, i.source.url, i.source.quote,
                                 i.source.checked_on)
        for i in plan.items
    ]  # fmt: skip
    return plan_repo.save_plan_proposal(
        conn, int(clock.now_utc().timestamp()), kind=prop.kind, week_start=prop.week_start.isoformat(),
        ruleset_version=prop.ruleset, items=items,
        level=(plan.structure.minutes_per_week, plan.structure.strength_days),
    )  # fmt: skip


def _suggestion(item: SuggestionItem) -> plan_repo.PlanItemRecord:
    s = item.source
    return plan_repo.PlanItemRecord(item.rule_id, item.list, item.text, s.source_id, s.url, s.quote, s.checked_on)


def save_nutrition_plan(conn: sqlite3.Connection, plan: NutritionPlan, clock: Clock) -> int:
    """Save an acceptable nutrition plan as an open proposal; returns the proposal id."""
    prop = plan.proposal
    if plan.status != "ok" or prop is None or not prop.acceptable:
        raise plan_repo.PlanNotAcceptableError("this nutrition plan is not an acceptable proposal")
    return plan_repo.save_plan_proposal(
        conn, int(clock.now_utc().timestamp()), kind=prop.kind, week_start=prop.week_start.isoformat(),
        ruleset_version=prop.ruleset, items=[_suggestion(i) for i in plan.items],
    )  # fmt: skip


def save_sleep_plan(conn: sqlite3.Connection, plan: SleepPlan, clock: Clock) -> int:
    """Save an acceptable sleep plan as an open proposal; returns the proposal id."""
    prop = plan.proposal
    if plan.status != "ok" or prop is None or not prop.acceptable or not plan.items:
        raise plan_repo.PlanNotAcceptableError("this sleep plan is not an acceptable proposal")
    items = [
        plan_repo.PlanItemRecord(i.rule_id, i.kind, i.text, i.source.source_id, i.source.url, i.source.quote,
                                 i.source.checked_on)
        for i in plan.items
    ]  # fmt: skip
    return plan_repo.save_plan_proposal(
        conn, int(clock.now_utc().timestamp()), kind=prop.kind, week_start=prop.week_start.isoformat(),
        ruleset_version=prop.ruleset, items=items,
    )  # fmt: skip


def save_daily_plan(conn: sqlite3.Connection, view: DailyView, clock: Clock, *, ruleset: Ruleset | None = None) -> int:
    """Save today's plan-item actions (not the logging prompts) as an open `daily_actions` proposal.

    The quoted line and check date come from the guideline rule, looked up by id, never from the action text.
    """
    chosen = [a for a in view.actions if a.kind == "plan_item" and a.source_url]
    if view.status != "ok" or not chosen:
        raise plan_repo.PlanNotAcceptableError("this daily view has no plan items to save")
    rules = {r.id: r for r in (ruleset if ruleset is not None else loader.load_ruleset(clock)).rules}
    items: list[plan_repo.PlanItemRecord] = []
    for action in chosen:
        rule = rules.get(action.rule_id)
        if rule is None or not action.source_url:
            raise plan_repo.PlanNotAcceptableError(f"rule {action.rule_id!r} is not in the guideline data")
        items.append(
            plan_repo.PlanItemRecord(action.rule_id, action.area, action.text, action.source_id, action.source_url,
                                     rule.quoted_line, rule.checked_on.isoformat())
        )  # fmt: skip
    now = clock.now_utc()
    return plan_repo.save_plan_proposal(
        conn, int(now.timestamp()), kind="daily_actions", week_start=monday_of(now.date()).isoformat(),
        ruleset_version="plans/v1", items=items,
    )  # fmt: skip


def read_daily_inputs(conn: sqlite3.Connection, clock: Clock) -> DailyInputs:
    """`DailyInputs` from the database: accepted items, the person's ticks, energy ratings and what is logged today."""
    today = clock.now_utc().date()
    accepted: list[AcceptedItem] = []
    for area in ("nutrition", "activity", "sleep"):
        plan = plan_repo.active_plan(conn, area)
        if plan is not None:
            accepted.extend(AcceptedItem(i.rule_id, area) for i in plan.items)
    events: list[ActionEvent] = []
    for r in conn.execute(
        "SELECT i.rule_id, i.user_state, i.decided_utc FROM plan_items i JOIN plans p ON p.id=i.plan_id"
        " WHERE p.area='daily' AND i.user_state<>'none' ORDER BY i.id"
    ):
        day = datetime.fromtimestamp(r["decided_utc"], tz=UTC).date()
        events.append(ActionEvent(day, r["rule_id"], "done" if r["user_state"] == "ticked" else "skipped"))
    energy: list[EnergyEntry] = []
    for r in conn.execute(
        "SELECT logged_local, created_utc, tz, rating FROM mood_log WHERE deleted_utc IS NULL AND rating IS NOT NULL"
    ):
        mood_day = _date_text(r["logged_local"]) or _row_day(r["created_utc"], r["tz"])
        if mood_day is not None:
            energy.append(EnergyEntry(mood_day, int(r["rating"])))
    logged: set[str] = set()
    yesterday = today - timedelta(days=1)
    for r in conn.execute("SELECT night_of, created_utc, tz FROM sleep_log WHERE deleted_utc IS NULL"):
        if _date_text(r["night_of"]) in (today, yesterday) or _row_day(r["created_utc"], r["tz"]) == today:
            logged.add("sleep")
    for r in conn.execute("SELECT start_local, created_utc, tz FROM activity_log WHERE deleted_utc IS NULL"):
        if (_date_text(r["start_local"]) or _row_day(r["created_utc"], r["tz"])) == today:
            logged.add("activity")
    new_symptoms = tuple(
        text for day, text in _symptom_rows(conn, today) if day == today
    )  # a symptom logged today pauses today's list until tomorrow
    return DailyInputs(
        accepted=tuple(accepted), events=tuple(events), energy=tuple(energy), logged_today=frozenset(logged),
        new_symptom_entries=new_symptoms,
    )  # fmt: skip
