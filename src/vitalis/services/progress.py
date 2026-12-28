"""Progress and adaptation services (phase H16): the reads behind the Trends additions, and the review that records why.

- `progress_inputs` / `progress_view`: READ-ONLY. Counts per week from the person's own logs, the weekly snapshots
  written by `services.plans.record_weekly_snapshots` (adherence), the accepted activity levels (planned minutes), the
  adaptation history and the lab lines as printed. Nothing is rated or summed into a score.
- `adapt_inputs` / `evaluate`: READ-ONLY. Build `plans.adapt.AdaptInputs` from the stored plan state, logs, profile
  flags and the gate result, then run the pure rules. No model is called.
- `run_adaptation`: the only writer. It stores each reason code in `plan_adaptations` (once per plan, kind and code per
  UTC day) and saves the easing step as ONE open `activity_step_offer` proposal. The level changes only when the person
  accepts that proposal through the existing accept path (`services.plans.accept_step`), which re-checks gates, flags,
  symptoms and stale data again at accept time. Freezes are recorded against every active plan; holds and easing offers
  against the activity plan. With no accepted plan nothing is recorded (there is no plan to attach a row to).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from vitalis.db import plan_inputs, plan_repo, repo
from vitalis.db.connection import write_tx
from vitalis.interfaces import Clock
from vitalis.plans import adapt, context, gates, loader, progress
from vitalis.plans.gates import Action
from vitalis.plans.loader import Ruleset
from vitalis.plans.schema import PlansDataError

__all__ = [
    "AdaptOutcome",
    "adapt_inputs",
    "evaluate",
    "open_reduce_offer",
    "plans_visible",
    "progress_inputs",
    "progress_view",
    "run_adaptation",
]

LOW_ENERGY_RATING = 2
"""An energy rating of this or lower (1-5, the person's own) is a low-energy day, as in `plans.daily`."""
ENERGY_WINDOW_DAYS = 14
HISTORY_LIMIT = 50
LAB_LIMIT = 20


@dataclass(frozen=True)
class AdaptOutcome:
    result: adapt.AdaptResult
    proposal_id: int | None
    """The open easing proposal, if one exists (new or reused)."""
    recorded: int
    """How many new `plan_adaptations` rows this run wrote."""


# --------------------------------------------------------------------------- helpers


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _date_text(value: object) -> date | None:
    if isinstance(value, str) and len(value) >= 10:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _utc_day(created_utc: object) -> date | None:
    return datetime.fromtimestamp(created_utc, UTC).date() if isinstance(created_utc, int) else None


def plans_visible(conn: sqlite3.Connection) -> bool:
    """False when plan features are off: a possible minor, or no confirmed adult age band (as in the web layer)."""
    row = repo.get_profile(conn)
    if row is not None and row["llm_paused_reason"] == "possible_minor":
        return False
    return not (row is None or not row["adult_confirmed"] or row["age_band"] in (None, "prefer_not"))


# --------------------------------------------------------------------------- progress (read-only)


def _bucket(counts: dict[date, int], day: date | None, by: int = 1) -> None:
    if day is not None:
        week = _monday(day)
        counts[week] = counts.get(week, 0) + by


def progress_inputs(conn: sqlite3.Connection, clock: Clock) -> progress.ProgressInputs:
    today = clock.now_utc().date()
    this_monday = _monday(today)
    starts = [this_monday - timedelta(days=7 * n) for n in range(progress.MAX_WEEKS - 1, -1, -1)]
    sleep: dict[date, int] = {}
    energy: dict[date, int] = {}
    symptoms: dict[date, int] = {}
    minutes: dict[date, int] = {}
    days: dict[date, set[date]] = {}
    for r in conn.execute("SELECT night_of FROM sleep_log WHERE deleted_utc IS NULL"):
        _bucket(sleep, _date_text(r["night_of"]))
    for r in conn.execute(
        "SELECT logged_local, created_utc FROM mood_log WHERE deleted_utc IS NULL AND rating IS NOT NULL"
    ):
        _bucket(energy, _date_text(r["logged_local"]) or _utc_day(r["created_utc"]))
    for r in conn.execute("SELECT created_utc FROM symptom_log WHERE deleted_utc IS NULL"):
        _bucket(symptoms, _utc_day(r["created_utc"]))
    for r in conn.execute("SELECT start_local, created_utc, duration_min FROM activity_log WHERE deleted_utc IS NULL"):
        day = _date_text(r["start_local"]) or _utc_day(r["created_utc"])
        if day is not None:
            _bucket(minutes, day, r["duration_min"] if isinstance(r["duration_min"], int) else 0)
            days.setdefault(_monday(day), set()).add(day)
    levels = plan_repo.activity_levels(conn)
    snaps: dict[date, list[int]] = {}
    for r in conn.execute(
        "SELECT s.week_start, s.items_total, s.items_ticked, s.items_skipped, s.sessions_planned, s.sessions_done"
        " FROM plan_progress_snapshots s ORDER BY s.id"
    ):
        week = _date_text(r["week_start"])
        if week is not None:
            acc = snaps.setdefault(week, [0, 0, 0, 0, 0])
            for i, name in enumerate(
                ("items_total", "items_ticked", "items_skipped", "sessions_planned", "sessions_done")
            ):
                acc[i] += int(r[name])
    weeks: list[progress.WeekCounts] = []
    for start in starts:
        end = start + timedelta(days=6)
        in_force = [lv for lv in levels if (_date_text(lv.set_on) or date.max) <= end]
        snap = snaps.get(start)
        weeks.append(
            progress.WeekCounts(
                week_start=start,
                planned_minutes=in_force[-1].minutes if in_force else None,
                logged_minutes=minutes.get(start, 0),
                activity_days=len(days.get(start, ())),
                sleep_nights=sleep.get(start, 0),
                energy_entries=energy.get(start, 0),
                symptom_entries=symptoms.get(start, 0),
                items_total=snap[0] if snap else 0,
                items_ticked=snap[1] if snap else 0,
                items_skipped=snap[2] if snap else 0,
                sessions_planned=snap[3] if snap else 0,
                sessions_done=snap[4] if snap else 0,
                has_snapshot=snap is not None,
            )
        )
    events = tuple(
        progress.AdaptationEvent(_utc_day(r["created_utc"]) or today, r["adaptation"], r["reason_code"])
        for r in conn.execute(
            "SELECT adaptation, reason_code, created_utc FROM plan_adaptations ORDER BY id DESC LIMIT ?",
            (HISTORY_LIMIT,),
        )
    )
    labs = tuple(
        progress.LabRow(
            r["analyte_as_printed"], r["value_as_printed"], r["unit_as_printed"], r["range_as_printed"],
            r["collected_date"] or (_utc_day(r["created_utc"]) or today).isoformat(),
        )
        for r in conn.execute(
            "SELECT analyte_as_printed, value_as_printed, unit_as_printed, range_as_printed, collected_date,"
            " created_utc"
            " FROM lab_results WHERE deleted_utc IS NULL ORDER BY created_utc DESC, id DESC LIMIT ?", (LAB_LIMIT,)
        )
    )  # fmt: skip
    return progress.ProgressInputs(today, tuple(weeks), events, labs, plans_visible(conn))


def progress_view(conn: sqlite3.Connection, clock: Clock) -> progress.ProgressView:
    return progress.build_progress(progress_inputs(conn, clock))


# --------------------------------------------------------------------------- adaptation (read-only evaluation)


def _low_energy_days(conn: sqlite3.Connection, today: date) -> tuple[date, ...]:
    days: set[date] = set()
    for r in conn.execute(
        "SELECT logged_local, created_utc, rating FROM mood_log WHERE deleted_utc IS NULL AND rating IS NOT NULL"
    ):
        day = _date_text(r["logged_local"]) or _utc_day(r["created_utc"])
        if day is not None and r["rating"] <= LOW_ENERGY_RATING and (today - day).days <= ENERGY_WINDOW_DAYS:
            days.add(day)
    return tuple(sorted(days))


def adapt_inputs(conn: sqlite3.Connection, clock: Clock, *, ruleset: Ruleset | None = None) -> adapt.AdaptInputs:
    """Everything the rules need, read from the database. Gate or data problems become flags, never exceptions."""
    today = clock.now_utc().date()
    ctx = context.build_context(conn, clock)
    act = plan_inputs.read_activity_inputs(conn, clock)
    stale = data_error = gate_hold = False
    ed = ctx.flags.ed_caution_active
    minor = ctx.flags.minor_signal
    try:
        rs = ruleset if ruleset is not None else loader.load_ruleset(clock)
        result = gates.evaluate_gates(ctx, rs)
        stale = bool(rs.stale)
        decision = result.decision("activity")
        ed = ed or any(m.gate_id == "gate.ed" for m in result.matches)
        minor = minor or any(m.gate_id == "gate.minor" for m in result.matches) or decision.action is Action.BLOCK
        gate_hold = decision.clinician_first or not decision.progression_allowed
    except (PlansDataError, gates.GateConfigError):
        data_error = True
    return adapt.AdaptInputs(
        today=today,
        state=act.state,
        weeks=act.weeks,
        low_energy_days=tuple(sorted({*act.low_energy_days, *_low_energy_days(conn, today)})),
        poor_sleep_nights=act.poor_sleep_nights,
        symptoms=act.symptoms,
        ed_caution=ed,
        minor=minor,
        stale=stale,
        gate_hold=gate_hold,
        data_error=data_error,
        region=ctx.region.value if ctx.region.state == "provided" else None,
        pregnancy_status=ctx.pregnancy_status.value if ctx.pregnancy_status.state == "provided" else None,
    )


def evaluate(conn: sqlite3.Connection, clock: Clock, *, ruleset: Ruleset | None = None) -> adapt.AdaptResult:
    """What the rules say now. Read-only: nothing is recorded or saved."""
    return adapt.adapt(adapt_inputs(conn, clock, ruleset=ruleset))


# --------------------------------------------------------------------------- adaptation (the writer)


def _payload(row: sqlite3.Row) -> dict[str, object]:
    data = json.loads(row["payload_json"])
    return data if isinstance(data, dict) else {}


def _same_offer(payload: dict[str, object], base: tuple[int, int], to: tuple[int, int]) -> bool:
    b, t = payload.get("base") or {}, payload.get("to") or {}
    return (
        payload.get("direction") == "reduce"
        and isinstance(b, dict) and isinstance(t, dict)
        and (b.get("minutes"), b.get("strength_days"), t.get("minutes"), t.get("strength_days")) == (*base, *to)
    )  # fmt: skip


def open_reduce_offer(conn: sqlite3.Connection, proposal: adapt.ReduceProposal) -> int | None:
    """The id of the open `activity_step_offer` proposal that matches this easing step, if one is stored."""
    base = (proposal.base.minutes_per_week, proposal.base.strength_days)
    to = (proposal.to.minutes_per_week, proposal.to.strength_days)
    for row in repo.list_rows(conn, "proposals", where={"status": "proposed", "kind": "activity_step_offer"}):
        if _same_offer(_payload(row), base, to):
            return int(row["id"])
    return None


def _save_offer(conn: sqlite3.Connection, now_utc: int, today: date, proposal: adapt.ReduceProposal) -> int:
    base = (proposal.base.minutes_per_week, proposal.base.strength_days)
    to = (proposal.to.minutes_per_week, proposal.to.strength_days)
    same = open_reduce_offer(conn, proposal)
    with write_tx(conn):
        for row in repo.list_rows(conn, "proposals", where={"status": "proposed", "kind": "activity_step_offer"}):
            if int(row["id"]) != same:
                repo.decide_proposal(conn, int(row["id"]), "expired", now_utc)
    if same is not None:
        return same
    return plan_repo.save_step_offer_proposal(
        conn, now_utc, direction="reduce", base=base, to=to, offered_on=today.isoformat()
    )


def _already_recorded(conn: sqlite3.Connection, plan_id: int, rec: adapt.AdaptRecord, now_utc: int) -> bool:
    day = datetime.fromtimestamp(now_utc, UTC).date()
    start = int(datetime.combine(day, datetime.min.time(), tzinfo=UTC).timestamp())
    row = conn.execute(
        "SELECT 1 FROM plan_adaptations WHERE plan_id=? AND adaptation=? AND reason_code=?"
        " AND created_utc>=? AND created_utc<?",
        (plan_id, rec.adaptation, rec.reason_code, start, start + 86400),
    ).fetchone()
    return row is not None


def run_adaptation(conn: sqlite3.Connection, clock: Clock, *, ruleset: Ruleset | None = None) -> AdaptOutcome:
    """Evaluate, record each reason code and store the easing offer. Never changes a level: only an accept does."""
    inputs = adapt_inputs(conn, clock, ruleset=ruleset)
    result = adapt.adapt(inputs)
    now_utc = int(clock.now_utc().timestamp())
    active = [
        p
        for p in (plan_repo.active_plan(conn, a) for a in ("activity", "nutrition", "sleep", "daily"))
        if p is not None
    ]
    activity_plan = next((p for p in active if p.area == "activity"), None)
    recorded = 0
    for rec in result.records:
        targets = active if rec.adaptation == "frozen" else ([activity_plan] if activity_plan is not None else [])
        for plan in targets:
            if not _already_recorded(conn, plan.id, rec, now_utc):
                plan_repo.record_adaptation(
                    conn,
                    now_utc,
                    plan_id=plan.id,
                    adaptation=rec.adaptation,  # type: ignore[arg-type]
                    reason_code=rec.reason_code,
                )
                recorded += 1
    proposal_id: int | None = None
    if result.proposal is not None:
        proposal_id = _save_offer(conn, now_utc, inputs.today, result.proposal)
    return AdaptOutcome(result, proposal_id, recorded)
