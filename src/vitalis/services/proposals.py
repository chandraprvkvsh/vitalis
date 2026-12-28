"""Proposals: store, list, accept, reject, accept-all, expire, and the row writers behind `accept`.

The confirm gate (pattern from Momentum's `services/proposals.py`): a model or the planner only ever creates
`proposals` rows. A real record is written only by `accept`, inside ONE `BEGIN IMMEDIATE` transaction that first
decides the proposal (a conditional update, so a double click cannot accept twice) and then writes the rows with
`origin='llm'`, `origin_proposal_id` and an `audit_log` row (actor `user_confirmed_proposal`). If any write fails the
decision rolls back with it and the proposal stays open. The database triggers (`unconfirmed proposal`) are the second
line of defence and must never fire in normal use.

Edits are the person's own words and replace the model's text field by field (only the fields the proposal has).
Weekly plans and activity steps (origin `plan`) are accepted through `services.plans`, which re-checks the guideline
rules; `accept` delegates to it so the UI has one accept path.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from vitalis.db import plan_repo, repo
from vitalis.db.connection import write_tx
from vitalis.services import logs

__all__ = [
    "DEFAULT_EXPIRY_S",
    "AcceptAllRefused",
    "AcceptAllState",
    "AcceptResult",
    "AlreadyDecided",
    "NeedsAnswer",
    "Proposal",
    "ProposalError",
    "UnsupportedProposal",
    "accept",
    "accept_all",
    "accept_all_state",
    "create_proposal",
    "expire_batches",
    "get_proposal",
    "list_proposals",
    "new_batch_id",
    "reject",
    "unconfirmed_llm_rows",
]

DEFAULT_EXPIRY_S = 72 * 3600
"""Open proposals older than this are expired by `expire_batches` (an assumption: the plan only says 'batch expiry')."""
_FLAG_KEYS = ("injection", "safety_cards", "low_confidence")
_MAX_EDIT = 500
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")

EDITABLE: dict[str, frozenset[str]] = {
    "symptom": frozenset({"symptom_as_stated", "body_site_as_stated", "severity_as_stated", "onset_text", "duration_text"}),  # noqa: E501
    "meal": frozenset({"meal_text", "items_as_stated", "portion_as_stated"}),
    "exercise": frozenset({"activity_as_stated", "duration_text"}),
    "sleep": frozenset({"bed_text", "wake_text", "duration_text", "quality_as_stated", "night_of"}),
    "mood": frozenset({"mood_as_stated"}),
    "vital": frozenset({"measure_kind", "value_as_stated", "unit_as_stated"}),
    "lab": frozenset({"analyte_as_printed", "value_as_printed", "unit_as_printed", "range_as_printed", "flag_as_printed"}),  # noqa: E501
    "goal": frozenset({"text"}),
    "issue": frozenset({"text"}),
    "condition": frozenset({"text"}),
    "medication": frozenset({"text", "kind"}),
    "diet_note": frozenset({"text", "kind"}),
    "clinician_question": frozenset({"text"}),
}  # fmt: skip
_LIST_FIELDS = frozenset({"items_as_stated", "portion_as_stated"})
_MEASURE_KINDS = frozenset({"bp", "heart_rate", "temperature", "glucose", "weight", "spo2", "other"})


class ProposalError(Exception):
    """A proposal cannot be accepted (or found); nothing was changed."""


class AlreadyDecided(ProposalError):
    """The proposal is not open any more (accepted, edited, rejected or expired)."""


class NeedsAnswer(ProposalError):
    """A field only the person can supply is still missing."""

    def __init__(self, fields: list[str]) -> None:
        super().__init__("Answer first: " + ", ".join(fields))
        self.fields = tuple(fields)


class UnsupportedProposal(ProposalError):
    """No writer exists for this kind of proposal yet."""


class AcceptAllRefused(ProposalError):
    def __init__(self, reasons: tuple[str, ...]) -> None:
        super().__init__("Accept all is not allowed for this batch: " + ", ".join(reasons))
        self.reasons = reasons


@dataclass(frozen=True, slots=True)
class Proposal:
    id: int
    batch_id: str
    capture_id: int | None
    origin: str
    kind: str
    payload: dict[str, Any]
    source_quote: str
    span: tuple[int, int] | None
    confidence: float | None
    flags: dict[str, Any]
    status: str
    llm_call_id: int | None
    created_utc: int
    decided_utc: int | None


@dataclass(frozen=True, slots=True)
class AcceptResult:
    proposal_id: int
    status: str
    created: dict[str, list[int]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AcceptAllState:
    allowed: bool
    reasons: tuple[str, ...] = ()


def new_batch_id() -> str:
    return uuid.uuid4().hex


def _to_proposal(row: sqlite3.Row) -> Proposal:
    span = (
        (row["span_start"], row["span_end"]) if row["span_start"] is not None and row["span_end"] is not None else None
    )
    return Proposal(
        id=row["id"], batch_id=row["batch_id"], capture_id=row["capture_id"], origin=row["origin"], kind=row["kind"],
        payload=json.loads(row["payload_json"]), source_quote=row["source_quote"], span=span,
        confidence=row["confidence"], flags=json.loads(row["flags_json"]) if row["flags_json"] else {},
        status=row["status"], llm_call_id=row["llm_call_id"], created_utc=row["created_utc"],
        decided_utc=row["decided_utc"],
    )  # fmt: skip


def get_proposal(conn: sqlite3.Connection, proposal_id: int) -> Proposal | None:
    row = repo.get_row(conn, "proposals", proposal_id)
    return None if row is None else _to_proposal(row)


def list_proposals(
    conn: sqlite3.Connection, *, status: str | None = None, batch_id: str | None = None,
    capture_id: int | None = None, kind: str | None = None, origin: str | None = None,
) -> list[Proposal]:  # fmt: skip
    where = {k: v for k, v in (("status", status), ("batch_id", batch_id), ("capture_id", capture_id), ("kind", kind),
                               ("origin", origin)) if v is not None}  # fmt: skip
    return [_to_proposal(r) for r in repo.list_rows(conn, "proposals", where=where)]


def create_proposal(
    conn: sqlite3.Connection, now_utc: int, *, batch_id: str, origin: str, kind: str, payload: Mapping[str, Any],
    source_quote: str, capture_id: int | None = None, span: tuple[int, int] | None = None,
    confidence: float | None = None, flags: Mapping[str, Any] | None = None, llm_call_id: int | None = None,
) -> int:  # fmt: skip
    """Insert one open proposal (the caller owns the transaction). Writes nothing else."""
    return repo.insert_proposal(
        conn, now_utc, batch_id=batch_id, capture_id=capture_id, origin=origin, kind=kind,
        payload_json=json.dumps(payload, ensure_ascii=False), source_quote=source_quote,
        span_start=None if span is None else span[0], span_end=None if span is None else span[1],
        confidence=confidence, flags_json=json.dumps(dict(flags)) if flags else None, llm_call_id=llm_call_id,
    )  # fmt: skip


# --------------------------------------------------------------------------- edits


def _apply_edits(prop: Proposal, edits: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    payload = dict(prop.payload)
    changed: list[str] = []
    for name, value in (edits or {}).items():
        allowed = EDITABLE.get(prop.kind, frozenset())
        if name not in allowed:
            raise ValueError(f"{name!r} cannot be edited on a {prop.kind} proposal")
        if name in _LIST_FIELDS:
            if not isinstance(value, list) or not value or not all(isinstance(v, str) and v.strip() for v in value):
                raise ValueError(f"{name} must be a list of words")
        elif not isinstance(value, str) or not value.strip() or len(value) > _MAX_EDIT:
            raise ValueError(f"{name} must be 1 to {_MAX_EDIT} characters")
        if name == "night_of" and not _DATE.fullmatch(value):
            raise ValueError("night_of must look like 2027-01-03")
        if name == "measure_kind" and value not in _MEASURE_KINDS:
            raise ValueError("unknown measurement kind")
        if name == "kind" and prop.kind == "medication" and value not in ("prescription", "otc", "supplement"):
            raise ValueError("a medicine is a prescription, otc or supplement")
        if (
            name == "kind"
            and prop.kind == "diet_note"
            and value not in ("note", "preference", "restriction_as_stated", "allergy_as_stated")
        ):
            raise ValueError("unknown diet note kind")
        if payload.get(name) != value:
            payload[name] = value
            changed.append(name)
    if changed:
        payload["edited_fields"] = sorted({*payload.get("edited_fields", []), *changed})
    return payload, changed


# --------------------------------------------------------------------------- writers

Writer = Callable[[sqlite3.Connection, Proposal, dict[str, Any], int, dict[str, Any]], dict[str, list[int]]]


def _capture_row(conn: sqlite3.Connection, prop: Proposal) -> sqlite3.Row | None:
    return None if prop.capture_id is None else repo.get_row(conn, "captures", prop.capture_id)


def _local_now(conn: sqlite3.Connection, prop: Proposal, now_utc: int) -> tuple[datetime, str]:
    cap = _capture_row(conn, prop)
    tz = cap["tz"] if cap is not None else "UTC"
    stamp = cap["created_utc"] if cap is not None else now_utc
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        zone, tz = ZoneInfo("UTC"), "UTC"
    return datetime.fromtimestamp(stamp, UTC).astimezone(zone), tz


def _base(prop: Proposal, tz: str) -> dict[str, Any]:
    return {"original_text": prop.source_quote, "tz": tz, "origin": "llm", "origin_proposal_id": prop.id}


def _audit(
    conn: sqlite3.Connection, now_utc: int, table: str, row_id: int, prop: Proposal, diff: Mapping[str, Any]
) -> None:
    repo.write_audit(conn, now_utc, table_name=table, row_id=row_id, action="insert", actor="user_confirmed_proposal",
                     proposal_id=prop.id, diff=diff)  # fmt: skip


def _single(conn: sqlite3.Connection, table: str, values: Mapping[str, Any], prop: Proposal, now_utc: int,
            tz: str) -> dict[str, list[int]]:  # fmt: skip
    rid = repo.insert_row(conn, table, {**_base(prop, tz), **values}, now_utc=now_utc)
    _audit(conn, now_utc, table, rid, prop, {"kind": prop.kind})
    return {table: [rid]}


def _notes(*pairs: tuple[str, str | None]) -> str | None:
    lines = [f"{label}: {value}" for label, value in pairs if value]
    return "\n".join(lines) or None


def _w_symptom(
    conn: sqlite3.Connection, prop: Proposal, p: dict[str, Any], now_utc: int, ctx: dict[str, Any]
) -> dict[str, list[int]]:
    sev_text = p.get("severity_as_stated")
    severity = logs.parse_scale(sev_text, 0, 10)
    values = {
        "symptom_as_stated": p["symptom_as_stated"], "body_site_as_stated": p.get("body_site_as_stated"),
        "severity": severity, "onset_precision": "unknown" if p.get("onset_text") else None,
        "duration_text": p.get("duration_text"),
        "notes": _notes(("Onset as stated", p.get("onset_text")),
                        ("Severity as stated", None if severity is not None else sev_text)),
    }  # fmt: skip
    return _single(conn, "symptom_log", values, prop, now_utc, ctx["tz"])


def _w_meal(
    conn: sqlite3.Connection, prop: Proposal, p: dict[str, Any], now_utc: int, ctx: dict[str, Any]
) -> dict[str, list[int]]:
    items = list(p.get("items_as_stated") or [])
    portions = list(p.get("portion_as_stated") or [])
    meal_text = p.get("meal_text") or ", ".join(items)
    mid = repo.insert_row(
        conn, "diet_log",
        {**_base(prop, ctx["tz"]), "meal_text": meal_text, "eaten_local": ctx["local"].strftime("%Y-%m-%dT%H:%M")},
        now_utc=now_utc,
    )  # fmt: skip
    for i, item in enumerate(items):
        repo.insert_row(conn, "diet_items", {"diet_log_id": mid, "item_as_stated": item,
                                              "portion_as_stated": portions[i] if i < len(portions) else None})  # fmt: skip  # noqa: E501
    _audit(conn, now_utc, "diet_log", mid, prop, {"kind": "meal", "items": len(items)})
    return {"diet_log": [mid]}


def _w_exercise(
    conn: sqlite3.Connection, prop: Proposal, p: dict[str, Any], now_utc: int, ctx: dict[str, Any]
) -> dict[str, list[int]]:
    minutes = logs.parse_duration_min(p.get("duration_text"))
    values = {"activity_as_stated": p["activity_as_stated"], "duration_min": minutes,
              "notes": _notes(("Duration as stated", None if minutes is not None else p.get("duration_text")))}  # fmt: skip  # noqa: E501
    return _single(conn, "activity_log", values, prop, now_utc, ctx["tz"])


def _w_sleep(
    conn: sqlite3.Connection, prop: Proposal, p: dict[str, Any], now_utc: int, ctx: dict[str, Any]
) -> dict[str, list[int]]:
    local: datetime = ctx["local"]
    night = p.get("night_of") or (local.date() - timedelta(days=1 if local.hour < 12 else 0)).isoformat()
    bed, wake = logs.parse_clock(p.get("bed_text")), logs.parse_clock(p.get("wake_text"))
    quality = logs.parse_scale(p.get("quality_as_stated"), 1, 5)
    values = {
        "night_of": night, "bed_local": bed, "wake_local": wake, "quality": quality,
        "notes": _notes(("Bedtime as stated", None if bed else p.get("bed_text")),
                        ("Wake time as stated", None if wake else p.get("wake_text")),
                        ("Duration as stated", p.get("duration_text")),
                        ("Quality as stated", None if quality is not None else p.get("quality_as_stated"))),
    }  # fmt: skip
    return _single(conn, "sleep_log", values, prop, now_utc, ctx["tz"])


def _w_mood(
    conn: sqlite3.Connection, prop: Proposal, p: dict[str, Any], now_utc: int, ctx: dict[str, Any]
) -> dict[str, list[int]]:
    values = {"mood_as_stated": p["mood_as_stated"], "logged_local": ctx["local"].strftime("%Y-%m-%dT%H:%M")}
    return _single(conn, "mood_log", values, prop, now_utc, ctx["tz"])


def _w_vital(
    conn: sqlite3.Connection, prop: Proposal, p: dict[str, Any], now_utc: int, ctx: dict[str, Any]
) -> dict[str, list[int]]:
    value = p["value_as_stated"]
    bp = re.fullmatch(r"\s*(\d{2,3})\s*/\s*(\d{2,3})\s*", value) if p["measure_kind"] == "bp" else None
    number, _cmp = logs.parse_value(value)
    values = {
        "kind": p["measure_kind"], "value_as_stated": value, "systolic": int(bp.group(1)) if bp else None,
        "diastolic": int(bp.group(2)) if bp else None, "value_num": number, "unit_as_stated": p.get("unit_as_stated"),
        "measured_local": ctx["local"].strftime("%Y-%m-%dT%H:%M"),
    }  # fmt: skip
    return _single(conn, "measurements", values, prop, now_utc, ctx["tz"])


def _source_doc(conn: sqlite3.Connection, prop: Proposal, now_utc: int) -> int | None:
    cap = _capture_row(conn, prop)
    if cap is None or not cap["is_paste"]:
        return None
    digest = hashlib.sha256(cap["raw_text"].encode()).hexdigest()
    row = conn.execute("SELECT id FROM source_docs WHERE sha256=?", (digest,)).fetchone()
    if row is not None:
        return int(row["id"])
    return repo.insert_row(conn, "source_docs", {"kind": "lab_report", "text": cap["raw_text"], "sha256": digest},
                           now_utc=now_utc)  # fmt: skip


def _w_lab(
    conn: sqlite3.Connection, prop: Proposal, p: dict[str, Any], now_utc: int, ctx: dict[str, Any]
) -> dict[str, list[int]]:
    number, comparator = logs.parse_value(p["value_as_printed"])
    values = {
        "analyte_as_printed": p["analyte_as_printed"], "value_as_printed": p["value_as_printed"],
        "value_num": number, "comparator": comparator, "unit_as_printed": p.get("unit_as_printed"),
        "range_as_printed": p.get("range_as_printed"), "flag_as_printed": p.get("flag_as_printed"),
        "source_doc_id": _source_doc(conn, prop, now_utc),
    }  # fmt: skip
    return _single(conn, "lab_results", values, prop, now_utc, ctx["tz"])


def _w_goal(
    conn: sqlite3.Connection, prop: Proposal, p: dict[str, Any], now_utc: int, ctx: dict[str, Any]
) -> dict[str, list[int]]:
    return _single(conn, "goals", {"statement": p["text"][:300]}, prop, now_utc, ctx["tz"])


def _w_issue(
    conn: sqlite3.Connection, prop: Proposal, p: dict[str, Any], now_utc: int, ctx: dict[str, Any]
) -> dict[str, list[int]]:
    text = p["text"]
    return _single(conn, "issues", {"title": text[:200], "description_as_stated": text if len(text) > 200 else None},
                   prop, now_utc, ctx["tz"])  # fmt: skip


def _w_condition(
    conn: sqlite3.Connection, prop: Proposal, p: dict[str, Any], now_utc: int, ctx: dict[str, Any]
) -> dict[str, list[int]]:
    return _single(conn, "conditions", {"name_as_stated": p["text"]}, prop, now_utc, ctx["tz"])


def _w_medication(
    conn: sqlite3.Connection, prop: Proposal, p: dict[str, Any], now_utc: int, ctx: dict[str, Any]
) -> dict[str, list[int]]:
    return _single(conn, "medications", {"name_as_stated": p["text"], "kind": p["kind"]}, prop, now_utc, ctx["tz"])


def _w_diet_note(
    conn: sqlite3.Connection, prop: Proposal, p: dict[str, Any], now_utc: int, ctx: dict[str, Any]
) -> dict[str, list[int]]:
    return _single(conn, "diet_notes", {"kind": p.get("kind") or "note", "body": p["text"][:2000]}, prop, now_utc,
                   ctx["tz"])  # fmt: skip


def _w_question(
    conn: sqlite3.Connection, prop: Proposal, p: dict[str, Any], now_utc: int, ctx: dict[str, Any]
) -> dict[str, list[int]]:
    values = {
        "question": p["text"][:300],
        "based_on_json": json.dumps(p.get("based_on")) if p.get("based_on") else None,
    }
    rid = repo.insert_row(conn, "clinician_questions", {"origin": "llm", "origin_proposal_id": prop.id, **values},
                          now_utc=now_utc)  # fmt: skip
    _audit(conn, now_utc, "clinician_questions", rid, prop, {"kind": prop.kind})
    return {"clinician_questions": [rid]}


_WRITERS: dict[str, Writer] = {
    "symptom": _w_symptom, "meal": _w_meal, "exercise": _w_exercise, "sleep": _w_sleep, "mood": _w_mood,
    "vital": _w_vital, "lab": _w_lab, "goal": _w_goal, "issue": _w_issue, "condition": _w_condition,
    "medication": _w_medication, "diet_note": _w_diet_note, "clinician_question": _w_question,
}  # fmt: skip


def _missing_answers(prop: Proposal, payload: Mapping[str, Any]) -> list[str]:
    return ["kind"] if prop.kind == "medication" and not payload.get("kind") else []


# --------------------------------------------------------------------------- accept / reject


def _accept_in_tx(
    conn: sqlite3.Connection, proposal_id: int, now_utc: int, edits: Mapping[str, Any] | None
) -> AcceptResult:
    prop = get_proposal(conn, proposal_id)
    if prop is None:
        raise ProposalError(f"no proposal {proposal_id}")
    if prop.status != "proposed":
        raise AlreadyDecided(f"proposal {proposal_id} is already {prop.status}")
    writer = _WRITERS.get(prop.kind)
    if writer is None:
        raise UnsupportedProposal(f"cannot accept a {prop.kind} proposal yet")
    payload, changed = _apply_edits(prop, edits)
    missing = _missing_answers(prop, payload)
    if missing:
        raise NeedsAnswer(missing)
    status = "edited" if changed else "accepted"
    if changed:
        repo.update_row(conn, "proposals", proposal_id, {"payload_json": json.dumps(payload, ensure_ascii=False)})
    if not repo.decide_proposal(conn, proposal_id, status, now_utc):  # type: ignore[arg-type]
        raise AlreadyDecided(f"proposal {proposal_id} is already decided")
    local, tz = _local_now(conn, prop, now_utc)
    try:
        created = writer(conn, prop, payload, now_utc, {"local": local, "tz": tz})
    except sqlite3.IntegrityError as exc:
        if "UNIQUE" in str(exc):
            raise ProposalError("An entry for that already exists; edit the proposal or the existing entry.") from exc
        raise
    return AcceptResult(proposal_id, status, created)


def _accept_plan(
    conn: sqlite3.Connection, proposal_id: int, now_utc: int, edits: Mapping[str, Any] | None
) -> AcceptResult:
    from vitalis.services import plans

    if edits:
        raise ValueError("a plan proposal cannot be edited; accept it or reject it")
    try:
        created = plans.accept_proposal(conn, proposal_id, now_utc=now_utc)
    except plan_repo.ProposalNotOpenError as exc:
        raise AlreadyDecided(str(exc)) from exc
    return AcceptResult(proposal_id, "accepted", created)


def accept(
    conn: sqlite3.Connection, proposal_id: int, *, now_utc: int, edits: Mapping[str, Any] | None = None
) -> AcceptResult:
    """Accept (or accept with edits) one open proposal and write its rows, all in one transaction."""
    row = repo.get_row(conn, "proposals", proposal_id)
    if row is not None and row["origin"] == "plan":
        return _accept_plan(conn, proposal_id, now_utc, edits)
    with write_tx(conn):
        return _accept_in_tx(conn, proposal_id, now_utc, edits)


def reject(conn: sqlite3.Connection, proposal_id: int, *, now_utc: int) -> bool:
    """Reject an open proposal. Writes nothing else. False when it was already decided."""
    with write_tx(conn):
        return repo.decide_proposal(conn, proposal_id, "rejected", now_utc)


def accept_all_state(conn: sqlite3.Connection, batch_id: str) -> AcceptAllState:
    """Accept-all only for a clean batch: nothing pasted, nothing flagged, nothing waiting for an answer."""
    open_ = list_proposals(conn, batch_id=batch_id, status="proposed")
    if not open_:
        return AcceptAllState(False, ("empty",))
    reasons: set[str] = set()
    for p in open_:
        if p.origin == "plan":
            reasons.add("plan")
        if p.flags.get("paste"):
            reasons.add("paste")
        if any(p.flags.get(k) for k in _FLAG_KEYS):
            reasons.add("flagged")
        if _missing_answers(p, p.payload):
            reasons.add("unanswered")
    return AcceptAllState(not reasons, tuple(sorted(reasons)))


def accept_all(conn: sqlite3.Connection, batch_id: str, *, now_utc: int) -> list[AcceptResult]:
    """Accept every open proposal of a batch in one transaction (all or nothing), if the batch allows it."""
    state = accept_all_state(conn, batch_id)
    if not state.allowed:
        raise AcceptAllRefused(state.reasons)
    with write_tx(conn):
        return [
            _accept_in_tx(conn, p.id, now_utc, None) for p in list_proposals(conn, batch_id=batch_id, status="proposed")
        ]


def expire_batches(conn: sqlite3.Connection, *, now_utc: int, max_age_s: int = DEFAULT_EXPIRY_S) -> int:
    """Expire open proposals older than `max_age_s`. Writes nothing else. Returns how many were expired."""
    cutoff = now_utc - max_age_s
    expired = 0
    with write_tx(conn):
        for row in repo.list_rows(conn, "proposals", where={"status": "proposed"}):
            if row["created_utc"] <= cutoff and repo.decide_proposal(conn, row["id"], "expired", now_utc):
                expired += 1
    return expired


def unconfirmed_llm_rows(conn: sqlite3.Connection) -> int:
    """Rows that are model-originated or cite a proposal that is not accepted/edited, plus rows audited as a confirmed
    write that carry no proposal. Must be 0."""
    total = sum(len(ids) for ids in repo.llm_rows_without_accepted_proposal(conn).values())
    for table in sorted(repo.TABLES):
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if {"origin_proposal_id", "origin"} <= cols and table != "audit_log":
            total += int(conn.execute(
                f"SELECT count(*) FROM {table} t WHERE t.origin_proposal_id IS NULL AND t.id IN"  # noqa: S608
                " (SELECT row_id FROM audit_log WHERE table_name=? AND actor='user_confirmed_proposal')",
                (table,),
            ).fetchone()[0])  # fmt: skip
    return total
