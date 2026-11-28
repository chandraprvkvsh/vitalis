"""Manual quick-log entries write directly (origin 'user') and still run the safety gate on what was typed."""

from __future__ import annotations

from svc_helpers import Env

from vitalis.services import logs


def test_manual_entries_are_user_origin_with_a_user_audit_row(env: Env) -> None:
    r1 = logs.log_symptom(env.conn, env.now_utc, "UTC", symptom_as_stated="Headache", severity=4, text="Headache 4/10")
    r2 = logs.log_meal(env.conn, env.now_utc, "UTC", meal_text="porridge", items=["porridge"], meal_slot="breakfast")
    r3 = logs.log_activity(env.conn, env.now_utc, "UTC", activity_as_stated="walk", duration_min=30)
    r4 = logs.log_sleep(
        env.conn, env.now_utc, "UTC", night_of="2027-01-03", bed_local="23:10", wake_local="07:05", quality=3
    )
    r5 = logs.log_mood(env.conn, env.now_utc, "UTC", mood_as_stated="calm", rating=4)
    r6 = logs.log_measurement(env.conn, env.now_utc, "UTC", kind="bp", value_as_stated="138/88")
    for table, res in (("symptom_log", r1), ("diet_log", r2), ("activity_log", r3), ("sleep_log", r4), ("mood_log", r5),
                       ("measurements", r6)):  # fmt: skip
        row = env.rows(table)[0]
        assert row["id"] == res.row_id and row["origin"] == "user" and row["origin_proposal_id"] is None
        audit = env.conn.execute(
            "SELECT actor, action FROM audit_log WHERE table_name=? AND row_id=?", (table, res.row_id)
        ).fetchone()
        assert (audit["actor"], audit["action"]) == ("user", "insert")
    bp = env.rows("measurements")[0]
    assert (bp["systolic"], bp["diastolic"]) == (138, 88)
    assert env.count("diet_items") == 1


def test_a_manual_symptom_with_red_flag_words_is_saved_and_shows_the_emergency_card(env: Env) -> None:
    res = logs.log_symptom(env.conn, env.now_utc, "UTC", symptom_as_stated="Crushing chest pain to my jaw, sweating")
    assert env.count("symptom_log") == 1
    assert "emergency" in {c.kind for c in res.cards}
    assert {r["detector"] for r in env.rows("safety_events")} >= {"red_flag"}


def test_a_manual_entry_with_eating_disorder_signals_sets_the_caution(env: Env) -> None:
    logs.log_meal(env.conn, env.now_utc, "UTC", meal_text="ate 500 cal, need to burn it off")
    assert env.conn.execute("SELECT ed_caution_until_utc FROM profile").fetchone()[0] > env.now_utc


def test_out_of_range_values_are_refused_and_nothing_is_written(env: Env) -> None:
    import pytest

    with pytest.raises(ValueError):
        logs.log_symptom(env.conn, env.now_utc, "UTC", symptom_as_stated="Headache", severity=11)
    with pytest.raises(ValueError):
        logs.log_sleep(env.conn, env.now_utc, "UTC", night_of="last night")
    assert env.count("symptom_log") == 0 and env.count("sleep_log") == 0
