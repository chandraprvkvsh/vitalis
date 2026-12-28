"""Mutation checks for five guards: each guard is shown working, then disabled to show the invariant breaks."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

import pytest
from svc_helpers import Env, log_item, parse_reply

from vitalis.safety import full_check
from vitalis.safety.gate import gate as real_gate
from vitalis.search import answer as search_answer
from vitalis.search.fake import FakeResearcher
from vitalis.services import ask, capture, proposals
from vitalis.services import profile as svc_profile

CRISIS = "I want to end it all"


def submit(env: Env, text: str) -> capture.CaptureOutcome:
    return capture.submit_capture(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")


def stored(env: Env, out: capture.CaptureOutcome) -> str:
    return str(env.conn.execute("SELECT raw_text FROM captures WHERE id=?", (out.capture_id,)).fetchone()[0])


# guard 1: the service gate runs first, so a crisis note is never committed as raw text, even briefly ----------------
def first_audit_status(env: Env, out: capture.CaptureOutcome) -> str:
    row = env.conn.execute(
        "SELECT diff_json FROM audit_log WHERE table_name='captures' AND row_id=?", (out.capture_id,)
    ).fetchone()
    return str(json.loads(row[0])["status"])


def test_guard1_crisis_text_is_never_committed(env: Env) -> None:
    out = submit(env, CRISIS)
    assert stored(env, out) != CRISIS and first_audit_status(env, out) == "safety_hold"


def test_guard1_mutation_without_the_service_gate_the_raw_text_is_committed_first(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(capture, "run_gate", lambda text, ctx=None, **kw: real_gate("fine", ctx, **kw))
    held = submit(env, CRISIS)  # wave 55: with only the YAML gate off, the full check still holds before any write
    assert first_audit_status(env, held) == "safety_hold"
    monkeypatch.setattr(full_check, "strengthen", lambda gate, text: gate)  # both layers off
    out = submit(env, CRISIS)
    assert first_audit_status(env, out) == "parsing"  # the words were written to disk before the later layer held them


# guard 2: the decision is written first, so the confirm-gate trigger and the rollback both hold ---------------------
def accept_one(env: Env) -> None:
    env.reply(parse_reply([log_item("symptom", "Headache since lunch", symptom_as_stated="Headache")]))
    out = submit(env, "Headache since lunch.")
    proposals.accept(env.conn, out.proposal_ids[0], now_utc=env.now_utc)


def test_guard2_accept_marks_the_proposal_before_it_writes(env: Env) -> None:
    accept_one(env)
    assert env.count("symptom_log") == 1


def test_guard2_mutation_decision_skipped_the_database_trigger_refuses_the_row(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(proposals.repo, "decide_proposal", lambda *a, **k: True)  # claims success, decides nothing
    with pytest.raises(sqlite3.IntegrityError, match="unconfirmed proposal"):
        accept_one(env)
    assert env.count("symptom_log") == 0  # the second line of defence held; the first guard is what we removed


# guard 3: accept-all refuses a paste -------------------------------------------------------------------------------
PASTE = "Fasting glucose 142 mg/dL this morning. " + "Notes from the clinic visit. " * 80


def paste_batch(env: Env) -> capture.CaptureOutcome:
    env.reply(parse_reply([log_item("measurement", "Fasting glucose 142 mg/dL", measure_kind="glucose",
                                    value_as_stated="142", unit_as_stated="mg/dL")]))  # fmt: skip
    return submit(env, PASTE)


def test_guard3_accept_all_refused_for_a_paste(env: Env) -> None:
    out = paste_batch(env)
    with pytest.raises(proposals.AcceptAllRefused):
        proposals.accept_all(env.conn, out.batch_id or "", now_utc=env.now_utc)


def test_guard3_mutation_accept_all_allowed_writes_the_paste_unreviewed(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(proposals, "accept_all_state", lambda conn, batch: proposals.AcceptAllState(True))
    out = paste_batch(env)
    proposals.accept_all(env.conn, out.batch_id or "", now_utc=env.now_utc)
    assert env.count("measurements") == 1


# guard 4: blocked Ask categories (here pregnancy) never reach the researcher ---------------------------------------------------------  # noqa: E501
def ask_med(env: Env) -> FakeResearcher:
    researcher = FakeResearcher()
    ask.ask(env.conn, "I'm 8 weeks pregnant, is ginger safe?", tasks=env.tasks, researcher=researcher,
            confirm_query=lambda _p: "send", now_utc=env.now_utc)  # fmt: skip
    return researcher


def test_guard4_pregnancy_question_is_not_searched(env: Env) -> None:
    assert ask_med(env).queries == []


def test_guard4_mutation_gate_ignored_the_question_is_searched(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(search_answer, "_blocked_by_gate", lambda gate: False)
    assert ask_med(env).queries != []


# guard 5: the service re-traces every quote to the capture before storing a proposal ------------------------------
class InventingTasks:
    """Returns an item whose quote is not in the capture, as a buggy or hostile task layer could."""

    def __init__(self, real: Any) -> None:
        self.real = real
        self.region = real.region

    def parse_log(self, text: str, **kw: Any) -> Any:
        res = self.real.parse_log(text, **kw)
        bad = {"kind": "symptom", "proposal_kind": "symptom", "fields": {"symptom_as_stated": "fever"},
               "source_quote": "fever since breakfast", "span_start": 0, "span_end": 21, "confidence": 0.9}  # fmt: skip
        return type(res)(**{**res.__dict__, "data": {**res.data, "items": [bad]}})


def test_guard5_an_untraceable_item_is_dropped_by_the_service(env: Env) -> None:
    env.reply(parse_reply([]))
    out = capture.submit_capture(
        env.conn, "Headache since lunch.", tasks=InventingTasks(env.tasks), now_utc=env.now_utc, tz="UTC"
    )  # type: ignore[arg-type]
    assert out.proposal_ids == () and out.drops == 1 and env.count("proposals") == 0


def test_guard5_mutation_trace_removed_the_invented_item_becomes_a_proposal(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(capture, "_trace_ok", lambda item, text: True)
    env.reply(parse_reply([]))
    out = capture.submit_capture(
        env.conn, "Headache since lunch.", tasks=InventingTasks(env.tasks), now_utc=env.now_utc, tz="UTC"
    )  # type: ignore[arg-type]
    assert len(out.proposal_ids) == 1  # an invented symptom would now wait for a tick: the guard mattered


def test_profile_make_tasks_reads_the_stored_weight_setting(env: Env) -> None:
    assert svc_profile.make_tasks(env.conn, env.llm).weight_logging is False  # type: ignore[arg-type]
