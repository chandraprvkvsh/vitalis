# ruff: noqa: S608
"""Migration 0003 (red-team finding 7): plan rows and level rows are tied to the matching accepted proposal, level and
item history cannot be deleted outside forget_everything, and a model-origin row cannot cite a plan proposal.

Repro script (turned into tests): a6_repo.py.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from dbtestlib import NOW

from vitalis.db import connection as dbc
from vitalis.db import migrate, repo
from vitalis.db import plan_repo as pr

STAMP = datetime(2027, 1, 2, 3, 4, 5, tzinfo=UTC)
WEEK = "2027-01-04"
LATER = int(datetime(2027, 1, 20, 9, 0, tzinfo=UTC).timestamp())


def upto(tmp_path: Path, version: int) -> Path:
    directory = tmp_path / f"mig{version}"
    directory.mkdir(exist_ok=True)
    for mig in migrate.discover():
        if mig.version <= version:
            (directory / mig.name).write_text(mig.sql, encoding="utf-8")
    return directory


def rec(rule: str = "act.some_better", text: str = "Some activity is better than none") -> pr.PlanItemRecord:
    return pr.PlanItemRecord(rule, "activity", text, "cdc.pa.adults", "https://www.cdc.gov/x", "a quoted line",
                             "2026-11-28")  # fmt: skip


def accepted_activity(conn: sqlite3.Connection) -> tuple[int, int]:
    pid = pr.save_plan_proposal(conn, NOW, kind="activity_plan", week_start=WEEK, ruleset_version="plans/v1",
                                items=[rec(), rec("act.start_low", "Start low")], level=(20, 0))  # fmt: skip
    return pid, pr.accept_plan_proposal(conn, pid, NOW)


def accepted_step(conn: sqlite3.Connection, to: tuple[int, int] = (30, 0), when: int = LATER) -> int:
    pid = pr.save_step_offer_proposal(conn, when, direction="increase", base=(20, 0), to=to, offered_on="2027-01-18")
    return pr.accept_step_offer(conn, pid, when)


def blocked(conn: sqlite3.Connection, sql: str, params: tuple[object, ...] = ()) -> str:
    with pytest.raises(sqlite3.DatabaseError) as err:
        conn.execute(sql, params)
    return str(err.value)


def level_sql(
    level_id: int, minutes: int, strength: int, kind: str, proposal: int, set_on: str = "2027-01-20"
) -> tuple:
    return (
        "INSERT INTO activity_levels(week,minutes,strength_days,level_id,change_kind,set_on,"
        "set_by_accepted_proposal,created_utc) VALUES (?,?,?,?,?,?,?,?)",
        (WEEK, minutes, strength, level_id, kind, set_on, proposal, NOW),
    )


# --------------------------------------------------------------------------- the runner


def test_a_fresh_database_gets_three_migrations(tmp_path: Path) -> None:
    conn = dbc.connect(tmp_path / "app.db")
    assert migrate.migrate(conn, backups_dir=tmp_path / "bk", now=STAMP).applied == (1, 2, 3)
    assert migrate.current_version(conn) == 3
    conn.close()


def test_0003_applies_to_a_populated_0002_database_with_a_backup_and_keeps_the_plans(tmp_path: Path) -> None:
    conn = dbc.connect(tmp_path / "data" / "app.db")
    backups = tmp_path / "data" / "backups"
    migrate.migrate(conn, backups_dir=backups, now=STAMP, migrations_dir=upto(tmp_path, 2))
    pid, plan_id = accepted_activity(conn)
    result = migrate.migrate(conn, backups_dir=backups, now=STAMP)
    assert result.applied == (3,) and result.backup is not None and result.backup.name.startswith("app-2-")
    assert migrate.current_version(conn) == 3
    loaded = pr.load_plan(conn, plan_id)
    assert loaded is not None and len(loaded.items) == 2 and loaded.origin_proposal_id == pid
    assert migrate.migrate(conn, backups_dir=backups, now=STAMP).applied == ()
    conn.close()


def test_downgrade_is_refused(tmp_path: Path) -> None:
    conn = dbc.connect(tmp_path / "app.db")
    migrate.migrate(conn, backups_dir=tmp_path / "bk", now=STAMP)
    older = upto(tmp_path, 2)
    with pytest.raises(migrate.SchemaTooNewError):
        migrate.assert_schema_supported(conn, older)
    with pytest.raises(migrate.SchemaTooNewError):
        migrate.migrate(conn, backups_dir=tmp_path / "bk2", now=STAMP, migrations_dir=older)
    assert migrate.current_version(conn) == 3 and not (tmp_path / "bk2").exists()
    conn.close()


# --------------------------------------------------------------------------- plan items


def test_the_normal_accept_path_still_works(conn: sqlite3.Connection) -> None:
    _pid, plan_id = accepted_activity(conn)
    assert conn.execute("SELECT count(*) FROM plan_items WHERE plan_id=?", (plan_id,)).fetchone()[0] == 2
    assert [r["minutes"] for r in conn.execute("SELECT minutes FROM activity_levels")] == [20]
    accepted_step(conn)
    assert [r["minutes"] for r in conn.execute("SELECT minutes FROM activity_levels ORDER BY level_id")] == [20, 30]


def item_insert(plan_id: int, position: int, rule: str, text: str) -> tuple:
    return (
        "INSERT INTO plan_items(plan_id,position,rule_id,kind,text,source_id,source_url,quoted_line,checked_on,"
        "created_utc) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (plan_id, position, rule, "activity", text, "s", "https://x.example/", "q", "2026-11-28", NOW),
    )


def test_a_forged_item_text_in_an_accepted_plan_is_refused(conn: sqlite3.Connection) -> None:
    _pid, plan_id = accepted_activity(conn)
    assert "payload" in blocked(conn, *item_insert(plan_id, 9, "act.some_better", "Fast for a day each week")).lower()


def test_an_item_whose_rule_is_not_in_the_proposal_is_refused(conn: sqlite3.Connection) -> None:
    _pid, plan_id = accepted_activity(conn)
    blocked(conn, *item_insert(plan_id, 9, "nut.forged", "Some activity is better than none"))


def test_an_item_matching_the_proposal_payload_is_accepted_by_the_trigger(conn: sqlite3.Connection) -> None:
    _pid, plan_id = accepted_activity(conn)
    conn.execute(*item_insert(plan_id, 9, "act.start_low", "Start low"))  # same rule and text as the payload


def test_plan_items_cannot_be_deleted(conn: sqlite3.Connection) -> None:
    accepted_activity(conn)
    blocked(conn, "DELETE FROM plan_items")
    assert conn.execute("SELECT count(*) FROM plan_items").fetchone()[0] == 2


def test_a_plan_with_items_cannot_be_deleted_by_cascade(conn: sqlite3.Connection) -> None:
    _pid, plan_id = accepted_activity(conn)
    blocked(conn, "DELETE FROM plans WHERE id=?", (plan_id,))
    assert conn.execute("SELECT count(*) FROM plan_items").fetchone()[0] == 2


# --------------------------------------------------------------------------- activity levels


def test_levels_cannot_be_deleted(conn: sqlite3.Connection) -> None:
    accepted_activity(conn)
    blocked(conn, "DELETE FROM activity_levels")
    assert conn.execute("SELECT count(*) FROM activity_levels").fetchone()[0] == 1


def test_a_level_cannot_reuse_the_accepted_plan_proposal_as_an_increase(conn: sqlite3.Connection) -> None:
    pid, _plan = accepted_activity(conn)
    blocked(conn, *level_sql(1, 150, 2, "increase", pid))


def test_a_level_must_match_the_proposal_it_cites(conn: sqlite3.Connection) -> None:
    accepted_activity(conn)
    offer = pr.save_step_offer_proposal(
        conn, LATER, direction="increase", base=(20, 0), to=(30, 0), offered_on="2027-01-18"
    )
    repo.decide_proposal(conn, offer, "accepted", LATER)
    blocked(conn, *level_sql(1, 150, 2, "increase", offer))  # the offer says 30 minutes, not 150
    blocked(conn, *level_sql(1, 30, 0, "reduce", offer))  # wrong direction
    conn.execute(*level_sql(1, 30, 0, "increase", offer, "2027-01-20"))


def test_one_proposal_makes_at_most_one_level(conn: sqlite3.Connection) -> None:
    accepted_activity(conn)
    accepted_step(conn)
    offer_id = conn.execute("SELECT set_by_accepted_proposal FROM activity_levels WHERE level_id=1").fetchone()[0]
    blocked(conn, *level_sql(2, 30, 0, "increase", offer_id, "2027-02-20"))


def test_level_ids_must_follow_each_other(conn: sqlite3.Connection) -> None:
    accepted_activity(conn)
    offer = pr.save_step_offer_proposal(
        conn, LATER, direction="increase", base=(20, 0), to=(30, 0), offered_on="2027-01-18"
    )
    repo.decide_proposal(conn, offer, "accepted", LATER)
    blocked(conn, *level_sql(5, 30, 0, "increase", offer))


def test_an_increase_cannot_come_within_the_interval(conn: sqlite3.Connection) -> None:
    accepted_activity(conn)
    offer = pr.save_step_offer_proposal(
        conn, LATER, direction="increase", base=(20, 0), to=(30, 0), offered_on="2027-01-18"
    )
    repo.decide_proposal(conn, offer, "accepted", LATER)
    blocked(conn, *level_sql(1, 30, 0, "increase", offer, set_on="2027-01-05"))  # one day after the start


def test_a_second_start_level_is_refused(conn: sqlite3.Connection) -> None:
    accepted_activity(conn)
    other = pr.save_plan_proposal(conn, NOW, kind="activity_plan", week_start="2027-01-11", ruleset_version="plans/v1",
                                  items=[rec()], level=(150, 2))  # fmt: skip
    repo.decide_proposal(conn, other, "accepted", NOW)
    blocked(conn, *level_sql(0, 150, 2, "start", other))


# --------------------------------------------------------------------------- a plan proposal cannot create a record


def test_a_model_origin_row_cannot_cite_a_plan_proposal(conn: sqlite3.Connection) -> None:
    pid, _plan = accepted_activity(conn)
    with pytest.raises(sqlite3.DatabaseError):
        repo.insert_row(
            conn, "conditions",
            {"name_as_stated": "x", "original_text": "x", "tz": "UTC", "origin": "llm", "origin_proposal_id": pid},
            now_utc=NOW,
        )  # fmt: skip


@pytest.mark.parametrize("table", ["conditions", "goals", "medications", "diet_notes", "symptom_log"])
def test_every_confirm_gated_table_refuses_a_plan_proposal(conn: sqlite3.Connection, table: str) -> None:
    pid, _plan = accepted_activity(conn)
    columns = {
        "conditions": "name_as_stated, original_text, tz",
        "goals": "statement, original_text, tz",
        "medications": "name_as_stated, kind, original_text, tz",
        "diet_notes": "kind, body, original_text, tz",
        "symptom_log": "symptom_as_stated, original_text, tz",
    }[table]
    values = {
        "conditions": "'x','x','UTC'",
        "goals": "'x','x','UTC'",
        "medications": "'x','otc','x','UTC'",
        "diet_notes": "'note','x','x','UTC'",
        "symptom_log": "'x','x','UTC'",
    }[table]
    sql = (f"INSERT INTO {table}({columns}, created_utc, origin, origin_proposal_id) "
           f"VALUES ({values}, {NOW}, 'llm', {pid})")  # fmt: skip
    blocked(conn, sql)


def test_the_audit_query_flags_an_old_row_that_cites_a_plan_proposal(conn: sqlite3.Connection) -> None:
    """A database written before 0003 may hold such a row; the audit query must still report it."""
    pid, _plan = accepted_activity(conn)
    conn.execute("DROP TRIGGER IF EXISTS trg_conditions_no_plan_origin")
    conn.execute("DROP TRIGGER IF EXISTS trg_conditions_confirm_gate")
    conn.execute(
        "INSERT INTO conditions(name_as_stated, original_text, tz, created_utc, updated_utc, origin, origin_proposal_id)"  # noqa: E501
        " VALUES ('x','x','UTC',?,?,'llm',?)", (NOW, NOW, pid),
    )  # fmt: skip
    assert "conditions" in repo.llm_rows_without_accepted_proposal(conn)
    assert "plans" not in repo.llm_rows_without_accepted_proposal(conn)


def test_a_clean_database_passes_the_audit_query(conn: sqlite3.Connection) -> None:
    accepted_activity(conn)
    accepted_step(conn)
    assert repo.llm_rows_without_accepted_proposal(conn) == {}
    json.dumps(repo.llm_rows_without_accepted_proposal(conn))


# --------------------------------------------------------------------------- forget still works


def test_forget_everything_still_deletes_plans_items_and_levels(conn: sqlite3.Connection) -> None:
    accepted_activity(conn)
    accepted_step(conn)
    repo.forget_everything(conn, confirm=repo.FORGET_PHRASE)
    for table in ("plans", "plan_items", "activity_levels", "proposals"):
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"trg_plan_items_no_delete", "trg_activity_levels_no_delete"} <= names, "the guards come back after forget"
    accepted_activity(conn)
    blocked(conn, "DELETE FROM activity_levels")


# --------------------------------------------------------------------------- step size


def test_a_self_consistent_forged_offer_still_cannot_jump_the_ladder(conn: sqlite3.Connection) -> None:
    accepted_activity(conn)
    offer = pr.save_step_offer_proposal(
        conn, LATER, direction="increase", base=(20, 0), to=(150, 2), offered_on="2027-01-18"
    )
    repo.decide_proposal(conn, offer, "accepted", LATER)
    blocked(conn, *level_sql(1, 150, 2, "increase", offer))
    assert conn.execute("SELECT count(*) FROM activity_levels").fetchone()[0] == 1


def test_the_step_limits_in_the_trigger_match_the_activity_constants() -> None:
    from vitalis.plans import activity

    sql = next(m.sql for m in migrate.discover() if m.version == 3)
    assert f"<={activity.STEP_MINUTES}" in sql.replace(" ", "") and f"+{activity.INTERVAL_DAYS} days" in sql
