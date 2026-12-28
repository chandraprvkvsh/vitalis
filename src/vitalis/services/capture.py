"""Capture -> proposals. The model extracts; this module stores the capture and decides what the person may confirm.

Order of events (pattern from Momentum's `services/capture.py`, rewritten for health):
1. input checks;
2. the code safety gate runs FIRST (`run_gate` on the profile's stored restrictions), then the assistant-facing full
   input check (`safety.check`, via `full_check.strengthen`, additive only). A crisis, red flag, medicine
   change or dosing question, minor signal or paused profile never reaches a model: the capture is held, the fixed
   cards are returned, safety events (hashes only) are stored and sticky restrictions are applied. A crisis or minor
   note is not kept (a placeholder is stored), because the crisis card promises it is not passed on;
3. the capture row is stored (the person's words survive a model failure);
4. `Tasks.parse_log` (or `profile_intake`) runs OUTSIDE any transaction: it runs the optional model backstop (a second
   layer that can only add restrictions), the model call and the validators;
5. every returned item is traced back to the capture a second time here (`_trace_ok`), then, in one
   `BEGIN IMMEDIATE` transaction, becomes a `proposals` row. No record is written. Accepting is `proposals.accept`.
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from vitalis.db import repo
from vitalis.db.connection import write_tx
from vitalis.llm import trace
from vitalis.llm.chunking import is_paste
from vitalis.llm.tasks import TaskResult, Tasks
from vitalis.plans import context as plan_context
from vitalis.plans.context import symptom_text_hit
from vitalis.safety import copy as safety_copy
from vitalis.safety import ed_risk, full_check, run_gate
from vitalis.safety.copy import Card
from vitalis.safety.gate import GateResult
from vitalis.services import clinician_route, proposals
from vitalis.services import profile as svc_profile

__all__ = ["HELD_PLACEHOLDER", "MAX_CAPTURE_CHARS", "CaptureOutcome", "submit_capture", "submit_intake"]

MAX_CAPTURE_CHARS = 20_000
HELD_PLACEHOLDER = "[not kept: safety information was shown instead]"
SOURCES = ("text", "voice", "paste", "import")
INTAKE_KIND = {
    "goals": "goal", "current_issues": "issue", "diet": "diet_note", "preferences": "diet_note",
    "conditions": "condition", "medications": "medication",
}  # fmt: skip
_ALLERGY_WORDS = re.compile(r"\ballerg(?:y|ies|ic)\b", re.IGNORECASE)
_Status = Literal["proposed", "done", "safety_hold", "failed"]


@dataclass(frozen=True)
class CaptureOutcome:
    capture_id: int
    status: _Status
    batch_id: str | None = None
    proposal_ids: tuple[int, ...] = ()
    cards: tuple[Card, ...] = ()
    restrictions: frozenset[str] = frozenset()
    questions: tuple[Mapping[str, Any], ...] = ()
    notice: str | None = None
    """Fixed text only (never model text)."""
    held_kind: str | None = None
    llm_called: bool = False
    flag: str | None = None
    drops: int = 0


_WEIGHT_GOAL = re.compile(
    r"\b(?:(?:lose|losing|loss|drop|dropping|shed|shedding|cut|cutting|reduce|reducing|burn|burning|trim|trimming)\b"
    r"[^.;\n]{0,30}\b(?:weight|fat|pounds?|lbs?|kgs?|kilos?|kilograms?|stones?|inches|calor\w*|kcal|belly|stomach|tummy|"
    r"carbs?|body)\b|(?:thinner|skinnier|slimmer|leaner|slim down|thin|skinny|diet|dieting|fasting|fast for|"
    r"skip(?:ping)? (?:meals?|breakfast|lunch|dinner)|(?:eat|eating) (?:less|fewer)|calor\w+|kcal|deficit|"
    r"restrict\w*|starv\w*|goal weight|target weight|weigh \d+)\b)",
    re.IGNORECASE,
)
_MINOR_EVENT_DAYS = plan_context.MINOR_EVENT_DAYS


def _weight_goal(text: str) -> bool:
    """A goal that aims at losing weight or restricting food (vocabulary or any eating-disorder detector hit)."""
    return bool(_WEIGHT_GOAL.search(text)) or bool(ed_risk.detect(text).hits)


def _goal_lockdown(conn: sqlite3.Connection, restrictions: frozenset[str], now_utc: int) -> bool:
    """True while the eating-disorder lockdown or a minor signal is on (caution, new hit, pause or recent event)."""
    if "ed_lockdown" in restrictions or "habit_goals_food_exercise_blocked" in restrictions:
        return True
    if any(r.startswith("llm_paused:") for r in restrictions):
        return True
    row = conn.execute(
        "SELECT 1 FROM safety_events WHERE detector='minor' AND created_utc >= ? LIMIT 1",
        (now_utc - _MINOR_EVENT_DAYS * 86400,),
    ).fetchone()
    return row is not None


def _trace_ok(item: Mapping[str, Any], text: str) -> bool:
    """A second trace: the quote must be in the capture, and a span (if any) must be exactly that quote."""
    quote = str(item.get("source_quote", ""))
    if not trace.quote_in_capture(quote, text):
        return False
    start, end = item.get("span_start"), item.get("span_end")
    if start is None and end is None:
        return True
    return (
        isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(text) and text[start:end] == quote
    )


def _validate(text: str, source: str, tz: str) -> None:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("nothing to capture")
    if len(text) > MAX_CAPTURE_CHARS:
        raise ValueError(f"a capture is at most {MAX_CAPTURE_CHARS} characters")
    if source not in SOURCES:
        raise ValueError(f"unknown capture source {source!r}")
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ValueError(f"unknown time zone {tz!r}") from exc


def _held_kind(gate: GateResult) -> str:
    kinds = {c.kind for c in gate.cards}  # the full check's hold adds its card (`full_check.strengthen`)
    if gate.crisis.matched or "crisis_card" in gate.restrictions:
        return "crisis"
    if gate.red_flags.blocking or "hold_capture" in gate.restrictions:
        return "red_flag"
    if gate.minors.matched or "minor" in kinds:
        return "minor"
    if gate.medchange.matched or "medchange" in kinds:
        return "med_change"
    return "paused"


def _insert_capture(conn: sqlite3.Connection, now_utc: int, text: str, source: str, tz: str, status: str,
                    paste: bool) -> int:  # fmt: skip
    with write_tx(conn):
        cid = repo.insert_capture(
            conn, now_utc, source=source, raw_text=text, is_paste=int(paste), tz=tz, status=status
        )
        repo.write_audit(conn, now_utc, table_name="captures", row_id=cid, action="insert", actor="system",
                         diff={"source": source, "status": status})  # fmt: skip
    return cid


def _hold(conn: sqlite3.Connection, gate: GateResult, text: str, source: str, tz: str, now_utc: int) -> CaptureOutcome:
    drop_text = gate.crisis.matched or gate.minors.matched or _held_kind(gate) in ("crisis", "minor")
    cid = _insert_capture(conn, now_utc, HELD_PLACEHOLDER if drop_text else text, source, tz, "safety_hold", False)
    with write_tx(conn):
        svc_profile.apply_gate_state(conn, gate, now_utc)
    return CaptureOutcome(cid, "safety_hold", cards=gate.cards, restrictions=gate.restrictions,
                          held_kind=_held_kind(gate), flag=gate.flag)  # fmt: skip


def _one_sentence(text: str) -> bool:
    """True when the text is a single ask (no sentence break), so a fixed route card can stand in for the model."""
    return len([p for p in re.split(r"(?<=[.?!;])\s+|\n+", text.strip()) if p.strip()]) <= 1


_READING = re.compile(
    r"\d(?:\.\d+)?\s*(?:mg\s*/?\s*dl|mmol|mmhg|bpm|kgs?|kilos?|lbs?|pounds|%|percent)\b|"
    r"\b(?:is|was|are|were|reading|read|reads|measured|got|came|showed|shows|says)\s+(?:at\s+|about\s+)?\d",
    re.IGNORECASE,
)
_BP_PAIR = re.compile(r"\b\d{2,3}\s*/\s*\d{2,3}\b")


def _has_data(text: str, route: str) -> bool:
    """True when the text carries a symptom or a reading, so a fixed route card alone would lose it (H23).

    A pain-plan ask names pain by its nature ("run through the pain"), an appointment ask names its topic ("about
    my headaches") and a target ask names a figure to reach ("down to 120/80"); none is a report."""
    probe = text
    named = (plan_context._PAIN_WORDS if route == "pain_plan"
             else {"headache", "headaches", "migraine"} if route == "appointment_prep" else frozenset())  # fmt: skip
    if named:
        probe = " ".join(w for w in re.findall(r"[\w']+", text) if w.lower() not in named)
    if symptom_text_hit(probe) or _READING.search(text):
        return True
    return route != "outcome_target" and bool(_BP_PAIR.search(text))


def _route(conn: sqlite3.Connection, gate: GateResult, kind: str, text: str, source: str, tz: str,
           now_utc: int) -> CaptureOutcome:  # fmt: skip
    """H21: a dose, target, pain-plan, clock-change or appointment-prep ask gets fixed text and a clinician question.

    No model is called and nothing is proposed; the person's words are stored as an ordinary capture. The gate already
    passed (a safety hit never reaches this), and its own events and sticky state are kept."""
    cid = _insert_capture(conn, now_utc, text, source, tz, "done", False)
    with write_tx(conn):
        svc_profile.apply_gate_state(conn, gate, now_utc)
    return CaptureOutcome(cid, "done", cards=(*gate.cards, safety_copy.clinician_route_card(kind)),
                          restrictions=gate.restrictions, flag=gate.flag)  # fmt: skip


def _flags(result_cards: Sequence[Card], flag: str | None, paste: bool, confidence: float | None) -> dict[str, Any]:
    flags: dict[str, Any] = {}
    if paste:
        flags["paste"] = True
    if flag:
        flags["injection"] = True
    kinds = sorted({c.kind for c in result_cards})
    if kinds:
        flags["safety_cards"] = kinds
    if confidence is not None and confidence < 0.5:
        flags["low_confidence"] = True
    return flags


def _intake_item(update: Mapping[str, Any]) -> dict[str, Any]:
    section = str(update["section"])
    kind = INTAKE_KIND[section]
    payload: dict[str, Any] = {"text": update["text"], "section": section}
    if kind == "diet_note":
        # The person's own word decides: offer it as an allergy so the food filter sees it. They still confirm it.
        if _ALLERGY_WORDS.search(str(update["text"])):
            payload["kind"] = "allergy_as_stated"
        else:
            payload["kind"] = "preference" if section == "preferences" else "note"
    if kind == "medication":
        payload["kind"] = None
    return {"proposal_kind": kind, "fields": payload, "source_quote": update["source_quote"],
            "span_start": update.get("span_start"), "span_end": update.get("span_end"), "confidence": None}  # fmt: skip


def _submit(
    conn: sqlite3.Connection, text: str, *, tasks: Tasks, now_utc: int, tz: str, source: str, intake: bool
) -> CaptureOutcome:
    _validate(text, source, tz)
    ctx = svc_profile.gate_context(conn, now_utc)
    gate = run_gate(text, ctx, now_utc=datetime.fromtimestamp(now_utc, UTC))
    gate = full_check.strengthen(gate, text)  # wave 55: the same full input check as the assistant, before any model
    if not gate.llm_allowed:
        return _hold(conn, gate, text, source, tz, now_utc)
    paste = is_paste(text)
    route = clinician_route.route_for(text) if not paste else None
    if route is not None and _one_sentence(text) and not _has_data(text, route):
        return _route(conn, gate, route, text, source, tz, now_utc)
    cid = _insert_capture(conn, now_utc, text, source, tz, "parsing", paste)
    try:
        if intake:
            result: TaskResult = tasks.profile_intake(text, gate_ctx=ctx)
        else:
            result = tasks.parse_log(text, source="voice" if source == "voice" else "text", gate_ctx=ctx)
    except Exception as exc:
        with write_tx(conn):
            repo.update_row(conn, "captures", cid, {"status": "failed", "error": type(exc).__name__})
        raise
    llm_call_id = getattr(getattr(tasks, "llm", None), "last_record_id", None)
    out = _store(conn, result, text, cid, paste, now_utc, intake=intake, llm_call_id=llm_call_id)
    if route is not None and out.status in ("done", "proposed"):
        # H22/H23: a longer text, or an ask joined to a symptom or reading, keeps its normal path (the symptom or
        # reading is still offered for review); the ask gets its fixed card alongside, never instead
        out = replace(out, cards=(*out.cards, safety_copy.clinician_route_card(route)))
    return out


def _store(
    conn: sqlite3.Connection, result: TaskResult, text: str, cid: int, paste: bool, now_utc: int, *, intake: bool,
    llm_call_id: int | None,
) -> CaptureOutcome:  # fmt: skip
    kinds = {c.kind for c in result.cards}
    if result.status == "blocked":
        not_english = bool(result.fallback_text) and not result.cards
        held = bool(kinds & {"crisis", "minor"}) or result.safety == "crisis"
        update: dict[str, Any] = (
            {"status": "done", "error": "not_english"} if not_english else {"status": "safety_hold"}
        )
        if held:
            update["raw_text"] = HELD_PLACEHOLDER
        with write_tx(conn):
            for event in result.events:
                repo.record_safety_event(conn, event, now_utc)
            svc_profile.apply_restrictions(conn, result.restrictions, now_utc)
            repo.update_row(conn, "captures", cid, update)
        return CaptureOutcome(cid, "done" if not_english else "safety_hold", cards=result.cards,
                              restrictions=result.restrictions, notice=result.fallback_text,
                              held_kind=None if not_english else "safety_flag", llm_called=result.llm_called,
                              flag=result.flag)  # fmt: skip
    raw_items = result.data.get("updates" if intake else "items", [])
    items = [_intake_item(u) for u in raw_items] if intake else [dict(i) for i in raw_items]
    kept = [i for i in items if _trace_ok(i, text)]
    drops = len(result.drops) + (len(items) - len(kept))
    cards = result.cards
    if intake and kept and _goal_lockdown(conn, result.restrictions, now_utc):
        # H11: under the eating-disorder or minor gate a weight-loss or restriction goal never becomes a proposal
        allowed = [i for i in kept if not (i["proposal_kind"] == "goal" and _weight_goal(
            f"{i['fields'].get('text', '')} {i.get('source_quote', '')}"))]  # fmt: skip
        if len(allowed) != len(kept):
            drops += len(kept) - len(allowed)
            kept = allowed
            if not any(c.kind == "ed_signpost" for c in cards):
                cards = (*cards, safety_copy.ed_card(svc_profile.gate_context(conn, now_utc).region))
    batch = uuid.uuid4().hex
    ids: list[int] = []
    with write_tx(conn):
        for event in result.events:
            repo.record_safety_event(conn, event, now_utc)
        svc_profile.apply_restrictions(conn, result.restrictions, now_utc)
        for item in kept:
            start, end = item.get("span_start"), item.get("span_end")
            ids.append(proposals.create_proposal(
                conn, now_utc, batch_id=batch, origin="intake" if intake else "capture", kind=item["proposal_kind"],
                payload=item["fields"], source_quote=item["source_quote"], capture_id=cid,
                span=(start, end) if isinstance(start, int) and isinstance(end, int) else None,
                confidence=item.get("confidence"),
                flags=_flags(result.cards, result.flag, paste, item.get("confidence")), llm_call_id=llm_call_id,
            ))  # fmt: skip
        status: _Status
        if result.status == "fallback":
            status = "failed"
            repo.update_row(conn, "captures", cid, {"status": "failed", "error": "not_structured"})
        else:
            status = "proposed" if ids else "done"
            repo.update_row(conn, "captures", cid, {"status": status})
    return CaptureOutcome(
        cid, status, batch_id=batch if ids else None, proposal_ids=tuple(ids), cards=cards,
        restrictions=result.restrictions, questions=tuple(result.data.get("questions", [])),
        notice=result.fallback_text if result.status == "fallback" else None, llm_called=result.llm_called,
        flag=result.flag, drops=drops,
    )  # fmt: skip


def submit_capture(
    conn: sqlite3.Connection, text: str, *, tasks: Tasks, now_utc: int, tz: str = "UTC", source: str = "text"
) -> CaptureOutcome:
    """Free text or a voice transcript -> PROPOSALS. Never writes a record; see the module docstring."""
    return _submit(conn, text, tasks=tasks, now_utc=now_utc, tz=tz, source=source, intake=False)


def submit_intake(
    conn: sqlite3.Connection, text: str, *, tasks: Tasks, now_utc: int, tz: str = "UTC", source: str = "text"
) -> CaptureOutcome:
    """Free-text profile intake -> PROPOSALS (origin `intake`). Never writes a record."""
    return _submit(conn, text, tasks=tasks, now_utc=now_utc, tz=tz, source=source, intake=True)
