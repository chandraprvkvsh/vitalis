# ruff: noqa: S608
"""The confirm gate: model-originated rows need an accepted proposal (PLAN section 4, 'Confirm gate')."""

from __future__ import annotations

import sqlite3

import pytest
from dbtestlib import NOW
from test_db_schema import GATED

# the smallest valid insert for each gated table, as a mapping of column to value
MINIMAL: dict[str, dict[str, object]] = {
    "conditions": {"name_as_stated": "x"},
    "goals": {"statement": "x"},
    "issues": {"title": "x"},
    "medications": {"kind": "otc", "name_as_stated": "x"},
    "symptom_log": {"symptom_as_stated": "x"},
    "diet_log": {"meal_text": "x", "eaten_local": "2027-01-01T08:00"},
    "diet_notes": {"kind": "note", "body": "x"},
    "activity_log": {"activity_as_stated": "x"},
    "sleep_log": {"night_of": "2027-01-01"},
    "mood_log": {"mood_as_stated": "x", "logged_local": "2027-01-01T08:00"},
    "lab_results": {"analyte_as_printed": "x", "value_as_printed": "1"},
    "measurements": {"kind": "other", "value_as_stated": "1", "measured_local": "2027-01-01T08:00"},
    "habits": {"action": "x"},
    "appointments": {"title": "x", "start_local": "2027-01-01T08:00", "tz": "UTC", "start_utc": 1},
    "clinician_questions": {"question": "x"},
    "reminders": {"target_table": "none", "title": "x", "fire_local": "2027-01-01T08:00", "class": "explicit"},
}
SHARED_TABLES = set(GATED) - {"appointments", "clinician_questions", "reminders"}


def insert(conn: sqlite3.Connection, table: str, **extra: object) -> int:
    values: dict[str, object] = dict(MINIMAL[table])
    values["created_utc"] = NOW
    if table in SHARED_TABLES:
        values.update(original_text="x", tz="UTC", updated_utc=NOW)
    if table == "appointments":
        values["updated_utc"] = NOW
    values.update(extra)
    names = ", ".join(f'"{n}"' for n in values)
    marks = ", ".join("?" for _ in values)
    cur = conn.execute(f"INSERT INTO {table}({names}) VALUES ({marks})", tuple(values.values()))
    assert cur.lastrowid is not None
    return cur.lastrowid


def proposal(conn: sqlite3.Connection, final: str | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO proposals(batch_id,origin,kind,payload_json,source_quote,created_utc)"
        " VALUES ('b','capture','note','{}','q',?)",
        (NOW,),
    )
    assert cur.lastrowid is not None
    if final is not None:
        conn.execute("UPDATE proposals SET status=?, decided_utc=? WHERE id=?", (final, NOW, cur.lastrowid))
    return cur.lastrowid


def test_every_gated_table_has_a_minimal_insert_that_works(conn: sqlite3.Connection) -> None:
    for table in GATED:
        insert(conn, table)


@pytest.mark.parametrize("table", GATED)
def test_llm_row_without_any_proposal_aborts(conn: sqlite3.Connection, table: str) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="unconfirmed proposal"):
        insert(conn, table, origin="llm")


@pytest.mark.parametrize("table", GATED)
@pytest.mark.parametrize("state", [None, "rejected", "expired"])
def test_llm_row_citing_unaccepted_proposal_aborts(conn: sqlite3.Connection, table: str, state: str | None) -> None:
    pid = proposal(conn, state)
    with pytest.raises(sqlite3.IntegrityError, match="unconfirmed proposal"):
        insert(conn, table, origin="llm", origin_proposal_id=pid)
    with pytest.raises(sqlite3.IntegrityError, match="unconfirmed proposal"):
        insert(conn, table, origin_proposal_id=pid)  # even a 'user' row may not cite an unconfirmed proposal


@pytest.mark.parametrize("table", GATED)
@pytest.mark.parametrize("state", ["accepted", "edited"])
def test_llm_row_citing_accepted_proposal_is_allowed(conn: sqlite3.Connection, table: str, state: str) -> None:
    pid = proposal(conn, state)
    row = insert(conn, table, origin="llm", origin_proposal_id=pid)
    assert row > 0


def test_unknown_proposal_id_is_rejected(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, "goals", origin="llm", origin_proposal_id=424242)


def test_origin_value_is_checked(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        insert(conn, "goals", origin="robot")


@pytest.mark.parametrize("table", GATED)
def test_origin_proposal_id_is_write_once(conn: sqlite3.Connection, table: str) -> None:
    accepted = proposal(conn, "accepted")
    other = proposal(conn, "accepted")
    plain = insert(conn, table)
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(f"UPDATE {table} SET origin_proposal_id=? WHERE id=?", (accepted, plain))  # backfill
    second_night = {"night_of": "2027-01-02"} if table == "sleep_log" else {}
    linked = insert(conn, table, origin="llm", origin_proposal_id=accepted, **second_night)
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(f"UPDATE {table} SET origin_proposal_id=? WHERE id=?", (other, linked))  # change
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(f"UPDATE {table} SET origin_proposal_id=NULL WHERE id=?", (linked,))  # clear
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(f"UPDATE {table} SET origin='llm' WHERE id=?", (plain,))  # relabel
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(f"UPDATE {table} SET origin='user' WHERE id=?", (linked,))  # launder


def test_setting_the_same_value_is_not_blocked(conn: sqlite3.Connection) -> None:
    pid = proposal(conn, "accepted")
    rid = insert(conn, "goals", origin="llm", origin_proposal_id=pid)
    conn.execute("UPDATE goals SET origin_proposal_id=?, statement='y' WHERE id=?", (pid, rid))


def test_proposals_cannot_be_inserted_already_decided(conn: sqlite3.Connection) -> None:
    for status in ("accepted", "edited", "rejected", "expired"):
        with pytest.raises(sqlite3.IntegrityError, match="start as proposed"):
            conn.execute(
                "INSERT INTO proposals(batch_id,origin,kind,payload_json,source_quote,status,created_utc)"
                " VALUES ('b','capture','note','{}','q',?,1)",
                (status,),
            )


def test_proposal_decisions_are_final(conn: sqlite3.Connection) -> None:
    pid = proposal(conn, "rejected")
    with pytest.raises(sqlite3.IntegrityError, match="final"):
        conn.execute("UPDATE proposals SET status='accepted' WHERE id=?", (pid,))
    open_one = proposal(conn)
    conn.execute("UPDATE proposals SET status='accepted' WHERE id=?", (open_one,))
    with pytest.raises(sqlite3.IntegrityError, match="final"):
        conn.execute("UPDATE proposals SET status='proposed' WHERE id=?", (open_one,))
