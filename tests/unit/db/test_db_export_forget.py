from __future__ import annotations

import json
import os
import sqlite3
import stat
from pathlib import Path

import pytest
from dbtestlib import NOW

from vitalis import paths
from vitalis.db import connection as dbc
from vitalis.db import migrate, plan_repo, repo
from vitalis.safety import events

MARKER = "zqxjv-unique-marker-7781"


def seed(conn: sqlite3.Connection) -> None:
    repo.insert_symptom(conn, NOW, symptom_as_stated=MARKER, original_text=MARKER, tz="UTC")
    repo.insert_lab_result(
        conn, NOW, analyte_as_printed="Ferritin", value_as_printed="30", unit_as_printed="ug/L",
        range_as_printed="15-150", original_text="Ferritin 30 ug/L 15-150", tz="UTC",
    )  # fmt: skip
    repo.insert_capture(conn, NOW, source="text", raw_text=MARKER, tz="UTC", status="new")
    repo.set_setting(conn, "k", {"v": MARKER}, NOW)
    repo.upsert_profile(conn, NOW, display_name=MARKER)
    repo.record_search(
        conn, NOW, outgoing_query="q", source_urls=["https://x.org/"], redaction_summary={},
        user_approved=True, mode="m", status="ok",
    )  # fmt: skip
    sid = repo.insert_row(
        conn, "source_docs", {"kind": "lab_report", "text": MARKER, "sha256": "0" * 64, "created_utc": NOW}
    )
    assert sid > 0
    seed_plan(conn)


PLAN_TABLES = ("plans", "plan_items", "activity_levels", "plan_adaptations", "plan_progress_snapshots")


def seed_plan(conn: sqlite3.Connection) -> int:
    """An accepted activity plan, a level, an adaptation and a snapshot; the marker is in item and payload text."""
    proposal = plan_repo.save_plan_proposal(
        conn, NOW, kind="activity_plan", week_start="2027-01-04", ruleset_version="plans/v1",
        items=[
            plan_repo.PlanItemRecord("act.x", "activity", MARKER, "cdc.x", "https://cdc.gov/x", MARKER, "2026-11-01")
        ],
        level=(20, 0),
    )  # fmt: skip
    plan_id = plan_repo.accept_plan_proposal(conn, proposal, NOW)
    plan_repo.record_adaptation(conn, NOW, plan_id=plan_id, adaptation="hold", reason_code="symptom_recent")
    plan_repo.record_progress_snapshot(
        conn, NOW, plan_id=plan_id, week_start="2027-01-04", items_total=1, items_ticked=1, items_skipped=0
    )
    return plan_id


def mode(path: Path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_export_contains_everything_with_a_header(conn: sqlite3.Connection, tmp_path: Path) -> None:
    seed(conn)
    dest = tmp_path / "out" / "export.json"
    result = repo.export_all(conn, dest, NOW)
    assert result == dest
    assert mode(dest) == 0o600
    data = json.loads(dest.read_text(encoding="utf-8"))
    assert "contains your health information" in data["notice"]
    assert data["schema_version"] == migrate.current_version(conn)
    assert data["exported_utc"] == NOW
    tables = data["tables"]
    assert set(tables) >= {"symptom_log", "lab_results", "captures", "settings", "profile", "search_log", "source_docs"}
    assert tables["symptom_log"][0]["symptom_as_stated"] == MARKER
    lab = tables["lab_results"][0]
    assert (lab["analyte_as_printed"], lab["value_as_printed"], lab["unit_as_printed"]) == ("Ferritin", "30", "ug/L")
    assert lab["range_as_printed"] == "15-150"
    # every table in the database is exported, including empty ones and soft-deleted rows
    names = {
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
    }
    assert set(tables) == names


def test_export_contains_the_plan_tables(conn: sqlite3.Connection, tmp_path: Path) -> None:
    seed(conn)
    data = json.loads(repo.export_all(conn, tmp_path / "plans.json", NOW).read_text(encoding="utf-8"))
    tables = data["tables"]
    assert set(PLAN_TABLES) <= set(tables)
    for name in PLAN_TABLES:
        assert len(tables[name]) == 1, name
    assert tables["plan_items"][0]["text"] == MARKER
    assert tables["plan_items"][0]["quoted_line"] == MARKER
    assert tables["plans"][0]["area"] == "activity"
    assert tables["activity_levels"][0]["minutes"] == 20
    assert tables["plan_adaptations"][0]["reason_code"] == "symptom_recent"
    plan_proposal = [p for p in tables["proposals"] if p["origin"] == "plan"]
    assert len(plan_proposal) == 1 and MARKER in plan_proposal[0]["payload_json"]


def test_export_includes_soft_deleted_rows(conn: sqlite3.Connection, tmp_path: Path) -> None:
    rid = repo.insert_condition(conn, NOW, name_as_stated="x", original_text="x", tz="UTC")
    repo.soft_delete(conn, "conditions", rid, NOW + 1)
    data = json.loads(repo.export_all(conn, tmp_path / "e.json", NOW).read_text(encoding="utf-8"))
    assert data["tables"]["conditions"][0]["deleted_utc"] == NOW + 1


def test_export_refuses_to_overwrite_and_never_loosens_mode(conn: sqlite3.Connection, tmp_path: Path) -> None:
    dest = tmp_path / "e.json"
    old = os.umask(0o000)
    try:
        repo.export_all(conn, dest, NOW)
    finally:
        os.umask(old)
    assert mode(dest) == 0o600
    with pytest.raises(FileExistsError):
        repo.export_all(conn, dest, NOW)
    repo.export_all(conn, dest, NOW, overwrite=True)
    assert mode(dest) == 0o600


def test_export_refuses_symlink_destination(conn: sqlite3.Connection, tmp_path: Path) -> None:
    target = tmp_path / "victim"
    target.write_text("keep")
    link = tmp_path / "e.json"
    link.symlink_to(target)
    with pytest.raises(OSError):
        repo.export_all(conn, link, NOW, overwrite=True)
    assert target.read_text() == "keep"


def test_forget_requires_the_exact_phrase(conn: sqlite3.Connection) -> None:
    seed(conn)
    for bad in ("", "yes", "forget everything", "FORGET EVERYTHING ", True, None):
        with pytest.raises(repo.ConfirmationRequiredError):
            repo.forget_everything(conn, confirm=bad)  # type: ignore[arg-type]
    assert conn.execute("SELECT count(*) FROM symptom_log").fetchone()[0] == 1


def test_forget_empties_every_table_and_keeps_the_schema(conn: sqlite3.Connection, db_path: Path) -> None:
    seed(conn)
    version = migrate.current_version(conn)
    report = repo.forget_everything(conn, confirm=repo.FORGET_PHRASE)
    assert report.rows_deleted > 0
    for (name,) in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall():
        assert conn.execute(f"SELECT count(*) FROM {name}").fetchone()[0] == 0, name  # noqa: S608
    assert migrate.current_version(conn) == version
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    # the database still works afterwards, and the gate triggers are still in place
    repo.insert_goal(conn, NOW, statement="again", original_text="x", tz="UTC")
    with pytest.raises(sqlite3.IntegrityError):
        repo.insert_goal(conn, NOW, statement="x", original_text="x", tz="UTC", origin="llm")


def test_forget_empties_the_plan_tables_and_the_plan_proposals(conn: sqlite3.Connection) -> None:
    seed(conn)
    for name in PLAN_TABLES:
        assert conn.execute(f"SELECT count(*) FROM {name}").fetchone()[0] == 1, name  # noqa: S608
    repo.forget_everything(conn, confirm=repo.FORGET_PHRASE)
    for name in (*PLAN_TABLES, "proposals", "audit_log"):
        assert conn.execute(f"SELECT count(*) FROM {name}").fetchone()[0] == 0, name  # noqa: S608
    # the plan helpers still work on the emptied database
    seed_plan(conn)


def test_forget_leaves_no_trace_in_the_database_or_wal_files(conn: sqlite3.Connection, db_path: Path) -> None:
    seed(conn)
    repo.forget_everything(conn, confirm=repo.FORGET_PHRASE)
    conn.close()
    for candidate in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm")):
        if candidate.exists():
            assert MARKER.encode() not in candidate.read_bytes(), candidate


def test_forget_without_secure_delete_would_leave_a_trace(db_path: Path) -> None:
    """Control for the test above: plain DELETE keeps the bytes on the free list, so the test can fail."""
    conn = dbc.connect(db_path)
    migrate.migrate(conn, backups_dir=db_path.parent / "bk", now=None)
    conn.execute("PRAGMA secure_delete=OFF")
    seed(conn)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.execute("DELETE FROM symptom_log")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert MARKER.encode() in db_path.read_bytes()
    conn.close()


def test_forget_removes_backups_and_export_files_listed(conn: sqlite3.Connection, db_path: Path) -> None:
    seed(conn)
    backups = db_path.parent / "backups"
    backups.mkdir(exist_ok=True, mode=0o700)
    old = backups / "app-0-20270101T000000Z.db"
    old.write_bytes(MARKER.encode() * 10)
    keep = backups / "notes.txt"  # only our own backup files are removed
    keep.write_text("mine")
    report = repo.forget_everything(conn, confirm=repo.FORGET_PHRASE, backups_dir=backups)
    assert not old.exists()
    assert keep.exists()
    assert report.backups_removed == 1


def test_forget_rotates_the_safety_event_key(conn: sqlite3.Connection) -> None:
    before = events.excerpt_hash("hello there")
    assert events.secret_path().exists()
    repo.forget_everything(conn, confirm=repo.FORGET_PHRASE)
    assert not events.secret_path().exists()
    assert events.excerpt_hash("hello there") != before
    assert paths.data_dir().exists()
