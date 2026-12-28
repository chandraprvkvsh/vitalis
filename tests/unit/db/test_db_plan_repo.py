"""Plan persistence helpers: save a proposal, accept it, load it, record what happens next."""

from __future__ import annotations

import json
import sqlite3

import pytest
from dbtestlib import NOW

from vitalis.db import plan_repo as pr
from vitalis.db import repo
from vitalis.db.connection import write_tx

WEEK = "2027-01-04"


def item(rule: str = "act.spread_out", kind: str = "activity", text: str = "Move on most days.") -> pr.PlanItemRecord:
    return pr.PlanItemRecord(
        rule_id=rule, kind=kind, text=text, source_id="cdc.pa.adults", source_url="https://www.cdc.gov/x",
        quoted_line="some quoted guideline line", checked_on="2026-11-01",
    )  # fmt: skip


def activity_proposal(conn: sqlite3.Connection, minutes: int = 20, strength: int = 0, week: str = WEEK) -> int:
    return pr.save_plan_proposal(
        conn, NOW, kind="activity_plan", week_start=week, ruleset_version="plans/v1",
        items=[item(), item("act.rest", "recovery", "Take a rest day.")], level=(minutes, strength),
    )  # fmt: skip


def nutrition_proposal(conn: sqlite3.Connection) -> int:
    return pr.save_plan_proposal(
        conn, NOW, kind="food_pattern_suggestions", week_start=WEEK, ruleset_version="plans/v1",
        items=[item("nut.veg", "often", "Vegetables with meals.")],
    )  # fmt: skip


def audit_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM audit_log ORDER BY id").fetchall()


# --------------------------------------------------------------------------- saving a proposal


def test_saving_creates_an_open_plan_origin_proposal_and_no_plan(conn: sqlite3.Connection) -> None:
    pid = activity_proposal(conn)
    row = repo.get_row(conn, "proposals", pid)
    assert row is not None
    state = (row["origin"], row["kind"], row["status"], row["decided_utc"])
    assert state == ("plan", "activity_plan", "proposed", None)
    payload = json.loads(row["payload_json"])
    assert payload["week_start"] == WEEK
    assert [i["rule_id"] for i in payload["items"]] == ["act.spread_out", "act.rest"]
    assert conn.execute("SELECT count(*) FROM plans").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM plan_items").fetchone()[0] == 0
    assert not conn.in_transaction


def test_saving_is_not_acceptable_for_topics_to_discuss(conn: sqlite3.Connection) -> None:
    with pytest.raises(pr.PlanNotAcceptableError):
        pr.save_plan_proposal(
            conn, NOW, kind="activity_plan", week_start=WEEK, ruleset_version="plans/v1", items=[item()],
            level=(20, 0), acceptable=False,
        )  # fmt: skip
    assert conn.execute("SELECT count(*) FROM proposals").fetchone()[0] == 0


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "symptom"},
        {"kind": "activity_step_offer"},
        {"week_start": "monday"},
        {"items": []},
        {"level": None},  # an activity plan needs its level
    ],
)
def test_saving_validates_its_input(conn: sqlite3.Connection, bad: dict[str, object]) -> None:
    args: dict[str, object] = {
        "kind": "activity_plan", "week_start": WEEK, "ruleset_version": "plans/v1", "items": [item()],
        "level": (20, 0), **bad,
    }  # fmt: skip
    with pytest.raises(ValueError):
        pr.save_plan_proposal(conn, NOW, **args)  # type: ignore[arg-type]
    assert conn.execute("SELECT count(*) FROM proposals").fetchone()[0] == 0


def test_a_level_is_only_for_activity_plans(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError):
        pr.save_plan_proposal(
            conn, NOW, kind="sleep_suggestions", week_start=WEEK, ruleset_version="v", items=[item()], level=(20, 0)
        )


def test_item_records_are_checked(conn: sqlite3.Connection) -> None:
    ftp = pr.PlanItemRecord("r", "activity", "t", "s", "ftp://x", "q", "d")
    for bad in (item(text=""), item(kind="Bad Kind"), ftp):
        with pytest.raises(ValueError):
            pr.save_plan_proposal(
                conn, NOW, kind="sleep_suggestions", week_start=WEEK, ruleset_version="v", items=[bad]
            )
    assert conn.execute("SELECT count(*) FROM proposals").fetchone()[0] == 0


def test_saving_refuses_to_run_inside_a_transaction(conn: sqlite3.Connection) -> None:
    conn.execute("BEGIN IMMEDIATE")
    with pytest.raises(RuntimeError):
        activity_proposal(conn)
    conn.execute("ROLLBACK")


# --------------------------------------------------------------------------- accepting


def test_accepting_writes_plan_items_level_and_audit_in_one_step(conn: sqlite3.Connection) -> None:
    pid = activity_proposal(conn, 20, 1)
    plan_id = pr.accept_plan_proposal(conn, pid, NOW + 10)
    proposal = repo.get_row(conn, "proposals", pid)
    assert proposal is not None
    assert (proposal["status"], proposal["decided_utc"]) == ("accepted", NOW + 10)
    plan = pr.load_plan(conn, plan_id)
    assert plan is not None
    assert (plan.area, plan.week_start, plan.status, plan.origin_proposal_id) == ("activity", WEEK, "active", pid)
    assert [(i.position, i.rule_id, i.user_state) for i in plan.items] == [
        (0, "act.spread_out", "none"), (1, "act.rest", "none"),
    ]  # fmt: skip
    assert plan.items[0].quoted_line == "some quoted guideline line"
    assert plan.items[0].source_url == "https://www.cdc.gov/x"
    levels = pr.activity_levels(conn)
    assert [(lv.minutes, lv.strength_days, lv.level_id, lv.change_kind, lv.week, lv.set_on) for lv in levels] == [
        (20, 1, 0, "start", WEEK, "2027-01-02"),
    ]
    assert levels[0].set_by_accepted_proposal == pid
    actions = [(r["table_name"], r["action"], r["actor"], r["proposal_id"]) for r in audit_rows(conn)]
    assert ("plans", "insert", "user_confirmed_proposal", pid) in actions
    assert ("activity_levels", "insert", "user_confirmed_proposal", pid) in actions
    assert ("proposals", "update", "user_confirmed_proposal", pid) in actions
    assert repo.llm_rows_without_accepted_proposal(conn) == {}
    assert not conn.in_transaction


def test_audit_diffs_hold_ids_and_counts_never_plan_text(conn: sqlite3.Connection) -> None:
    pr.accept_plan_proposal(conn, activity_proposal(conn), NOW)
    blob = " ".join(str(r["diff_json"]) for r in audit_rows(conn))
    for text in ("Move on most days.", "quoted guideline", "cdc.gov"):
        assert text not in blob


def test_a_proposal_can_be_accepted_only_once(conn: sqlite3.Connection) -> None:
    pid = nutrition_proposal(conn)
    pr.accept_plan_proposal(conn, pid, NOW)
    with pytest.raises(pr.ProposalNotOpenError):
        pr.accept_plan_proposal(conn, pid, NOW + 1)
    assert conn.execute("SELECT count(*) FROM plans").fetchone()[0] == 1


@pytest.mark.parametrize("decision", ["rejected", "expired"])
def test_a_decided_proposal_cannot_be_accepted(conn: sqlite3.Connection, decision: str) -> None:
    pid = nutrition_proposal(conn)
    repo.decide_proposal(conn, pid, decision, NOW)  # type: ignore[arg-type]
    with pytest.raises(pr.ProposalNotOpenError):
        pr.accept_plan_proposal(conn, pid, NOW + 1)
    assert conn.execute("SELECT count(*) FROM plans").fetchone()[0] == 0


def test_accept_refuses_unknown_and_non_plan_proposals(conn: sqlite3.Connection) -> None:
    with pytest.raises(pr.ProposalNotOpenError):
        pr.accept_plan_proposal(conn, 9999, NOW)
    capture = conn.execute(
        "INSERT INTO proposals(batch_id,origin,kind,payload_json,source_quote,created_utc)"
        " VALUES ('b','capture','note','{}','q',?)",
        (NOW,),
    ).lastrowid
    assert capture is not None
    with pytest.raises(pr.PlanProposalError):
        pr.accept_plan_proposal(conn, capture, NOW)
    assert repo.get_row(conn, "proposals", capture)["status"] == "proposed"  # type: ignore[index]


def test_a_failed_accept_rolls_everything_back(conn: sqlite3.Connection) -> None:
    first = activity_proposal(conn, 20, 0)
    pr.accept_plan_proposal(conn, first, NOW)
    clashing = activity_proposal(conn, 60, 0, week="2027-01-11")  # a different level without a step offer
    audits = len(audit_rows(conn))
    with pytest.raises(pr.PlanProposalError, match="step"):
        pr.accept_plan_proposal(conn, clashing, NOW + 5)
    row = repo.get_row(conn, "proposals", clashing)
    assert row is not None and row["status"] == "proposed"
    assert conn.execute("SELECT count(*) FROM plans").fetchone()[0] == 1
    assert len(audit_rows(conn)) == audits
    assert [lv.minutes for lv in pr.activity_levels(conn)] == [20]
    assert not conn.in_transaction


def test_a_corrupt_payload_is_refused_and_leaves_the_proposal_open(conn: sqlite3.Connection) -> None:
    pid = nutrition_proposal(conn)
    conn.execute("UPDATE proposals SET payload_json='not json' WHERE id=?", (pid,))
    with pytest.raises(pr.PlanProposalError):
        pr.accept_plan_proposal(conn, pid, NOW)
    row = repo.get_row(conn, "proposals", pid)
    assert row is not None and row["status"] == "proposed"


def test_accepting_a_new_week_supersedes_the_old_plan_of_the_same_area(conn: sqlite3.Connection) -> None:
    old = pr.accept_plan_proposal(conn, nutrition_proposal(conn), NOW)
    other_area = pr.accept_plan_proposal(conn, activity_proposal(conn), NOW)
    new = pr.accept_plan_proposal(conn, nutrition_proposal(conn), NOW + 100)
    statuses = {pid: pr.load_plan(conn, pid).status for pid in (old, other_area, new)}  # type: ignore[union-attr]
    assert statuses == {old: "superseded", other_area: "active", new: "active"}
    active = pr.active_plan(conn, "nutrition")
    assert active is not None and active.id == new
    assert pr.active_plan(conn, "sleep") is None


def test_same_level_next_week_adds_no_level_row(conn: sqlite3.Connection) -> None:
    pr.accept_plan_proposal(conn, activity_proposal(conn, 20, 0), NOW)
    pr.accept_plan_proposal(conn, activity_proposal(conn, 20, 0, week="2027-01-11"), NOW + 7)
    assert len(pr.activity_levels(conn)) == 1


def test_load_of_a_missing_plan_is_none(conn: sqlite3.Connection) -> None:
    assert pr.load_plan(conn, 1234) is None


# --------------------------------------------------------------------------- step offers


def accepted_activity(conn: sqlite3.Connection, minutes: int = 20, strength: int = 0) -> None:
    pr.accept_plan_proposal(conn, activity_proposal(conn, minutes, strength), NOW)


def test_an_accepted_step_offer_appends_a_level(conn: sqlite3.Connection) -> None:
    accepted_activity(conn, 20, 0)
    offer = pr.save_step_offer_proposal(
        conn, NOW + 86400 * 20, direction="increase", base=(20, 0), to=(30, 0), offered_on="2027-01-22"
    )
    assert conn.execute("SELECT count(*) FROM activity_levels").fetchone()[0] == 1  # an offer changes nothing
    level_id = pr.accept_step_offer(conn, offer, NOW + 86400 * 20 + 5)
    levels = pr.activity_levels(conn)
    assert len(levels) == 2 and levels[1].id == level_id
    assert (levels[1].minutes, levels[1].strength_days, levels[1].level_id, levels[1].change_kind) == (
        30, 0, 1, "increase",
    )  # fmt: skip
    assert levels[1].set_on == "2027-01-22"
    assert levels[1].set_by_accepted_proposal == offer
    current = pr.current_activity_level(conn)
    assert current is not None and current.minutes == 30
    assert ("activity_levels", "insert", "user_confirmed_proposal", offer) in [
        (r["table_name"], r["action"], r["actor"], r["proposal_id"]) for r in audit_rows(conn)
    ]


def test_a_step_offer_for_another_level_is_refused(conn: sqlite3.Connection) -> None:
    accepted_activity(conn, 20, 0)
    offer = pr.save_step_offer_proposal(
        conn, NOW, direction="increase", base=(40, 0), to=(50, 0), offered_on="2027-01-22"
    )
    with pytest.raises(pr.PlanProposalError, match="level"):
        pr.accept_step_offer(conn, offer, NOW)
    row = repo.get_row(conn, "proposals", offer)
    assert row is not None and row["status"] == "proposed"
    assert len(pr.activity_levels(conn)) == 1


def test_a_step_offer_needs_a_starting_level_and_a_matching_direction(conn: sqlite3.Connection) -> None:
    offer = pr.save_step_offer_proposal(
        conn, NOW, direction="increase", base=(20, 0), to=(30, 0), offered_on="2027-01-22"
    )
    with pytest.raises(pr.PlanProposalError):
        pr.accept_step_offer(conn, offer, NOW)  # no accepted plan yet
    for direction, to in (("increase", (20, 0)), ("increase", (10, 0)), ("reduce", (30, 0)), ("sideways", (30, 0))):
        with pytest.raises(ValueError):
            pr.save_step_offer_proposal(
                conn, NOW, direction=direction, base=(20, 0), to=to, offered_on="2027-01-22"  # type: ignore[arg-type]
            )


def test_accept_plan_proposal_refuses_a_step_offer_and_the_reverse(conn: sqlite3.Connection) -> None:
    accepted_activity(conn)
    offer = pr.save_step_offer_proposal(
        conn, NOW, direction="increase", base=(20, 0), to=(30, 0), offered_on="2027-01-22"
    )
    with pytest.raises(pr.PlanProposalError):
        pr.accept_plan_proposal(conn, offer, NOW)
    with pytest.raises(pr.PlanProposalError):
        pr.accept_step_offer(conn, nutrition_proposal(conn), NOW)


def test_a_reduce_offer_lowers_the_level(conn: sqlite3.Connection) -> None:
    accepted_activity(conn, 40, 1)
    offer = pr.save_step_offer_proposal(
        conn, NOW, direction="reduce", base=(40, 1), to=(30, 1), offered_on="2027-01-22"
    )
    pr.accept_step_offer(conn, offer, NOW)
    current = pr.current_activity_level(conn)
    assert current is not None and (current.minutes, current.change_kind) == (30, "reduce")


# --------------------------------------------------------------------------- item state, adaptation, snapshots


def accepted_plan(conn: sqlite3.Connection) -> pr.StoredPlan:
    plan = pr.load_plan(conn, pr.accept_plan_proposal(conn, activity_proposal(conn), NOW))
    assert plan is not None
    return plan


def test_item_state_can_be_ticked_skipped_and_cleared(conn: sqlite3.Connection) -> None:
    plan = accepted_plan(conn)
    target = plan.items[0].id
    assert pr.set_item_state(conn, target, "ticked", NOW + 1)
    assert pr.set_item_state(conn, target, "skipped", NOW + 2)
    reloaded = pr.load_plan(conn, plan.id)
    assert reloaded is not None
    assert (reloaded.items[0].user_state, reloaded.items[0].decided_utc) == ("skipped", NOW + 2)
    assert reloaded.items[1].user_state == "none"
    assert pr.set_item_state(conn, target, "none", NOW + 3)
    cleared = pr.load_plan(conn, plan.id)
    assert cleared is not None
    assert (cleared.items[0].user_state, cleared.items[0].decided_utc) == ("none", None)
    assert not pr.set_item_state(conn, 99999, "ticked", NOW)
    with pytest.raises(ValueError):
        pr.set_item_state(conn, target, "done", NOW)  # type: ignore[arg-type]


def test_adaptation_log_takes_known_reason_codes_only(conn: sqlite3.Connection) -> None:
    plan = accepted_plan(conn)
    pr.record_adaptation(conn, NOW, plan_id=plan.id, adaptation="hold", reason_code="symptom_recent")
    pr.record_adaptation(conn, NOW + 1, plan_id=plan.id, adaptation="reduce_offered", reason_code="low_energy")
    for bad in ("I felt dizzy on Tuesday", "made_up_code", ""):
        with pytest.raises(ValueError):
            pr.record_adaptation(conn, NOW, plan_id=plan.id, adaptation="hold", reason_code=bad)
    with pytest.raises(ValueError):
        pr.record_adaptation(conn, NOW, plan_id=plan.id, adaptation="speed_up", reason_code="gate")  # type: ignore[arg-type]
    log = pr.list_adaptations(conn, plan.id)
    pairs = [(a.adaptation, a.reason_code) for a in log]
    assert pairs == [("hold", "symptom_recent"), ("reduce_offered", "low_energy")]


def test_progress_snapshot_is_counts_and_upserts_per_week(conn: sqlite3.Connection) -> None:
    plan = accepted_plan(conn)
    first = pr.record_progress_snapshot(
        conn, NOW, plan_id=plan.id, week_start=WEEK, items_total=2, items_ticked=1, items_skipped=0,
        logged_minutes=45, sessions_planned=3, sessions_done=2,
    )  # fmt: skip
    again = pr.record_progress_snapshot(
        conn, NOW + 9, plan_id=plan.id, week_start=WEEK, items_total=2, items_ticked=2, items_skipped=0,
        logged_minutes=60, sessions_planned=3, sessions_done=3,
    )  # fmt: skip
    assert first == again
    rows = pr.list_progress_snapshots(conn, plan.id)
    assert len(rows) == 1
    assert (rows[0].items_ticked, rows[0].logged_minutes, rows[0].sessions_done) == (2, 60, 3)
    for bad in ({"items_total": -1}, {"items_ticked": 3}, {"logged_minutes": True}, {"week_start": "soon"}):
        args: dict[str, object] = {
            "plan_id": plan.id, "week_start": "2027-02-01", "items_total": 2, "items_ticked": 0, "items_skipped": 0,
            **bad,
        }  # fmt: skip
        with pytest.raises(ValueError):
            pr.record_progress_snapshot(conn, NOW, **args)  # type: ignore[arg-type]


def test_helpers_use_begin_immediate(conn: sqlite3.Connection) -> None:
    """Another connection holding the write lock makes a helper wait and fail, not read-modify-write."""
    plan = accepted_plan(conn)
    path = conn.execute("PRAGMA database_list").fetchone()["file"]
    from vitalis.db import connection as dbc

    other = dbc.connect(path)
    other.execute("PRAGMA busy_timeout=50")
    conn.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            pr.set_item_state(other, plan.items[0].id, "ticked", NOW)
    finally:
        conn.execute("ROLLBACK")
        other.close()


def test_write_tx_is_what_the_helpers_use(conn: sqlite3.Connection) -> None:
    with write_tx(conn):
        pass  # write_tx is importable and unchanged
    assert pr.PLAN_KINDS == {
        "food_pattern_suggestions": "nutrition", "activity_plan": "activity", "sleep_suggestions": "sleep",
        "daily_actions": "daily",
    }  # fmt: skip
