"""The confirm gate end to end: capture -> proposals -> accept / reject / edit / accept_all."""

from __future__ import annotations

import json

import pytest
from svc_helpers import Env, log_item, parse_reply

from vitalis.services import capture, logs, proposals

HEADACHE = "Headache since lunch, about 4/10."
QUOTE = "Headache since lunch, about 4/10"


def symptom_reply() -> dict[str, object]:
    return parse_reply(
        [log_item("symptom", QUOTE, symptom_as_stated="Headache", onset_text="since lunch", severity_as_stated="4/10")]
    )


def one(env: Env, text: str = HEADACHE, reply: dict[str, object] | None = None) -> capture.CaptureOutcome:
    env.reply(reply or symptom_reply())  # type: ignore[arg-type]
    return capture.submit_capture(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="Europe/London")


def test_capture_creates_proposals_and_writes_no_record(env: Env) -> None:
    out = one(env)
    assert out.status == "proposed" and len(out.proposal_ids) == 1 and out.llm_called
    prop = proposals.get_proposal(env.conn, out.proposal_ids[0])
    assert prop is not None and prop.status == "proposed" and prop.kind == "symptom" and prop.origin == "capture"
    assert prop.source_quote == QUOTE and HEADACHE[prop.span[0] : prop.span[1]] == QUOTE  # type: ignore[index]
    assert prop.payload["symptom_as_stated"] == "Headache"
    assert env.count("symptom_log") == 0
    assert env.conn.execute("SELECT count(*) FROM audit_log WHERE table_name='symptom_log'").fetchone()[0] == 0
    raw = env.conn.execute("SELECT raw_text, status FROM captures WHERE id=?", (out.capture_id,)).fetchone()
    assert raw["raw_text"] == HEADACHE and raw["status"] == "proposed"


def test_accept_writes_the_row_with_origin_and_audit_in_one_transaction(env: Env) -> None:
    pid = one(env).proposal_ids[0]
    res = proposals.accept(env.conn, pid, now_utc=env.now_utc)
    assert res.status == "accepted" and list(res.created) == ["symptom_log"]
    row = env.rows("symptom_log")[0]
    assert row["id"] == res.created["symptom_log"][0]
    assert (row["origin"], row["origin_proposal_id"]) == ("llm", pid)
    assert (row["symptom_as_stated"], row["severity"], row["original_text"]) == ("Headache", 4, QUOTE)
    assert row["duration_text"] is None and "since lunch" in (row["notes"] or "")
    audit = env.conn.execute("SELECT * FROM audit_log WHERE table_name='symptom_log'").fetchall()
    assert len(audit) == 1 and audit[0]["actor"] == "user_confirmed_proposal" and audit[0]["proposal_id"] == pid
    assert audit[0]["row_id"] == row["id"] and audit[0]["action"] == "insert"
    prop = proposals.get_proposal(env.conn, pid)
    assert prop is not None and prop.status == "accepted" and prop.decided_utc == env.now_utc


def test_reject_writes_nothing_and_is_final(env: Env) -> None:
    pid = one(env).proposal_ids[0]
    audit = "SELECT * FROM audit_log WHERE table_name<>'captures'"
    before = (env.dump("symptom_log"), env.conn.execute(audit).fetchall())
    assert proposals.reject(env.conn, pid, now_utc=env.now_utc) is True
    assert (env.dump("symptom_log"), env.conn.execute(audit).fetchall()) == before == ([], [])
    assert proposals.reject(env.conn, pid, now_utc=env.now_utc) is False
    with pytest.raises(proposals.AlreadyDecided):
        proposals.accept(env.conn, pid, now_utc=env.now_utc)
    assert env.count("symptom_log") == 0


def test_edited_accept_stores_the_users_edit_and_says_so(env: Env) -> None:
    pid = one(env).proposal_ids[0]
    res = proposals.accept(env.conn, pid, now_utc=env.now_utc, edits={"severity_as_stated": "5/10"})
    assert res.status == "edited"
    row = env.rows("symptom_log")[0]
    assert row["severity"] == 5 and row["origin"] == "llm" and row["origin_proposal_id"] == pid
    prop = proposals.get_proposal(env.conn, pid)
    assert prop is not None and prop.status == "edited" and prop.payload["edited_fields"] == ["severity_as_stated"]
    assert json.loads(env.conn.execute("SELECT diff_json FROM audit_log WHERE proposal_id=?", (pid,)).fetchone()[0])


def test_edits_outside_the_proposal_fields_are_refused_and_change_nothing(env: Env) -> None:
    pid = one(env).proposal_ids[0]
    for bad in ({"diagnosis": "migraine"}, {"severity_as_stated": 5}, {"symptom_as_stated": ""}):
        with pytest.raises(ValueError):
            proposals.accept(env.conn, pid, now_utc=env.now_utc, edits=bad)  # type: ignore[arg-type]
    prop = proposals.get_proposal(env.conn, pid)
    assert prop is not None and prop.status == "proposed" and env.count("symptom_log") == 0


def test_a_failing_write_rolls_back_the_decision_too(env: Env) -> None:
    logs.log_sleep(env.conn, env.now_utc, "Europe/London", night_of="2027-01-03", text="slept ok")
    reply = parse_reply([log_item("sleep", "Slept 6h", duration_text="6h")])
    pid = one(env, "Slept 6h last night.", reply).proposal_ids[0]  # 09:00 capture -> night of the 3rd
    with pytest.raises(proposals.ProposalError):
        proposals.accept(env.conn, pid, now_utc=env.now_utc)
    prop = proposals.get_proposal(env.conn, pid)
    assert prop is not None and prop.status == "proposed" and prop.decided_utc is None
    assert env.count("sleep_log") == 1
    assert env.conn.execute("SELECT count(*) FROM audit_log WHERE proposal_id IS NOT NULL").fetchone()[0] == 0


def two_item_batch(env: Env) -> capture.CaptureOutcome:
    text = "Headache since lunch, about 4/10. Walked 30 minutes after dinner."
    reply = parse_reply(
        [
            log_item("symptom", QUOTE, symptom_as_stated="Headache", severity_as_stated="4/10"),
            log_item(
                "activity", "Walked 30 minutes after dinner", activity_as_stated="Walked", duration_text="30 minutes"
            ),
        ]
    )
    return one(env, text, reply)


def test_accept_all_writes_every_item_in_one_transaction(env: Env) -> None:
    out = two_item_batch(env)
    assert proposals.accept_all_state(env.conn, out.batch_id or "").allowed is True
    results = proposals.accept_all(env.conn, out.batch_id or "", now_utc=env.now_utc)
    assert [r.status for r in results] == ["accepted", "accepted"]
    assert env.count("symptom_log") == 1 and env.count("activity_log") == 1
    act = env.rows("activity_log")[0]
    assert act["duration_min"] == 30 and act["activity_as_stated"] == "Walked"


def test_accept_all_is_all_or_nothing(env: Env) -> None:
    logs.log_sleep(env.conn, env.now_utc, "Europe/London", night_of="2027-01-03", text="slept ok")
    text = "Headache since lunch, about 4/10. Slept 6h last night."
    reply = parse_reply(
        [log_item("symptom", QUOTE, symptom_as_stated="Headache"), log_item("sleep", "Slept 6h", duration_text="6h")]
    )
    out = one(env, text, reply)
    with pytest.raises(proposals.ProposalError):
        proposals.accept_all(env.conn, out.batch_id or "", now_utc=env.now_utc)
    assert env.count("symptom_log") == 0
    assert {p.status for p in proposals.list_proposals(env.conn, batch_id=out.batch_id)} == {"proposed"}


def test_accept_all_is_refused_for_a_paste_and_for_flagged_items(env: Env) -> None:
    pasted = "Fasting glucose 142 mg/dL this morning. " + "Notes from the clinic visit. " * 80
    reply = parse_reply([log_item("measurement", "Fasting glucose 142 mg/dL", measure_kind="glucose",
                                  value_as_stated="142", unit_as_stated="mg/dL")])  # fmt: skip
    out = one(env, pasted, reply)
    state = proposals.accept_all_state(env.conn, out.batch_id or "")
    assert state.allowed is False and "paste" in state.reasons
    with pytest.raises(proposals.AcceptAllRefused):
        proposals.accept_all(env.conn, out.batch_id or "", now_utc=env.now_utc)
    assert env.count("measurements") == 0
    # one by one is still possible
    proposals.accept(env.conn, out.proposal_ids[0], now_utc=env.now_utc)
    assert env.count("measurements") == 1

    flagged = one(env, "No chest pain today, just tired. Headache since lunch.",
                  parse_reply([log_item("symptom", "just tired", symptom_as_stated="tired")]))  # fmt: skip
    assert flagged.cards and proposals.accept_all_state(env.conn, flagged.batch_id or "").allowed is False


def test_a_batch_expires_without_writing_anything(env: Env) -> None:
    pid = one(env).proposal_ids[0]
    assert proposals.expire_batches(env.conn, now_utc=env.now_utc + 10 * 86400) == 1
    prop = proposals.get_proposal(env.conn, pid)
    assert prop is not None and prop.status == "expired" and env.count("symptom_log") == 0
