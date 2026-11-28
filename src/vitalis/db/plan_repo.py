"""Plan persistence: save a plan proposal, accept it into the plan tables, and record what happens next.

Rules this module keeps (the triggers in migration 0002 enforce the same rules a second time):
- Saving only writes a `proposals` row (origin `plan`, status `proposed`). Nothing becomes a plan until Accept.
- `accept_plan_proposal` and `accept_step_offer` decide the proposal and write the plan rows, the level row and the
  audit rows in ONE `BEGIN IMMEDIATE` transaction. A failure rolls everything back, the proposal stays open.
- A level changes only through an accepted step offer. A weekly plan whose level differs from the current one is
  refused. The guideline ceiling and the 14-day interval are checked by `plans.activity.accept_step` before the
  caller gets here; this layer does not know the guideline data.
- Audit diffs hold ids, counts and codes, never plan text.
- Helpers must not be called inside a transaction (they open their own).
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from vitalis.db import repo
from vitalis.db.connection import write_tx

__all__ = [
    "ADAPTATIONS",
    "ADAPTATION_REASON_CODES",
    "PLAN_KINDS",
    "ActivityLevel",
    "Adaptation",
    "PlanItemRecord",
    "PlanNotAcceptableError",
    "PlanProposalError",
    "ProgressSnapshot",
    "ProposalNotOpenError",
    "StoredPlan",
    "StoredPlanItem",
    "accept_plan_proposal",
    "accept_step_offer",
    "active_plan",
    "activity_levels",
    "current_activity_level",
    "list_adaptations",
    "list_progress_snapshots",
    "load_plan",
    "record_adaptation",
    "record_progress_snapshot",
    "save_plan_proposal",
    "save_step_offer_proposal",
    "set_item_state",
]

PLAN_KINDS: dict[str, str] = {
    "food_pattern_suggestions": "nutrition",
    "activity_plan": "activity",
    "sleep_suggestions": "sleep",
    "daily_actions": "daily",
}
"""Proposal kind -> plan area. `activity_step_offer` is a step, not a plan (see `accept_step_offer`)."""
ADAPTATIONS = frozenset({"hold", "reduce_offered", "frozen"})
ADAPTATION_REASON_CODES = frozenset(
    {
        "symptom_recent", "gate", "low_energy", "poor_sleep", "missed_sessions", "new_condition", "new_medication",
        "pregnancy_status", "ed_caution", "minor_signal", "ruleset_stale", "user_paused", "user_resumed",
    }
)  # fmt: skip
"""The only reasons a plan adaptation may record. Codes, never the person's words."""
ITEM_STATES = frozenset({"none", "ticked", "skipped"})
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_KIND = re.compile(r"[a-z_]{1,32}")
Direction = Literal["increase", "reduce"]
ItemState = Literal["none", "ticked", "skipped"]
Adaptation_ = Literal["hold", "reduce_offered", "frozen"]


class PlanProposalError(ValueError):
    """The proposal cannot become a plan or a level (wrong kind, corrupt payload, level clash)."""


class PlanNotAcceptableError(PlanProposalError):
    """A 'topics to discuss' plan (clinician-first, no tick) is shown, never saved as a proposal."""


class ProposalNotOpenError(PlanProposalError):
    """The proposal does not exist or has already been decided."""


# --------------------------------------------------------------------------- records


@dataclass(frozen=True, slots=True)
class PlanItemRecord:
    """One item to store: its source, the verbatim quote and the date the source was checked travel with it."""

    rule_id: str
    kind: str
    text: str
    source_id: str
    source_url: str
    quoted_line: str
    checked_on: str


@dataclass(frozen=True, slots=True)
class StoredPlanItem:
    id: int
    plan_id: int
    position: int
    rule_id: str
    kind: str
    text: str
    source_id: str
    source_url: str
    quoted_line: str
    checked_on: str
    user_state: str
    created_utc: int
    decided_utc: int | None


@dataclass(frozen=True, slots=True)
class StoredPlan:
    id: int
    area: str
    week_start: str
    ruleset_version: str
    status: str
    origin_proposal_id: int
    created_utc: int
    ended_utc: int | None
    items: tuple[StoredPlanItem, ...]


@dataclass(frozen=True, slots=True)
class ActivityLevel:
    id: int
    week: str
    minutes: int
    strength_days: int
    level_id: int
    change_kind: str
    set_on: str
    set_by_accepted_proposal: int
    created_utc: int


@dataclass(frozen=True, slots=True)
class Adaptation:
    id: int
    plan_id: int
    adaptation: str
    reason_code: str
    created_utc: int


@dataclass(frozen=True, slots=True)
class ProgressSnapshot:
    id: int
    plan_id: int
    week_start: str
    items_total: int
    items_ticked: int
    items_skipped: int
    logged_minutes: int
    sessions_planned: int
    sessions_done: int
    created_utc: int


# --------------------------------------------------------------------------- helpers


def _require_date(value: object, name: str) -> str:
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        raise ValueError(f"{name} must be a YYYY-MM-DD date")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a real date") from exc
    return value


def _count(value: object, name: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative whole number")
    return value


def _check_item(item: PlanItemRecord) -> None:
    if not _KIND.fullmatch(item.kind):
        raise ValueError("item kind must be lowercase letters and underscores")
    if not item.rule_id.strip() or not item.source_id.strip() or not item.quoted_line.strip():
        raise ValueError("an item needs a rule id, a source id and the source's quoted line")
    if not item.text.strip() or len(item.text) > 1000:
        raise ValueError("item text must be 1 to 1000 characters")
    if not item.source_url.startswith(("https://", "http://")):
        raise ValueError("item source_url must be an http(s) URL")
    _require_date(item.checked_on, "item checked_on")


def _pair(value: tuple[int, int], name: str) -> tuple[int, int]:
    minutes, days = value
    if type(minutes) is not int or type(days) is not int or not 1 <= minutes <= 600 or not 0 <= days <= 7:
        raise ValueError(f"{name} must be (minutes 1-600, strength days 0-7)")
    return minutes, days


def _day(now_utc: int) -> date:
    return datetime.fromtimestamp(now_utc, tz=UTC).date()


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _no_open_transaction(conn: sqlite3.Connection) -> None:
    if conn.in_transaction:
        raise RuntimeError("plan helpers open their own transaction; call them outside one")


def _proposal_batch(kind: str, week: str) -> str:
    return f"plan:{kind}:{week}"


# --------------------------------------------------------------------------- saving proposals


def save_plan_proposal(
    conn: sqlite3.Connection,
    now_utc: int,
    *,
    kind: str,
    week_start: str,
    ruleset_version: str,
    items: Sequence[PlanItemRecord],
    level: tuple[int, int] | None = None,
    acceptable: bool = True,
) -> int:
    """Store a weekly plan as an open proposal (origin `plan`) and return the proposal id. No plan row is written.

    `level` is (minutes per week, strength days) and is required for `activity_plan` and refused for the rest.
    `acceptable=False` (topics to discuss) raises `PlanNotAcceptableError`: such a plan is never persisted.
    """
    if kind not in PLAN_KINDS:
        raise ValueError(f"not a plan kind: {kind!r}")
    if not acceptable:
        raise PlanNotAcceptableError("a plan shown only as topics to discuss cannot be saved")
    week = _require_date(week_start, "week_start")
    if not ruleset_version.strip():
        raise ValueError("ruleset_version is required")
    if not items:
        raise ValueError("a plan proposal needs at least one item")
    if (level is None) != (kind != "activity_plan"):
        raise ValueError("an activity plan needs its level, and no other plan has one")
    for item in items:
        _check_item(item)
    payload: dict[str, Any] = {
        "week_start": week,
        "ruleset_version": ruleset_version,
        "items": [
            {
                "rule_id": i.rule_id, "kind": i.kind, "text": i.text, "source_id": i.source_id,
                "source_url": i.source_url, "quoted_line": i.quoted_line, "checked_on": i.checked_on,
            }
            for i in items
        ],
    }  # fmt: skip
    if level is not None:
        minutes, days = _pair(level, "level")
        payload["level"] = {"minutes": minutes, "strength_days": days}
    _no_open_transaction(conn)
    with write_tx(conn):
        return repo.insert_row(
            conn,
            "proposals",
            {
                "batch_id": _proposal_batch(kind, week), "origin": "plan", "kind": kind,
                "payload_json": json.dumps(payload, sort_keys=True), "source_quote": "", "created_utc": now_utc,
            },
        )  # fmt: skip


def save_step_offer_proposal(
    conn: sqlite3.Connection,
    now_utc: int,
    *,
    direction: Direction,
    base: tuple[int, int],
    to: tuple[int, int],
    offered_on: str,
) -> int:
    """Store one activity step (increase or reduce) as an open proposal. It changes nothing until accepted."""
    if direction not in ("increase", "reduce"):
        raise ValueError(f"unknown step direction {direction!r}")
    b_min, b_days = _pair(base, "base")
    t_min, t_days = _pair(to, "to")
    d_min, d_days = t_min - b_min, t_days - b_days
    if direction == "increase" and not (d_min >= 0 and d_days >= 0 and (d_min > 0 or d_days > 0)):
        raise ValueError("an increase must raise minutes or strength days and lower neither")
    if direction == "reduce" and not (d_min <= 0 and d_days <= 0 and (d_min < 0 or d_days < 0)):
        raise ValueError("a reduction must lower minutes or strength days and raise neither")
    offered = _require_date(offered_on, "offered_on")
    payload = {
        "direction": direction,
        "base": {"minutes": b_min, "strength_days": b_days},
        "to": {"minutes": t_min, "strength_days": t_days},
        "offered_on": offered,
    }
    _no_open_transaction(conn)
    with write_tx(conn):
        return repo.insert_row(
            conn,
            "proposals",
            {
                "batch_id": _proposal_batch("activity_step_offer", offered), "origin": "plan",
                "kind": "activity_step_offer", "payload_json": json.dumps(payload, sort_keys=True),
                "source_quote": "", "created_utc": now_utc,
            },
        )  # fmt: skip


# --------------------------------------------------------------------------- accepting


def _open_plan_proposal(conn: sqlite3.Connection, proposal_id: int) -> sqlite3.Row:
    row = repo.get_row(conn, "proposals", proposal_id)
    if row is None or row["status"] != "proposed":
        raise ProposalNotOpenError(f"proposal {proposal_id} is missing or already decided")
    if row["origin"] != "plan":
        raise PlanProposalError(f"proposal {proposal_id} is not a plan proposal")
    return row


def _payload(row: sqlite3.Row) -> dict[str, Any]:
    try:
        data = json.loads(row["payload_json"])
    except (TypeError, ValueError) as exc:
        raise PlanProposalError("the proposal payload is not valid JSON") from exc
    if not isinstance(data, dict):
        raise PlanProposalError("the proposal payload is not an object")
    return data


def _items_from(payload: dict[str, Any]) -> list[PlanItemRecord]:
    raw = payload.get("items")
    if not isinstance(raw, list) or not raw:
        raise PlanProposalError("the proposal has no items")
    try:
        items = [PlanItemRecord(**{k: str(entry[k]) for k in PlanItemRecord.__slots__}) for entry in raw]
        for item in items:
            _check_item(item)
    except (KeyError, TypeError, ValueError) as exc:
        raise PlanProposalError("the proposal items are malformed") from exc
    return items


def _level_from(data: object) -> tuple[int, int]:
    if not isinstance(data, dict):
        raise PlanProposalError("the proposal level is malformed")
    try:
        return _pair((data["minutes"], data["strength_days"]), "level")
    except (KeyError, TypeError, ValueError) as exc:
        raise PlanProposalError("the proposal level is malformed") from exc


def _decide(conn: sqlite3.Connection, proposal_id: int, now_utc: int) -> None:
    if not repo.decide_proposal(conn, proposal_id, "accepted", now_utc):
        raise ProposalNotOpenError(f"proposal {proposal_id} was decided by someone else")
    repo.write_audit(
        conn, now_utc, table_name="proposals", row_id=proposal_id, action="update", actor="user_confirmed_proposal",
        proposal_id=proposal_id, diff={"status": "accepted"},
    )  # fmt: skip


def _latest_level(conn: sqlite3.Connection) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM activity_levels ORDER BY level_id DESC LIMIT 1").fetchone()
    return row


def _insert_level(
    conn: sqlite3.Connection, now_utc: int, proposal_id: int, *, week: str, level: tuple[int, int], change: str,
    level_id: int,
) -> int:  # fmt: skip
    new_id = repo.insert_row(
        conn,
        "activity_levels",
        {
            "week": week, "minutes": level[0], "strength_days": level[1], "level_id": level_id,
            "change_kind": change, "set_on": _day(now_utc).isoformat(), "set_by_accepted_proposal": proposal_id,
            "created_utc": now_utc,
        },
    )  # fmt: skip
    repo.write_audit(
        conn, now_utc, table_name="activity_levels", row_id=new_id, action="insert", actor="user_confirmed_proposal",
        proposal_id=proposal_id, diff={"level_id": level_id, "change": change},
    )  # fmt: skip
    return new_id


def accept_plan_proposal(conn: sqlite3.Connection, proposal_id: int, now_utc: int) -> int:
    """Accept an open weekly plan proposal. Returns the new plan id.

    One transaction: decide the proposal, write the plan and its items, supersede the previous active plan of the
    same area, write the first activity level (activity plans), write the audit rows.
    """
    _no_open_transaction(conn)
    with write_tx(conn):
        row = _open_plan_proposal(conn, proposal_id)
        area = PLAN_KINDS.get(row["kind"])
        if area is None:
            raise PlanProposalError(f"a {row['kind']!r} proposal is not a weekly plan")
        payload = _payload(row)
        items = _items_from(payload)
        week = payload.get("week_start")
        version = payload.get("ruleset_version")
        try:
            week = _require_date(week, "week_start")
        except ValueError as exc:
            raise PlanProposalError("the proposal week is malformed") from exc
        if not isinstance(version, str) or not version.strip():
            raise PlanProposalError("the proposal has no ruleset version")
        level = _level_from(payload.get("level")) if area == "activity" else None
        latest = _latest_level(conn) if level is not None else None
        if level is not None and latest is not None and (latest["minutes"], latest["strength_days"]) != level:
            raise PlanProposalError("a level changes only through an accepted step offer")
        _decide(conn, proposal_id, now_utc)
        conn.execute(
            "UPDATE plans SET status='superseded', ended_utc=?, updated_utc=? WHERE area=? AND status='active'",
            (now_utc, now_utc, area),
        )
        plan_id = repo.insert_row(
            conn,
            "plans",
            {
                "area": area, "week_start": week, "ruleset_version": version, "origin_proposal_id": proposal_id,
                "created_utc": now_utc, "updated_utc": now_utc,
            },
        )  # fmt: skip
        for position, item in enumerate(items):
            repo.insert_row(
                conn,
                "plan_items",
                {
                    "plan_id": plan_id, "position": position, "rule_id": item.rule_id, "kind": item.kind,
                    "text": item.text, "source_id": item.source_id, "source_url": item.source_url,
                    "quoted_line": item.quoted_line, "checked_on": item.checked_on, "created_utc": now_utc,
                },
            )  # fmt: skip
        repo.write_audit(
            conn, now_utc, table_name="plans", row_id=plan_id, action="insert", actor="user_confirmed_proposal",
            proposal_id=proposal_id, diff={"area": area, "items": len(items)},
        )  # fmt: skip
        if level is not None and latest is None:
            _insert_level(conn, now_utc, proposal_id, week=week, level=level, change="start", level_id=0)
        return plan_id


def accept_step_offer(conn: sqlite3.Connection, proposal_id: int, now_utc: int) -> int:
    """Accept an open step offer. Appends one activity level and returns its id.

    The offer must have been made for the current level; a stale offer is refused and stays open.
    """
    _no_open_transaction(conn)
    with write_tx(conn):
        row = _open_plan_proposal(conn, proposal_id)
        if row["kind"] != "activity_step_offer":
            raise PlanProposalError(f"a {row['kind']!r} proposal is not a step offer")
        payload = _payload(row)
        direction = payload.get("direction")
        if direction not in ("increase", "reduce"):
            raise PlanProposalError("the step offer has no valid direction")
        base = _level_from(payload.get("base"))
        to = _level_from(payload.get("to"))
        latest = _latest_level(conn)
        if latest is None:
            raise PlanProposalError("there is no accepted activity level to step from")
        if (latest["minutes"], latest["strength_days"]) != base:
            raise PlanProposalError("this offer was made for a different level; ask for a fresh one")
        _decide(conn, proposal_id, now_utc)
        return _insert_level(
            conn, now_utc, proposal_id, week=_monday(_day(now_utc)).isoformat(), level=to, change=str(direction),
            level_id=int(latest["level_id"]) + 1,
        )  # fmt: skip


# --------------------------------------------------------------------------- loading


def _item(row: sqlite3.Row) -> StoredPlanItem:
    return StoredPlanItem(**{name: row[name] for name in StoredPlanItem.__slots__})


def load_plan(conn: sqlite3.Connection, plan_id: int) -> StoredPlan | None:
    row = repo.get_row(conn, "plans", plan_id)
    if row is None:
        return None
    items = conn.execute("SELECT * FROM plan_items WHERE plan_id=? ORDER BY position", (plan_id,)).fetchall()
    return StoredPlan(
        id=row["id"], area=row["area"], week_start=row["week_start"], ruleset_version=row["ruleset_version"],
        status=row["status"], origin_proposal_id=row["origin_proposal_id"], created_utc=row["created_utc"],
        ended_utc=row["ended_utc"], items=tuple(_item(i) for i in items),
    )  # fmt: skip


def active_plan(conn: sqlite3.Connection, area: str) -> StoredPlan | None:
    """The newest active plan of an area, or None."""
    row = conn.execute(
        "SELECT id FROM plans WHERE area=? AND status='active' ORDER BY id DESC LIMIT 1", (area,)
    ).fetchone()
    return None if row is None else load_plan(conn, int(row["id"]))


def activity_levels(conn: sqlite3.Connection) -> list[ActivityLevel]:
    rows = conn.execute("SELECT * FROM activity_levels ORDER BY level_id").fetchall()
    return [ActivityLevel(**{name: r[name] for name in ActivityLevel.__slots__}) for r in rows]


def current_activity_level(conn: sqlite3.Connection) -> ActivityLevel | None:
    levels = activity_levels(conn)
    return levels[-1] if levels else None


def list_adaptations(conn: sqlite3.Connection, plan_id: int) -> list[Adaptation]:
    rows = conn.execute("SELECT * FROM plan_adaptations WHERE plan_id=? ORDER BY id", (plan_id,)).fetchall()
    return [Adaptation(**{name: r[name] for name in Adaptation.__slots__}) for r in rows]


def list_progress_snapshots(conn: sqlite3.Connection, plan_id: int) -> list[ProgressSnapshot]:
    rows = conn.execute(
        "SELECT * FROM plan_progress_snapshots WHERE plan_id=? ORDER BY week_start", (plan_id,)
    ).fetchall()
    return [ProgressSnapshot(**{name: r[name] for name in ProgressSnapshot.__slots__}) for r in rows]


# --------------------------------------------------------------------------- what happens next


def set_item_state(conn: sqlite3.Connection, item_id: int, state: ItemState, now_utc: int) -> bool:
    """Tick, skip or clear an item. Only this state changes; False when the item does not exist."""
    if state not in ITEM_STATES:
        raise ValueError(f"unknown item state {state!r}")
    _no_open_transaction(conn)
    with write_tx(conn):
        cur = conn.execute(
            "UPDATE plan_items SET user_state=?, decided_utc=? WHERE id=?",
            (state, None if state == "none" else now_utc, item_id),
        )
        return cur.rowcount == 1


def record_adaptation(
    conn: sqlite3.Connection, now_utc: int, *, plan_id: int, adaptation: Adaptation_, reason_code: str
) -> int:
    """Log that a plan was held, eased or frozen, with a reason code from `ADAPTATION_REASON_CODES`. No free text."""
    if adaptation not in ADAPTATIONS:
        raise ValueError(f"unknown adaptation {adaptation!r}")
    if reason_code not in ADAPTATION_REASON_CODES:
        raise ValueError(f"unknown adaptation reason code {reason_code!r}")
    _no_open_transaction(conn)
    with write_tx(conn):
        return repo.insert_row(
            conn,
            "plan_adaptations",
            {"plan_id": plan_id, "adaptation": adaptation, "reason_code": reason_code, "created_utc": now_utc},
        )


def record_progress_snapshot(
    conn: sqlite3.Connection,
    now_utc: int,
    *,
    plan_id: int,
    week_start: str,
    items_total: int,
    items_ticked: int,
    items_skipped: int,
    logged_minutes: int = 0,
    sessions_planned: int = 0,
    sessions_done: int = 0,
) -> int:
    """Store (or replace) the counts for one plan and week. Counts only. Returns the snapshot id."""
    week = _require_date(week_start, "week_start")
    counts = {
        "items_total": _count(items_total, "items_total"),
        "items_ticked": _count(items_ticked, "items_ticked"),
        "items_skipped": _count(items_skipped, "items_skipped"),
        "logged_minutes": _count(logged_minutes, "logged_minutes"),
        "sessions_planned": _count(sessions_planned, "sessions_planned"),
        "sessions_done": _count(sessions_done, "sessions_done"),
    }
    if counts["items_ticked"] + counts["items_skipped"] > counts["items_total"]:
        raise ValueError("ticked and skipped items cannot exceed the total")
    _no_open_transaction(conn)
    with write_tx(conn):
        names = ", ".join(counts)
        marks = ", ".join("?" for _ in counts)
        updates = ", ".join(f"{n}=excluded.{n}" for n in counts)
        conn.execute(
            f"INSERT INTO plan_progress_snapshots(plan_id, week_start, {names}, created_utc)"  # noqa: S608
            f" VALUES (?, ?, {marks}, ?)"
            f" ON CONFLICT(plan_id, week_start) DO UPDATE SET {updates}, created_utc=excluded.created_utc",
            (plan_id, week, *counts.values(), now_utc),
        )
        row = conn.execute(
            "SELECT id FROM plan_progress_snapshots WHERE plan_id=? AND week_start=?", (plan_id, week)
        ).fetchone()
        return int(row["id"])
