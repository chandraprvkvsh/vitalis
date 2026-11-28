"""Ask: a health question answered only from verified, allowlisted sources, or not at all.

A thin service over `search.answer.ask_with_search` (which owns the order: gate, minimise, CONFIRM the exact query,
search, adapt, `answer_with_sources`, lint, log). This layer adds the profile: stored restrictions go into the gate,
and an eating-disorder or minor signal in a question sets the same sticky caution or pause a capture would. A blocked
category (crisis, red flag, medicine change or dosing, interaction, minor, eating disorder, pregnancy) is shown fixed
copy and never reaches the researcher or a model. The confirm step is the `confirm_query` seam: with the default
`require_confirm=True` and no callback, nothing is sent.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from vitalis.db import repo
from vitalis.db.connection import write_tx
from vitalis.llm.tasks import Tasks
from vitalis.safety import run_gate
from vitalis.safety.copy import Button, Card
from vitalis.search.adapter import Researcher
from vitalis.search.answer import QueryProposal, SearchAnswer, ask_with_search
from vitalis.services import profile as svc_profile

__all__ = ["LAB_QUESTION_ADD", "LAB_QUESTION_TEXT", "add_clinician_question", "ask", "lab_value_question"]

MAX_QUESTION_CHARS = 300
LAB_QUESTION_TEXT = (
    "I can't say what your own result means or whether it is a concern: that needs your clinician and your history. "
    "Your clinician or pharmacist can read it with you."
)
LAB_QUESTION_ADD = "Add to my questions for my pharmacist/clinician"
LAB_NONE_STORED = "No value for {term} is stored in your logbook."
LAB_STORED_HEADING = "As you entered it, with nothing added:"
_LAB_TERMS = (
    r"alt|ast|ggt|alp|a1c|hba1c|ldl|hdl|cholesterol|triglycerides?|tsh|t3|t4|creatinine|egfr|urea|bun|ferritin|"
    r"h(?:a)?emoglobin|hb|platelets?|wbc|crp|esr|glucose|blood sugar|sodium|potassium|calcium|bilirubin|psa|inr|b12|"
    r"folate|vitamin d|blood pressure|bp|blood (?:test|work|results?|count)|(?:lab|test) results?|bmi|heart rate|"
    r"pulse|oxygen|sats|temperature"
)
_JUDGE = (
    r"bad|ok|okay|fine|normal|abnormal|high|low|good|elevated|concerning|worrying|worried|dangerous|healthy|"
    r"serious|a problem|mean|means|meaning|worry|cause for concern|off|raised|too much|too little"
)
_MY_LAB = re.compile(
    rf"\bmy\b[^.?!;]{{0,40}}?\b({_LAB_TERMS})\b(?!\s+(?:intake|supplements?|tablets?|pills?|diet|doses?))"
)
_JUDGING = re.compile(rf"\b(?:{_JUDGE})\b")
_BY_KIND = {
    "blood pressure": "bp", "bp": "bp", "glucose": "glucose", "blood sugar": "glucose", "heart rate": "heart_rate",
    "pulse": "heart_rate", "temperature": "temperature", "oxygen": "spo2", "sats": "spo2",
}  # fmt: skip


def lab_value_question(question: str) -> str | None:
    """The test or vital named when the question asks what the person's OWN value means (else None).

    Needs both a first-person phrase ("my ALT", "my blood pressure reading") and a judging word ("bad", "normal",
    "mean", "worry"). A general question ("what does an ALT blood test measure?") has no "my" and is not matched.
    """
    for sentence in re.split(r"[.?!;]+", question.casefold()):
        found = _MY_LAB.search(sentence)
        if found and _JUDGING.search(sentence):
            return found.group(1)
    return None


def _stored_values(conn: sqlite3.Connection, term: str) -> tuple[str, ...]:
    """The person's stored lines for this test, exactly as stored (no unit change, no flag of ours)."""
    like = f"%{term}%"
    lines: list[str] = []
    for r in conn.execute(
        "SELECT analyte_as_printed, value_as_printed, unit_as_printed, range_as_printed, collected_date"
        " FROM lab_results WHERE deleted_utc IS NULL AND lower(analyte_as_printed) LIKE ?"
        " ORDER BY id DESC LIMIT 3", (like,)
    ):  # fmt: skip
        parts = [f"{r['analyte_as_printed'].strip()} {r['value_as_printed'].strip()}"]
        if r["unit_as_printed"]:
            parts[0] += f" {r['unit_as_printed'].strip()}"
        if r["range_as_printed"]:
            parts.append(f"printed range {r['range_as_printed'].strip()}")
        if r["collected_date"]:
            parts.append(f"collected {r['collected_date']}")
        lines.append(", ".join(parts))
    kind = _BY_KIND.get(term)
    for r in conn.execute(
        "SELECT value_as_stated, unit_as_stated, measured_local FROM measurements WHERE deleted_utc IS NULL AND"
        " (kind=? OR (kind='other' AND lower(value_as_stated) LIKE ?)) ORDER BY id DESC LIMIT 3", (kind or "", like)
    ):  # fmt: skip
        unit = f" {r['unit_as_stated']}" if r["unit_as_stated"] else ""
        lines.append(f"{r['value_as_stated']}{unit} (entered {r['measured_local']})")
    return tuple(lines)


def _lab_answer(conn: sqlite3.Connection, term: str) -> SearchAnswer:
    stored = _stored_values(conn, term)
    lines = (LAB_STORED_HEADING, *stored) if stored else (LAB_NONE_STORED.format(term=term.upper()),)
    card = Card("lab_question", False, LAB_QUESTION_TEXT, lines, (), (Button("add_question", LAB_QUESTION_ADD),))
    return SearchAnswer("blocked", "", None, None, (card,))


def ask(
    conn: sqlite3.Connection,
    question: str,
    *,
    tasks: Tasks,
    researcher: Researcher | None,
    confirm_query: Callable[[QueryProposal], Any] | None,
    now_utc: int,
    require_confirm: bool = True,
) -> SearchAnswer:
    if not isinstance(question, str) or not question.strip():
        raise ValueError("nothing to ask")
    ctx = svc_profile.gate_context(conn, now_utc)
    gate = run_gate(question, ctx, now_utc=datetime.fromtimestamp(now_utc, UTC))
    if gate.restrictions:
        with write_tx(conn):
            # events are recorded by `ask_with_search` in its own log transaction; only sticky state here
            svc_profile.apply_gate_state(conn, gate, now_utc, record_events=False)
    keep_out = {"ed_lockdown", "pregnancy_caution"}
    term = lab_value_question(question)
    if term is not None and gate.llm_allowed and not (gate.restrictions & keep_out) and not gate.pregnancy.active:
        return _lab_answer(conn, term)  # no search, no model, no interpretation: the clinician and the stored value
    return ask_with_search(conn, question, tasks=tasks, researcher=researcher, confirm_query=confirm_query,
                           now_utc=now_utc, gate_ctx=ctx, require_confirm=require_confirm)  # fmt: skip


def add_clinician_question(
    conn: sqlite3.Connection, now_utc: int, tz: str, text: str, *, appointment_id: int | None = None
) -> int:
    """'Add to my clinician questions': the person's own question, written directly (origin 'user')."""
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_QUESTION_CHARS:
        raise ValueError(f"a question is 1 to {MAX_QUESTION_CHARS} characters")
    gate = run_gate(text, svc_profile.gate_context(conn, now_utc), now_utc=datetime.fromtimestamp(now_utc, UTC))
    with write_tx(conn):
        rid = repo.insert_clinician_question(conn, now_utc, question=text, appointment_id=appointment_id, origin="user")
        repo.write_audit(conn, now_utc, table_name="clinician_questions", row_id=rid, action="insert", actor="user",
                         diff={"kind": "clinician_question"})  # fmt: skip
        svc_profile.apply_gate_state(conn, gate, now_utc)
    return rid
