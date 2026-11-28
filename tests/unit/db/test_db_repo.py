from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from dbtestlib import NOW

from vitalis.db import connection as dbc
from vitalis.db import repo
from vitalis.safety.events import SafetyEvent, excerpt_hash


def new_proposal(conn: sqlite3.Connection, kind: str = "note") -> int:
    return repo.insert_proposal(
        conn, NOW, batch_id="b1", origin="capture", kind=kind, payload_json="{}", source_quote="q"
    )


def test_insert_get_list_update_roundtrip(conn: sqlite3.Connection) -> None:
    rid = repo.insert_symptom(
        conn, NOW, symptom_as_stated="headache", severity=4, original_text="headache, about a 4", tz="Europe/London"
    )
    row = repo.get_row(conn, "symptom_log", rid)
    assert row is not None
    assert row["symptom_as_stated"] == "headache"
    assert row["created_utc"] == row["updated_utc"] == NOW
    assert row["origin"] == "user"
    assert repo.update_row(conn, "symptom_log", rid, {"severity": 6}, now_utc=NOW + 5)
    row = repo.get_row(conn, "symptom_log", rid)
    assert row is not None
    assert (row["severity"], row["updated_utc"]) == (6, NOW + 5)
    assert [r["id"] for r in repo.list_rows(conn, "symptom_log", where={"severity": 6})] == [rid]


def test_unknown_table_and_column_are_rejected(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError):
        repo.get_row(conn, "sqlite_master; DROP TABLE goals", 1)
    with pytest.raises(ValueError):
        repo.insert_row(conn, "goals", {"statement; DROP TABLE goals": "x"})
    with pytest.raises(ValueError):
        repo.list_rows(conn, "goals", order_by="id; DROP TABLE goals")
    with pytest.raises(ValueError):
        repo.update_row(conn, "goals", 1, {"diagnosis": "x"})


def test_values_are_bound_not_interpolated(conn: sqlite3.Connection) -> None:
    evil = "x'); DROP TABLE goals; --"
    rid = repo.insert_goal(conn, NOW, statement=evil, original_text=evil, tz="UTC")
    row = repo.get_row(conn, "goals", rid)
    assert row is not None
    assert row["statement"] == evil
    assert conn.execute("SELECT count(*) FROM goals").fetchone()[0] == 1


def test_lab_result_is_stored_exactly_as_printed(conn: sqlite3.Connection) -> None:
    rid = repo.insert_lab_result(
        conn, NOW, analyte_as_printed="  LDL-C ", value_as_printed="<0.50", value_num=0.5, comparator="<",
        unit_as_printed="mmol/L", range_as_printed="0.00 - 3.00", flag_as_printed="H",
        original_text="LDL-C <0.50 mmol/L (0.00 - 3.00) H", tz="UTC",
    )  # fmt: skip
    row = repo.get_row(conn, "lab_results", rid)
    assert row is not None
    assert row["analyte_as_printed"] == "  LDL-C "  # nothing is trimmed, normalised or converted
    assert row["value_as_printed"] == "<0.50"
    assert row["unit_as_printed"] == "mmol/L"
    assert row["range_as_printed"] == "0.00 - 3.00"
    assert row["flag_as_printed"] == "H"


def test_lab_comparator_is_checked(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        repo.insert_lab_result(
            conn, NOW, analyte_as_printed="a", value_as_printed="1", comparator="~", original_text="x", tz="UTC"
        )


def test_settings_roundtrip_and_overwrite(conn: sqlite3.Connection) -> None:
    assert repo.get_setting(conn, "missing", default=7) == 7
    repo.set_setting(conn, "k", {"a": [1, 2]}, NOW)
    repo.set_setting(conn, "k", {"a": [3]}, NOW + 1)
    assert repo.get_setting(conn, "k") == {"a": [3]}
    assert conn.execute("SELECT count(*) FROM settings").fetchone()[0] == 1


def test_profile_defaults_are_log_light(conn: sqlite3.Connection) -> None:
    assert repo.get_profile(conn) is None
    repo.upsert_profile(conn, NOW, region="UK")
    profile = repo.get_profile(conn)
    assert profile is not None
    assert (profile["region"], profile["log_light"], profile["weight_logging"], profile["nutrition_panel"]) == (
        "UK", 1, 0, 0,
    )  # fmt: skip
    repo.upsert_profile(conn, NOW + 1, weight_logging=1)
    profile = repo.get_profile(conn)
    assert profile is not None
    assert (profile["region"], profile["weight_logging"], profile["updated_utc"]) == ("UK", 1, NOW + 1)
    with pytest.raises(ValueError):
        repo.upsert_profile(conn, NOW, id=2)


def test_context_section_versions(conn: sqlite3.Connection) -> None:
    repo.set_context_section(conn, "routines", "walk at 7", NOW)
    repo.set_context_section(conn, "routines", "walk at 8", NOW + 1)
    row = repo.get_context_section(conn, "routines")
    assert row is not None
    assert (row["body"], row["version"]) == ("walk at 8", 2)


def test_decide_proposal_is_conditional(conn: sqlite3.Connection) -> None:
    pid = new_proposal(conn)
    assert repo.decide_proposal(conn, pid, "accepted", NOW)
    assert not repo.decide_proposal(conn, pid, "rejected", NOW)
    with pytest.raises(ValueError):
        repo.decide_proposal(conn, pid, "proposed", NOW)  # type: ignore[arg-type]


def test_accepted_proposal_lets_a_model_row_in(conn: sqlite3.Connection) -> None:
    pid = new_proposal(conn, "goal")
    with pytest.raises(sqlite3.IntegrityError):
        repo.insert_goal(conn, NOW, statement="x", original_text="x", tz="UTC", origin="llm", origin_proposal_id=pid)
    repo.decide_proposal(conn, pid, "accepted", NOW)
    gid = repo.insert_goal(conn, NOW, statement="x", original_text="x", tz="UTC", origin="llm", origin_proposal_id=pid)
    assert gid > 0
    assert repo.llm_rows_without_accepted_proposal(conn) == {}


def test_audit_query_finds_llm_rows_that_bypassed_the_gate(conn: sqlite3.Connection) -> None:
    pid = new_proposal(conn, "goal")
    repo.decide_proposal(conn, pid, "accepted", NOW)
    gid = repo.insert_goal(conn, NOW, statement="x", original_text="x", tz="UTC", origin="llm", origin_proposal_id=pid)
    # simulate tampering: drop the trigger, then rewrite the proposal state behind the gate's back
    conn.execute("DROP TRIGGER trg_proposals_decision_final")
    conn.execute("UPDATE proposals SET status='rejected' WHERE id=?", (pid,))
    assert repo.llm_rows_without_accepted_proposal(conn) == {"goals": [gid]}


def test_safety_event_stores_hash_only(conn: sqlite3.Connection) -> None:
    text = "my private words about my chest"
    event = SafetyEvent("red_flag", "rf.chest", "v3", "pre", "acute", "hold_capture_show_card", excerpt_hash(text))
    eid = repo.record_safety_event(conn, event, NOW)
    row = repo.get_row(conn, "safety_events", eid)
    assert row is not None
    assert row["excerpt_hash"] == event.excerpt_hash
    assert len(row["excerpt_hash"]) == 64
    dump = " ".join(str(v) for v in dict(row).values())
    assert "private" not in dump
    assert "chest" not in dump.replace("rf.chest", "")


def test_safety_event_with_raw_text_instead_of_hash_is_refused(conn: sqlite3.Connection) -> None:
    bad = SafetyEvent("crisis", "c.1", "v1", "pre", None, "show", "I want to end it")
    with pytest.raises(ValueError):
        repo.record_safety_event(conn, bad, NOW)
    assert conn.execute("SELECT count(*) FROM safety_events").fetchone()[0] == 0


def test_record_search_keeps_minimised_query_and_urls_only(conn: sqlite3.Connection) -> None:
    sid = repo.record_search(
        conn, NOW, outgoing_query="vitamin d guidance adults",
        source_urls=["https://www.nhs.uk/vitamin-d/", "https://ods.od.nih.gov/factsheets/VitaminD/"],
        redaction_summary={"names": 1, "dates": 2}, user_approved=True, mode="consent", status="ok",
    )  # fmt: skip
    row = repo.get_row(conn, "search_log", sid)
    assert row is not None
    assert row["outgoing_query"] == "vitamin d guidance adults"
    assert "nhs.uk" in row["source_urls_json"]
    assert row["user_approved"] == 1
    assert "names" in row["redaction_summary_json"]


def test_record_search_rejects_bad_urls_and_non_count_summaries(conn: sqlite3.Connection) -> None:
    kwargs = dict(outgoing_query="q", user_approved=True, mode="m", status="ok")
    with pytest.raises(ValueError):
        repo.record_search(conn, NOW, source_urls=["javascript:alert(1)"], redaction_summary={}, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        repo.record_search(conn, NOW, source_urls=[], redaction_summary={"name": "Jane Doe"}, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        repo.record_search(conn, NOW, source_urls=[], redaction_summary={}, **{**kwargs, "outgoing_query": ""})  # type: ignore[arg-type]
    assert conn.execute("SELECT count(*) FROM search_log").fetchone()[0] == 0


def test_audit_roundtrip(conn: sqlite3.Connection) -> None:
    aid = repo.write_audit(conn, NOW, table_name="goals", row_id=1, action="insert", actor="user", diff={"a": 1})
    row = repo.get_row(conn, "audit_log", aid)
    assert row is not None
    assert row["actor"] == "user"
    with pytest.raises(sqlite3.IntegrityError):
        repo.write_audit(conn, NOW, table_name="goals", row_id=1, action="insert", actor="llm")  # type: ignore[arg-type]


def test_soft_delete_hides_but_keeps_and_hard_delete_removes(conn: sqlite3.Connection) -> None:
    rid = repo.insert_condition(conn, NOW, name_as_stated="asthma", original_text="asthma", tz="UTC")
    assert repo.soft_delete(conn, "conditions", rid, NOW + 1)
    assert repo.list_rows(conn, "conditions") == []
    assert len(repo.list_rows(conn, "conditions", include_deleted=True)) == 1
    assert not repo.soft_delete(conn, "conditions", rid, NOW + 2)  # already deleted
    assert repo.restore(conn, "conditions", rid, NOW + 3)
    assert len(repo.list_rows(conn, "conditions")) == 1
    assert repo.hard_delete(conn, "conditions", rid)
    assert repo.get_row(conn, "conditions", rid) is None
    assert not repo.hard_delete(conn, "conditions", rid)


def test_soft_delete_rejects_tables_without_the_column(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError):
        repo.soft_delete(conn, "settings", 1, NOW)


def test_hard_delete_of_a_meal_cascades_to_items(conn: sqlite3.Connection) -> None:
    mid = repo.insert_meal(conn, NOW, meal_text="oats", eaten_local="2027-01-01T08:00", original_text="oats", tz="UTC")
    repo.insert_row(conn, "diet_items", {"diet_log_id": mid, "item_as_stated": "oats"})
    repo.hard_delete(conn, "diet_log", mid)
    assert conn.execute("SELECT count(*) FROM diet_items").fetchone()[0] == 0


def test_transactions_roll_back_whole_units(db_path: Path, conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError), dbc.write_tx(conn):
        repo.insert_goal(conn, NOW, statement="kept?", original_text="x", tz="UTC")
        repo.insert_goal(conn, NOW, statement=None, original_text="x", tz="UTC")  # type: ignore[arg-type]
    assert conn.execute("SELECT count(*) FROM goals").fetchone()[0] == 0
