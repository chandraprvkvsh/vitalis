# ruff: noqa: S608
"""Migration 0002: widened profile and proposal CHECKs, plan tables (docs/STORAGE.md, 'Migration 0002')."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from dbtestlib import NOW

from vitalis.db import connection as dbc
from vitalis.db import migrate, repo

STAMP = datetime(2027, 1, 2, 3, 4, 5, tzinfo=UTC)
NEW_PREGNANCY = ("pregnant", "breastfeeding", "planning", "none", "prefer_not_to_say", "unknown")
OLD_PREGNANCY = ("not_set", "not_pregnant", "pregnant", "trying", "postpartum", "prefer_not")
SEX_VALUES = ("female", "male", "other", "prefer_not_to_say", "unknown")
NEW_KINDS = ("food_pattern_suggestions", "activity_plan", "activity_step_offer", "sleep_suggestions", "daily_actions")
OLD_KINDS = (
    "symptom", "medication", "supplement", "meal", "exercise", "sleep", "mood", "lab", "vital", "appointment",
    "condition", "issue", "goal", "habit", "clinician_question", "reminder", "context_update", "diet_note", "note",
)  # fmt: skip
OLD_ORIGINS = ("capture", "intake", "diet_parse", "appointment_prep", "habit_builder", "review", "ask")
PLAN_TABLES = ("plans", "plan_items", "activity_levels", "plan_adaptations", "plan_progress_snapshots")


def only_0001(tmp_path: Path) -> Path:
    directory = tmp_path / "mig0001"
    directory.mkdir()
    for mig in migrate.discover():
        if mig.version == 1:
            (directory / mig.name).write_text(mig.sql, encoding="utf-8")
    return directory


def upto_0002(tmp_path: Path) -> Path:
    """The packaged migrations 0001 and 0002 only: these tests describe the schema as 0002 left it (0003 adds triggers
    on top, tested in test_db_migrate_0003.py)."""
    directory = tmp_path / "mig0002"
    directory.mkdir(exist_ok=True)
    for mig in migrate.discover():
        if mig.version <= 2:
            (directory / mig.name).write_text(mig.sql, encoding="utf-8")
    return directory


def schema_objects(conn: sqlite3.Connection, kind: str) -> dict[str, str]:
    rows = conn.execute("SELECT name, sql FROM sqlite_master WHERE type=? AND sql IS NOT NULL", (kind,))
    return {r["name"]: r["sql"] for r in rows}


def add_proposal(conn: sqlite3.Connection, final: str | None = None, **over: str) -> int:
    values = {"origin": "capture", "kind": "note", **over}
    cur = conn.execute(
        "INSERT INTO proposals(batch_id,origin,kind,payload_json,source_quote,created_utc) VALUES ('b',?,?,'{}','q',?)",
        (values["origin"], values["kind"], NOW),
    )
    assert cur.lastrowid is not None
    if final is not None:
        conn.execute("UPDATE proposals SET status=?, decided_utc=? WHERE id=?", (final, NOW, cur.lastrowid))
    return cur.lastrowid


@pytest.fixture
def old_db(tmp_path: Path) -> sqlite3.Connection:
    """A populated database at schema version 1."""
    conn = dbc.connect(tmp_path / "data" / "app.db")
    migrate.migrate(conn, backups_dir=tmp_path / "data" / "backups", now=STAMP, migrations_dir=only_0001(tmp_path))
    assert migrate.current_version(conn) == 1
    repo.upsert_profile(
        conn, NOW, display_name="Ada", adult_confirmed=1, region="UK", pregnancy_status="trying", log_light=0,
        weight_logging=1, nutrition_panel=1, ed_caution_until_utc=NOW + 99, llm_paused_reason="possible_minor",
    )  # fmt: skip
    accepted = add_proposal(conn, "accepted")
    add_proposal(conn, "rejected", kind="meal", origin="diet_parse")
    add_proposal(conn)  # still open
    repo.insert_condition(
        conn, NOW, name_as_stated="asthma", original_text="asthma", tz="UTC", origin="llm", origin_proposal_id=accepted
    )
    repo.write_audit(
        conn, NOW, table_name="conditions", row_id=1, action="insert", actor="user_confirmed_proposal",
        proposal_id=accepted, diff={"x": 1},
    )  # fmt: skip
    repo.set_setting(conn, "k", {"v": 1}, NOW)
    return conn


# --------------------------------------------------------------------------- the runner


def test_applies_0002_to_a_populated_0001_database_with_a_backup(old_db: sqlite3.Connection, tmp_path: Path) -> None:
    backups = tmp_path / "data" / "backups"
    result = migrate.migrate(old_db, backups_dir=backups, now=STAMP, migrations_dir=upto_0002(tmp_path))
    assert result.applied == (2,)
    assert result.backup is not None
    assert result.backup.name == "app-1-20270102T030405Z.db"
    assert (result.backup.stat().st_mode & 0o777) == 0o600
    copy = sqlite3.connect(result.backup)
    assert copy.execute("PRAGMA user_version").fetchone()[0] == 1
    assert copy.execute("SELECT pregnancy_status FROM profile").fetchone()[0] == "trying"
    assert "sex" not in [r[1] for r in copy.execute("PRAGMA table_info(profile)")]
    copy.close()
    assert migrate.current_version(old_db) == 2


def test_apply_twice_through_the_runner_is_a_no_op(old_db: sqlite3.Connection, tmp_path: Path) -> None:
    backups = tmp_path / "data" / "backups"
    first = migrate.migrate(old_db, backups_dir=backups, now=STAMP, migrations_dir=upto_0002(tmp_path))
    before = schema_objects(old_db, "table")
    again = migrate.migrate(old_db, backups_dir=backups, now=STAMP, migrations_dir=upto_0002(tmp_path))
    assert first.applied == (2,)
    assert again.applied == ()
    assert again.backup is None
    assert schema_objects(old_db, "table") == before
    assert len(list(backups.iterdir())) == 1


def test_fresh_database_gets_both_migrations(tmp_path: Path) -> None:
    conn = dbc.connect(tmp_path / "app.db")
    result = migrate.migrate(conn, backups_dir=tmp_path / "bk", now=STAMP, migrations_dir=upto_0002(tmp_path))
    assert result.applied == (1, 2)
    assert migrate.current_version(conn) == 2
    conn.close()


def test_downgrade_is_refused(tmp_path: Path) -> None:
    conn = dbc.connect(tmp_path / "app.db")
    migrate.migrate(conn, backups_dir=tmp_path / "bk", now=STAMP, migrations_dir=upto_0002(tmp_path))
    older_code = only_0001(tmp_path)
    with pytest.raises(migrate.SchemaTooNewError):
        migrate.assert_schema_supported(conn, older_code)
    with pytest.raises(migrate.SchemaTooNewError):
        migrate.migrate(conn, backups_dir=tmp_path / "bk2", now=STAMP, migrations_dir=older_code)
    assert migrate.current_version(conn) == 2
    assert not (tmp_path / "bk2").exists()
    conn.close()


# --------------------------------------------------------------------------- preservation


def test_profile_data_survives_the_rebuild(old_db: sqlite3.Connection, tmp_path: Path) -> None:
    before = dict(old_db.execute("SELECT * FROM profile").fetchone())
    migrate.migrate(old_db, backups_dir=tmp_path / "bk", now=STAMP, migrations_dir=upto_0002(tmp_path))
    after = dict(old_db.execute("SELECT * FROM profile").fetchone())
    for key, value in before.items():
        assert after[key] == value, key
    assert after["sex"] is None
    assert after["age_band"] is None


def test_proposals_and_rows_that_cite_them_survive(old_db: sqlite3.Connection, tmp_path: Path) -> None:
    before = [tuple(r) for r in old_db.execute("SELECT * FROM proposals ORDER BY id")]
    migrate.migrate(old_db, backups_dir=tmp_path / "bk", now=STAMP, migrations_dir=upto_0002(tmp_path))
    after = [tuple(r) for r in old_db.execute("SELECT * FROM proposals ORDER BY id")]
    assert after == before
    assert old_db.execute("SELECT origin_proposal_id FROM conditions").fetchone()[0] == 1
    assert old_db.execute("SELECT proposal_id FROM audit_log").fetchone()[0] == 1
    assert old_db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert old_db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert old_db.execute("SELECT value_json FROM settings WHERE key='k'").fetchone()[0] == '{"v": 1}'


def test_every_trigger_and_index_survives_byte_for_byte(old_db: sqlite3.Connection, tmp_path: Path) -> None:
    triggers = schema_objects(old_db, "trigger")
    indexes = schema_objects(old_db, "index")
    migrate.migrate(old_db, backups_dir=tmp_path / "bk", now=STAMP, migrations_dir=upto_0002(tmp_path))
    after_triggers = schema_objects(old_db, "trigger")
    after_indexes = schema_objects(old_db, "index")
    for name, sql in triggers.items():
        assert after_triggers.get(name) == sql, name
    for name, sql in indexes.items():
        assert after_indexes.get(name) == sql, name
    assert len(triggers) == 34  # 2 on proposals + 16 gated tables x 2


def test_new_triggers_are_only_added_for_plan_tables(old_db: sqlite3.Connection, tmp_path: Path) -> None:
    old = set(schema_objects(old_db, "trigger"))
    migrate.migrate(old_db, backups_dir=tmp_path / "bk", now=STAMP, migrations_dir=upto_0002(tmp_path))
    added = set(schema_objects(old_db, "trigger")) - old
    assert added
    assert all(name.startswith(("trg_plans_", "trg_plan_items_", "trg_activity_levels_")) for name in added), added


# --------------------------------------------------------------------------- profile CHECKs


@pytest.fixture
def new_conn(tmp_path: Path) -> sqlite3.Connection:
    conn = dbc.connect(tmp_path / "data0002" / "app.db")
    migrate.migrate(conn, backups_dir=tmp_path / "data0002" / "bk", now=STAMP, migrations_dir=upto_0002(tmp_path))
    assert migrate.current_version(conn) == 2
    return conn


@pytest.mark.parametrize("value", [*OLD_PREGNANCY, *NEW_PREGNANCY])
def test_profile_accepts_old_and_new_pregnancy_values(new_conn: sqlite3.Connection, value: str) -> None:
    repo.upsert_profile(new_conn, NOW, pregnancy_status=value)
    assert new_conn.execute("SELECT pregnancy_status FROM profile").fetchone()[0] == value


@pytest.mark.parametrize("value", ["", "yes", "Pregnant", "maybe", "prefer_not_to"])
def test_profile_rejects_other_pregnancy_values(new_conn: sqlite3.Connection, value: str) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        repo.upsert_profile(new_conn, NOW, pregnancy_status=value)


@pytest.mark.parametrize("value", SEX_VALUES)
def test_profile_sex_values(new_conn: sqlite3.Connection, value: str) -> None:
    repo.upsert_profile(new_conn, NOW, sex=value)
    assert new_conn.execute("SELECT sex FROM profile").fetchone()[0] == value


@pytest.mark.parametrize("value", ["", "M", "Female", "prefer_not", "nonbinary"])
def test_profile_rejects_other_sex_values(new_conn: sqlite3.Connection, value: str) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        repo.upsert_profile(new_conn, NOW, sex=value)


def test_profile_sex_and_age_band_start_unset(new_conn: sqlite3.Connection) -> None:
    repo.upsert_profile(new_conn, NOW, display_name="x")
    row = new_conn.execute("SELECT sex, age_band, pregnancy_status FROM profile").fetchone()
    assert (row["sex"], row["age_band"], row["pregnancy_status"]) == (None, None, "not_set")


@pytest.mark.parametrize("value", ["18-64", "65+", "prefer_not", None])
def test_profile_age_band_values(new_conn: sqlite3.Connection, value: str | None) -> None:
    repo.upsert_profile(new_conn, NOW, age_band=value)
    assert new_conn.execute("SELECT age_band FROM profile").fetchone()[0] == value


@pytest.mark.parametrize("value", ["", "<18", "adult", "65"])
def test_profile_rejects_other_age_bands(new_conn: sqlite3.Connection, value: str) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        repo.upsert_profile(new_conn, NOW, age_band=value)


def test_profile_keeps_its_other_checks(new_conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        new_conn.execute("INSERT INTO profile(id,region,updated_utc) VALUES (2,'US',1)")
    with pytest.raises(sqlite3.IntegrityError):
        new_conn.execute("INSERT INTO profile(id,region,updated_utc) VALUES (1,'MARS',1)")
    with pytest.raises(sqlite3.IntegrityError):
        new_conn.execute("INSERT INTO profile(id,region,adult_confirmed,updated_utc) VALUES (1,'US',2,1)")


# --------------------------------------------------------------------------- proposals CHECKs and triggers


@pytest.mark.parametrize("kind", [*NEW_KINDS, *OLD_KINDS])
def test_proposals_accept_old_and_new_kinds(new_conn: sqlite3.Connection, kind: str) -> None:
    add_proposal(new_conn, origin="plan" if kind in NEW_KINDS else "capture", kind=kind)


@pytest.mark.parametrize("origin", ["plan", *OLD_ORIGINS])
def test_proposals_accept_old_and_new_origins(new_conn: sqlite3.Connection, origin: str) -> None:
    add_proposal(new_conn, origin=origin)


@pytest.mark.parametrize("bad", [{"origin": "robot"}, {"kind": "diagnosis"}, {"kind": "plan_item"}, {"origin": ""}])
def test_proposals_still_reject_unknown_values(new_conn: sqlite3.Connection, bad: dict[str, str]) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        add_proposal(new_conn, **bad)


def test_proposal_triggers_still_work_after_the_rebuild(new_conn: sqlite3.Connection) -> None:
    for status in ("accepted", "edited", "rejected", "expired"):
        with pytest.raises(sqlite3.IntegrityError, match="start as proposed"):
            new_conn.execute(
                "INSERT INTO proposals(batch_id,origin,kind,payload_json,source_quote,status,created_utc)"
                " VALUES ('b','plan','activity_plan','{}','q',?,1)",
                (status,),
            )
    pid = add_proposal(new_conn, "rejected", origin="plan", kind="activity_plan")
    with pytest.raises(sqlite3.IntegrityError, match="final"):
        new_conn.execute("UPDATE proposals SET status='accepted' WHERE id=?", (pid,))
    assert repo.decide_proposal(new_conn, add_proposal(new_conn, origin="plan", kind="daily_actions"), "accepted", NOW)


def test_existing_confirm_gates_still_apply_to_a_plan_origin_proposal(new_conn: sqlite3.Connection) -> None:
    open_one = add_proposal(new_conn, origin="plan", kind="food_pattern_suggestions")
    with pytest.raises(sqlite3.IntegrityError, match="unconfirmed proposal"):
        repo.insert_goal(new_conn, NOW, statement="x", original_text="x", tz="UTC", origin_proposal_id=open_one)
    assert repo.llm_rows_without_accepted_proposal(new_conn) == {}


# --------------------------------------------------------------------------- plan tables: gate and shape


def plan_proposal(conn: sqlite3.Connection, final: str | None = "accepted", kind: str = "activity_plan") -> int:
    return add_proposal(conn, final, origin="plan", kind=kind)


def insert_plan(conn: sqlite3.Connection, proposal_id: int | None, *, area: str = "activity", **extra: object) -> int:
    values: dict[str, object] = {
        "area": area, "week_start": "2027-01-04", "ruleset_version": "plans/v1", "origin_proposal_id": proposal_id,
        "created_utc": NOW, "updated_utc": NOW, **extra,
    }  # fmt: skip
    names = ", ".join(values)
    cur = conn.execute(f"INSERT INTO plans({names}) VALUES ({', '.join('?' for _ in values)})", tuple(values.values()))
    assert cur.lastrowid is not None
    return cur.lastrowid


def test_plan_tables_exist(new_conn: sqlite3.Connection) -> None:
    names = {r[0] for r in new_conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(PLAN_TABLES) <= names


def test_a_plan_cannot_exist_without_a_proposal(new_conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        insert_plan(new_conn, None)
    with pytest.raises(sqlite3.IntegrityError):
        insert_plan(new_conn, 424242)


@pytest.mark.parametrize("state", [None, "rejected", "expired"])
def test_a_plan_cannot_cite_an_unaccepted_proposal(new_conn: sqlite3.Connection, state: str | None) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="unconfirmed proposal"):
        insert_plan(new_conn, plan_proposal(new_conn, state))


def test_a_plan_cannot_say_it_came_from_a_model_or_a_user(new_conn: sqlite3.Connection) -> None:
    for origin in ("llm", "user", "robot"):
        with pytest.raises(sqlite3.IntegrityError):
            insert_plan(new_conn, plan_proposal(new_conn), origin=origin)


@pytest.mark.parametrize("state", ["accepted", "edited"])
def test_a_plan_can_cite_an_accepted_plan_proposal(new_conn: sqlite3.Connection, state: str) -> None:
    assert insert_plan(new_conn, plan_proposal(new_conn, state)) > 0


def test_a_plan_must_cite_a_plan_proposal_of_the_matching_kind(new_conn: sqlite3.Connection) -> None:
    capture = add_proposal(new_conn, "accepted")  # origin capture, kind note
    with pytest.raises(sqlite3.IntegrityError):
        insert_plan(new_conn, capture)
    wrong_kind = plan_proposal(new_conn, kind="food_pattern_suggestions")
    with pytest.raises(sqlite3.IntegrityError):
        insert_plan(new_conn, wrong_kind, area="activity")
    for area, kind in (("nutrition", "food_pattern_suggestions"), ("sleep", "sleep_suggestions"),
                       ("daily", "daily_actions"), ("activity", "activity_plan")):  # fmt: skip
        insert_plan(new_conn, plan_proposal(new_conn, kind=kind), area=area)


def test_one_plan_per_proposal(new_conn: sqlite3.Connection) -> None:
    pid = plan_proposal(new_conn)
    insert_plan(new_conn, pid)
    with pytest.raises(sqlite3.IntegrityError):
        insert_plan(new_conn, pid)


def test_plan_origin_columns_are_write_once(new_conn: sqlite3.Connection) -> None:
    first, second = plan_proposal(new_conn), plan_proposal(new_conn)
    plan = insert_plan(new_conn, first)
    for sql, params in (
        ("UPDATE plans SET origin_proposal_id=? WHERE id=?", (second, plan)),
        ("UPDATE plans SET origin_proposal_id=NULL WHERE id=?", (plan,)),
        ("UPDATE plans SET origin='llm' WHERE id=?", (plan,)),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            new_conn.execute(sql, params)
    new_conn.execute("UPDATE plans SET origin_proposal_id=?, status='superseded' WHERE id=?", (first, plan))


def test_plan_value_checks(new_conn: sqlite3.Connection) -> None:
    for bad in ({"area": "weight"}, {"status": "done"}, {"week_start": "next week"}):
        with pytest.raises(sqlite3.IntegrityError):
            insert_plan(new_conn, plan_proposal(new_conn), **bad)  # type: ignore[arg-type]


def item_sql(plan: int, /, **over: object) -> tuple[str, tuple[object, ...]]:
    values: dict[str, object] = {
        "plan_id": plan, "position": 0, "rule_id": "act.spread_out", "kind": "activity", "text": "Walk",
        "source_id": "cdc.pa", "source_url": "https://www.cdc.gov/x", "quoted_line": "some activity",
        "checked_on": "2026-11-01", "created_utc": NOW, **over,
    }  # fmt: skip
    return (
        f"INSERT INTO plan_items({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
        tuple(values.values()),
    )


def test_plan_items_shape_and_state_rules(new_conn: sqlite3.Connection) -> None:
    plan = insert_plan(new_conn, plan_proposal(new_conn))
    sql, params = item_sql(plan)
    cur = new_conn.execute(sql, params)
    item = cur.lastrowid
    first = new_conn.execute("SELECT user_state, decided_utc FROM plan_items WHERE id=?", (item,)).fetchone()
    assert tuple(first) == ("none", None)
    new_conn.execute("UPDATE plan_items SET user_state='ticked', decided_utc=? WHERE id=?", (NOW, item))
    new_conn.execute("UPDATE plan_items SET user_state='skipped', decided_utc=? WHERE id=?", (NOW, item))
    new_conn.execute("UPDATE plan_items SET user_state='none', decided_utc=NULL WHERE id=?", (item,))
    for bad_sql in (
        "UPDATE plan_items SET user_state='done' WHERE id=?",
        "UPDATE plan_items SET user_state='ticked' WHERE id=?",  # a decision needs its time
        "UPDATE plan_items SET decided_utc=5 WHERE id=?",  # and a time needs a decision
    ):
        with pytest.raises(sqlite3.IntegrityError):
            new_conn.execute(bad_sql, (item,))


@pytest.mark.parametrize(
    "bad",
    [{"kind": "Often!"}, {"kind": ""}, {"text": ""}, {"source_url": "ftp://x"}, {"checked_on": "yesterday"},
     {"position": -1}, {"plan_id": 999}],
)  # fmt: skip
def test_plan_items_reject_bad_values(new_conn: sqlite3.Connection, bad: dict[str, object]) -> None:
    plan = insert_plan(new_conn, plan_proposal(new_conn))
    sql, params = item_sql(plan, **bad)
    with pytest.raises(sqlite3.IntegrityError):
        new_conn.execute(sql, params)


def test_plan_item_content_is_immutable_only_the_person_state_changes(new_conn: sqlite3.Connection) -> None:
    plan = insert_plan(new_conn, plan_proposal(new_conn))
    sql, params = item_sql(plan)
    item = new_conn.execute(sql, params).lastrowid
    other_plan = insert_plan(new_conn, plan_proposal(new_conn))
    for column, value in (("text", "Run"), ("quoted_line", "x"), ("source_id", "x"), ("source_url", "https://x.org"),
                          ("checked_on", "2027-01-01"), ("rule_id", "x"), ("kind", "recovery"), ("plan_id", other_plan),
                          ("position", 3)):  # fmt: skip
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            new_conn.execute(f"UPDATE plan_items SET {column}=? WHERE id=?", (value, item))


def test_one_item_per_position(new_conn: sqlite3.Connection) -> None:
    plan = insert_plan(new_conn, plan_proposal(new_conn))
    new_conn.execute(*item_sql(plan))
    with pytest.raises(sqlite3.IntegrityError):
        new_conn.execute(*item_sql(plan))


def level_sql(proposal_id: int | None, **over: object) -> tuple[str, tuple[object, ...]]:
    values: dict[str, object] = {
        "week": "2027-01-04", "minutes": 20, "strength_days": 0, "level_id": 0, "change_kind": "start",
        "set_on": "2027-01-05", "set_by_accepted_proposal": proposal_id, "created_utc": NOW, **over,
    }  # fmt: skip
    return (
        f"INSERT INTO activity_levels({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
        tuple(values.values()),
    )


def test_a_level_needs_an_accepted_activity_proposal(new_conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        new_conn.execute(*level_sql(None))
    for state in (None, "rejected", "expired"):
        with pytest.raises(sqlite3.IntegrityError, match="unconfirmed proposal"):
            new_conn.execute(*level_sql(plan_proposal(new_conn, state)))
    with pytest.raises(sqlite3.IntegrityError, match="unconfirmed proposal"):
        new_conn.execute(*level_sql(plan_proposal(new_conn, kind="food_pattern_suggestions")))
    with pytest.raises(sqlite3.IntegrityError, match="unconfirmed proposal"):
        new_conn.execute(*level_sql(add_proposal(new_conn, "accepted")))  # a capture proposal is not a plan proposal
    new_conn.execute(*level_sql(plan_proposal(new_conn)))
    new_conn.execute(
        *level_sql(plan_proposal(new_conn, kind="activity_step_offer"), level_id=1, change_kind="increase", minutes=30)
    )


def test_level_history_is_append_only_and_checked(new_conn: sqlite3.Connection) -> None:
    pid = plan_proposal(new_conn)
    rid = new_conn.execute(*level_sql(pid)).lastrowid
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        new_conn.execute("UPDATE activity_levels SET minutes=150 WHERE id=?", (rid,))
    for bad in ({"minutes": 0}, {"minutes": 601}, {"strength_days": 8}, {"strength_days": -1},
                {"change_kind": "jump"}, {"week": "x"}, {"level_id": 1}, {"minutes": "lots"}):  # fmt: skip
        with pytest.raises(sqlite3.IntegrityError):
            new_conn.execute(*level_sql(plan_proposal(new_conn), **bad))  # type: ignore[arg-type]
    with pytest.raises(sqlite3.IntegrityError):  # level ids are unique
        new_conn.execute(*level_sql(plan_proposal(new_conn)))


def test_adaptation_log_takes_a_reason_code_and_no_free_text(new_conn: sqlite3.Connection) -> None:
    plan = insert_plan(new_conn, plan_proposal(new_conn))
    sql = "INSERT INTO plan_adaptations(plan_id,adaptation,reason_code,created_utc) VALUES (?,?,?,?)"
    for ok in ("symptom_recent", "gate.pregnancy", "low_energy"):
        new_conn.execute(sql, (plan, "hold", ok, NOW))
    for bad in ("I slept badly and felt dizzy", "Symptom_Recent", "", "x" * 41, "a b", "123", "my knee hurts"):
        with pytest.raises(sqlite3.IntegrityError):
            new_conn.execute(sql, (plan, "hold", bad, NOW))
    with pytest.raises(sqlite3.IntegrityError):
        new_conn.execute(sql, (plan, "speed_up", "gate", NOW))
    assert {r["name"] for r in new_conn.execute("PRAGMA table_info(plan_adaptations)")} == {
        "id", "plan_id", "adaptation", "reason_code", "created_utc",
    }  # fmt: skip


def test_progress_snapshots_hold_counts_only(new_conn: sqlite3.Connection) -> None:
    plan = insert_plan(new_conn, plan_proposal(new_conn))
    cols = list(new_conn.execute("PRAGMA table_info(plan_progress_snapshots)"))
    text_columns = {r["name"] for r in cols if r["type"] != "INTEGER"}
    assert text_columns == {"week_start"}
    sql = (
        "INSERT INTO plan_progress_snapshots(plan_id,week_start,items_total,items_ticked,items_skipped,"
        "logged_minutes,sessions_planned,sessions_done,created_utc) VALUES (?,?,?,?,?,?,?,?,?)"
    )
    new_conn.execute(sql, (plan, "2027-01-04", 5, 2, 1, 60, 4, 3, NOW))
    for params in (
        (plan, "2027-01-04", 5, 2, 1, 60, 4, 3, NOW),  # one snapshot per plan and week
        (plan, "2027-01-11", -1, 0, 0, 0, 0, 0, NOW),
        (plan, "2027-01-11", 5, 4, 3, 0, 0, 0, NOW),  # ticked + skipped over the total
        (plan, "2027-01-11", "five", 0, 0, 0, 0, 0, NOW),  # text in a count column
        (plan, "2027-01-11", 5, 1, 0, "an hour", 0, 0, NOW),
        (plan, "soon", 5, 0, 0, 0, 0, 0, NOW),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            new_conn.execute(sql, params)


def test_plan_children_go_with_their_plan(new_conn: sqlite3.Connection) -> None:
    plan = insert_plan(new_conn, plan_proposal(new_conn))
    new_conn.execute(*item_sql(plan))
    new_conn.execute(
        "INSERT INTO plan_adaptations(plan_id,adaptation,reason_code,created_utc) VALUES (?,'hold','gate',?)",
        (plan, NOW),
    )
    new_conn.execute("DELETE FROM plans WHERE id=?", (plan,))
    assert new_conn.execute("SELECT count(*) FROM plan_items").fetchone()[0] == 0
    assert new_conn.execute("SELECT count(*) FROM plan_adaptations").fetchone()[0] == 0


def test_the_audit_query_covers_the_plans_table(new_conn: sqlite3.Connection) -> None:
    insert_plan(new_conn, plan_proposal(new_conn))
    assert repo.llm_rows_without_accepted_proposal(new_conn) == {}
    assert "plans" in repo.TABLES
