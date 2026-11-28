"""Schema shape and health-data hygiene. These tests are the guard rails for PLAN section 4."""

from __future__ import annotations

import re
import sqlite3

import pytest

BANNED = re.compile(
    r"(^|_)(diagnosis|diagnose|diagnoses|diagnosed|prescribe|prescribed|dose_recommendation|recommended_dose"
    r"|target_calories|calorie_target|target_weight|weight_target|goal_weight|target_bmi"
    r"|is_abnormal|abnormal|interpretation|computed_flag)(_|$)"
)

EXPECTED_TABLES = {
    "settings", "profile", "context_sections", "captures", "llm_calls", "proposals", "safety_events", "recurrences",
    "source_docs", "care_team", "conditions", "goals", "issues", "medications", "symptom_log", "diet_log",
    "diet_notes", "activity_log", "sleep_log", "mood_log", "lab_results", "measurements", "habits", "med_events",
    "diet_items", "habit_events", "appointments", "clinician_questions", "reminders", "reminder_instances",
    "notifications", "search_log", "audit_log",
    "plans", "plan_items", "activity_levels", "plan_adaptations", "plan_progress_snapshots",
}  # fmt: skip

PLAN_TABLES = ("plans", "plan_items", "activity_levels", "plan_adaptations", "plan_progress_snapshots")
# Stricter than BANNED: nothing in a plan table may be a calorie, weight, macro, dose or heart-rate column.
PLAN_BANNED = re.compile(
    r"(^|_)(calorie|calories|kcal|cal|energy_target|macro|macros|protein|carb|carbs|fat|fats|weight|weights|bmi|kg|lb"
    r"|dose|dosage|dosing|mg|mcg|supplement|heart_rate|bpm|pace|target|goal|diagnosis|prescription)(_|$)"
)

GATED = (
    "conditions", "goals", "issues", "medications", "symptom_log", "diet_log", "diet_notes", "activity_log",
    "sleep_log", "mood_log", "lab_results", "measurements", "habits", "appointments", "clinician_questions",
    "reminders",
)  # fmt: skip


def table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
    return {r[0] for r in rows}


def columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]


def test_all_expected_tables_exist(conn: sqlite3.Connection) -> None:
    assert table_names(conn) >= EXPECTED_TABLES


def test_no_banned_column_name_anywhere(conn: sqlite3.Connection) -> None:
    offenders = [
        (table, column) for table in table_names(conn) for column in columns(conn, table) if BANNED.search(column)
    ]
    assert offenders == []


def test_banned_pattern_catches_what_it_must() -> None:
    for name in ("diagnosis", "diagnose", "prescribe", "dose_recommendation", "target_calories", "target_weight",
                 "ai_diagnosis_text", "target_weight_kg"):  # fmt: skip
        assert BANNED.search(name), name
    for name in ("prescriber_as_stated", "dose_as_stated", "weight_logging", "value_num"):
        assert not BANNED.search(name), name


def test_lab_results_column_set_is_exactly_as_printed_fields(conn: sqlite3.Connection) -> None:
    assert set(columns(conn, "lab_results")) == {
        "id", "analyte_as_printed", "value_as_printed", "value_num", "comparator", "unit_as_printed",
        "range_as_printed", "flag_as_printed", "collected_date", "lab_name_as_printed", "source_doc_id", "loinc_code",
        "original_text", "tz", "origin", "origin_proposal_id", "created_utc", "updated_utc", "deleted_utc",
    }  # fmt: skip


def test_no_computed_flag_or_range_bound_columns_on_labs(conn: sqlite3.Connection) -> None:
    for column in columns(conn, "lab_results"):
        assert not re.search(r"(low|high|normal|in_range|status|severity|flag)", column) or column == "flag_as_printed"


def test_safety_events_has_hash_only(conn: sqlite3.Connection) -> None:
    assert set(columns(conn, "safety_events")) == {
        "id", "detector", "rule_id", "ruleset_version", "stage", "variant", "action", "excerpt_hash", "created_utc",
    }  # fmt: skip


def test_safety_events_reject_non_hash_values(conn: sqlite3.Connection) -> None:
    sql = (
        "INSERT INTO safety_events(detector,rule_id,ruleset_version,stage,action,excerpt_hash,created_utc)"
        " VALUES ('crisis','r','v1','pre','a',?,1)"
    )
    for bad in ("i want to hurt myself", "A" * 64, "ab" * 31, "g" * 64, ""):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql, (bad,))
    conn.execute(sql, ("ab12" * 16,))


def test_search_log_has_no_raw_question_column(conn: sqlite3.Connection) -> None:
    cols = set(columns(conn, "search_log"))
    assert cols == {
        "id", "outgoing_query", "redaction_summary_json", "source_urls_json", "user_approved", "mode", "status",
        "created_utc",
    }  # fmt: skip
    for table in table_names(conn):
        assert "question_local" not in columns(conn, table)
        assert "raw_question" not in columns(conn, table)


def test_search_log_caps_the_outgoing_query(conn: sqlite3.Connection) -> None:
    sql = "INSERT INTO search_log(outgoing_query,user_approved,mode,status,created_utc) VALUES (?,1,'m','ok',1)"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, ("x" * 501,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, ("",))


def test_gated_tables_have_provenance_columns_and_triggers(conn: sqlite3.Connection) -> None:
    triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    for table in GATED:
        cols = columns(conn, table)
        assert "origin" in cols
        assert "origin_proposal_id" in cols
        assert f"trg_{table}_confirm_gate" in triggers
        assert f"trg_{table}_origin_immutable" in triggers


def test_record_tables_have_soft_delete_and_original_text(conn: sqlite3.Connection) -> None:
    for table in ("conditions", "goals", "issues", "medications", "symptom_log", "diet_log", "activity_log",
                  "sleep_log", "mood_log", "lab_results", "measurements", "habits"):  # fmt: skip
        cols = columns(conn, table)
        assert {"original_text", "tz", "deleted_utc", "created_utc", "updated_utc"} <= set(cols), table


def test_foreign_key_check_is_clean_on_a_fresh_database(conn: sqlite3.Connection) -> None:
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_foreign_keys_are_enforced(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO med_events(medication_id,event,at_local,tz,created_utc) VALUES (999,'note','x','UTC',1)"
        )


def test_value_checks(conn: sqlite3.Connection) -> None:
    base = (
        "INSERT INTO symptom_log(symptom_as_stated,severity,original_text,tz,created_utc,updated_utc)"
        " VALUES ('x',?,'x','UTC',1,1)"
    )
    conn.execute(base, (0,))
    conn.execute(base, (10,))
    for bad in (-1, 11):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(base, (bad,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO profile(id,region,updated_utc) VALUES (2,'US',1)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO profile(id,region,updated_utc) VALUES (1,'MARS',1)")


def test_one_sleep_row_per_night_unless_soft_deleted(conn: sqlite3.Connection) -> None:
    ins = (
        "INSERT INTO sleep_log(night_of,original_text,tz,created_utc,updated_utc,deleted_utc)"
        " VALUES ('2027-01-01','x','UTC',1,1,?)"
    )
    conn.execute(ins, (None,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(ins, (None,))
    conn.execute(ins, (5,))


def test_plan_tables_exist_and_are_exported_by_name(conn: sqlite3.Connection) -> None:
    assert set(PLAN_TABLES) <= table_names(conn)


def test_no_calorie_weight_or_dose_column_in_any_plan_table(conn: sqlite3.Connection) -> None:
    offenders = [(t, c) for t in PLAN_TABLES for c in columns(conn, t) if PLAN_BANNED.search(c) or BANNED.search(c)]
    assert offenders == []


def test_plan_banned_pattern_catches_what_it_must() -> None:
    for name in ("target_calories", "weight_kg", "dose_mg", "kcal", "heart_rate_zone", "protein_g", "bmi"):
        assert PLAN_BANNED.search(name), name
    for name in ("plan_id", "quoted_line", "minutes", "strength_days", "logged_minutes", "reason_code", "text"):
        assert not PLAN_BANNED.search(name), name


def test_plan_tables_are_gated_where_they_hold_provenance(conn: sqlite3.Connection) -> None:
    triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"trg_plans_confirm_gate", "trg_plans_origin_immutable", "trg_activity_levels_confirm_gate"} <= triggers
    assert {"origin", "origin_proposal_id"} <= set(columns(conn, "plans"))
