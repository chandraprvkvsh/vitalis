# ruff: noqa: E501
"""PlanContext assembly from the stored profile: facts as stated, explicit unknown state, never inferred."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from vitalis.clock import FakeClock
from vitalis.db import connection as dbc
from vitalis.db import migrate, repo
from vitalis.plans import context as cx

NOW_DT = datetime(2027, 1, 20, 12, 0, tzinfo=UTC)
NOW = int(NOW_DT.timestamp())
CLOCK = FakeClock(NOW_DT)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    path = tmp_path / "data" / "app.db"
    connection = dbc.connect(path)
    migrate.migrate(connection, backups_dir=path.parent / "backups", now=NOW_DT)
    yield connection
    connection.close()


def build(conn: sqlite3.Connection) -> cx.PlanContext:
    return cx.build_context(conn, CLOCK)


def add(conn: sqlite3.Connection, table: str, **values: object) -> int:
    base = {"original_text": "x", "tz": "UTC", "origin": "user"}
    base.update(values)
    return repo.insert_row(conn, table, base, now_utc=NOW)


def test_empty_database_is_all_unknown(conn: sqlite3.Connection) -> None:
    c = build(conn)
    for name in cx.FIELD_NAMES:
        assert getattr(c, name).state == "unknown", name
    assert c.other_text == ()
    assert c.flags == cx.Flags()
    assert set(c.unknown_fields()) == set(cx.FIELD_NAMES)


def test_field_helpers() -> None:
    assert cx.Known.unknown().state == "unknown"
    assert cx.Known.provided(3).value == 3
    assert cx.Known.declined().is_known is False
    assert cx.Known.none_stated().state == "none_stated"
    assert cx.Known.provided("x").is_known is True


def test_profile_row_sets_adult_region_pregnancy(conn: sqlite3.Connection) -> None:
    repo.upsert_profile(conn, NOW, adult_confirmed=1, region="UK", pregnancy_status="postpartum")
    c = build(conn)
    assert c.adult_confirmed == cx.Known.provided(True)
    assert c.region == cx.Known.provided("UK")
    assert c.pregnancy_status == cx.Known.provided("postpartum")


def test_adult_not_confirmed_is_provided_false(conn: sqlite3.Connection) -> None:
    repo.upsert_profile(conn, NOW)
    assert build(conn).adult_confirmed == cx.Known.provided(False)


@pytest.mark.parametrize(
    ("stored", "state"),
    [("not_set", "unknown"), ("prefer_not", "declined"), ("not_pregnant", "none_stated"), ("trying", "provided")],
)
def test_pregnancy_state_mapping(conn: sqlite3.Connection, stored: str, state: str) -> None:
    repo.upsert_profile(conn, NOW, adult_confirmed=1, pregnancy_status=stored)
    assert build(conn).pregnancy_status.state == state


def old_conn(tmp_path: Path) -> sqlite3.Connection:
    """A database at schema 0001 only (before migration 0002 added profile.age_band and profile.sex)."""
    only_first = tmp_path / "mig1"
    only_first.mkdir()
    first = next(p for p in migrate.discover() if p.version == 1)
    (only_first / first.name).write_text(first.sql, encoding="utf-8")
    connection = dbc.connect(tmp_path / "old" / "app.db")
    migrate.migrate(connection, backups_dir=tmp_path / "old" / "bk", now=NOW_DT, migrations_dir=only_first)
    return connection


def test_age_band_is_unknown_while_the_column_does_not_exist(tmp_path: Path) -> None:
    conn = old_conn(tmp_path)
    assert "age_band" not in {r[1] for r in conn.execute("PRAGMA table_info(profile)")}
    repo.upsert_profile(conn, NOW, adult_confirmed=1)
    assert build(conn).age_band.state == "unknown"
    conn.close()


def test_age_band_provided_once_the_column_exists(conn: sqlite3.Connection) -> None:
    assert "age_band" in {r[1] for r in conn.execute("PRAGMA table_info(profile)")}  # added by migration 0002
    repo.upsert_profile(conn, NOW, adult_confirmed=1)
    assert build(conn).age_band.state == "unknown"
    repo.upsert_profile(conn, NOW, age_band="65+")
    assert build(conn).age_band == cx.Known.provided("65+")
    repo.upsert_profile(conn, NOW, age_band="prefer_not")
    assert build(conn).age_band.state == "declined"


def test_no_condition_rows_means_unknown_not_none(conn: sqlite3.Connection) -> None:
    repo.upsert_profile(conn, NOW, adult_confirmed=1)
    assert build(conn).conditions.state == "unknown"
    assert build(conn).medications.state == "unknown"


def test_conditions_active_and_unsure_only(conn: sqlite3.Connection) -> None:
    add(conn, "conditions", name_as_stated="asthma", status="active")
    add(conn, "conditions", name_as_stated="maybe lupus", status="unsure")
    add(conn, "conditions", name_as_stated="old fracture", status="past")
    c = build(conn)
    assert c.conditions.state == "provided"
    assert c.conditions.value is not None
    assert {(e.text, e.status) for e in c.conditions.value} == {("asthma", "active"), ("maybe lupus", "unsure")}


def test_only_past_conditions_stay_unknown(conn: sqlite3.Connection) -> None:
    add(conn, "conditions", name_as_stated="old fracture", status="past")
    assert build(conn).conditions.state == "unknown"


def test_deleted_conditions_ignored(conn: sqlite3.Connection) -> None:
    cid = add(conn, "conditions", name_as_stated="asthma", status="active")
    repo.soft_delete(conn, "conditions", cid, NOW)
    assert build(conn).conditions.state == "unknown"


def test_none_phrase_condition_is_none_stated(conn: sqlite3.Connection) -> None:
    add(conn, "conditions", name_as_stated="None", status="active")
    assert build(conn).conditions.state == "none_stated"


def test_none_phrase_mixed_with_real_entry_keeps_real_entry(conn: sqlite3.Connection) -> None:
    add(conn, "conditions", name_as_stated="none", status="active")
    add(conn, "conditions", name_as_stated="asthma", status="active")
    c = build(conn)
    assert c.conditions.state == "provided"
    assert c.conditions.value is not None
    assert [e.text for e in c.conditions.value] == ["asthma"]


def test_conditions_section_text_is_an_entry(conn: sqlite3.Connection) -> None:
    repo.set_context_section(conn, "conditions_as_stated", "I have a thyroid thing", NOW)
    c = build(conn)
    assert c.conditions.state == "provided"
    assert c.conditions.value is not None
    assert c.conditions.value[0].text == "I have a thyroid thing"


def test_medications_active_only_with_kind(conn: sqlite3.Connection) -> None:
    add(conn, "medications", kind="prescription", name_as_stated="warfarin", status="active")
    add(conn, "medications", kind="supplement", name_as_stated="vitamin D", status="active")
    add(conn, "medications", kind="otc", name_as_stated="ibuprofen", status="stopped_by_user_record")
    c = build(conn)
    assert c.medications.value is not None
    assert {(m.text, m.kind) for m in c.medications.value} == {
        ("warfarin", "prescription"),
        ("vitamin D", "supplement"),
    }


def test_none_phrase_medication(conn: sqlite3.Connection) -> None:
    add(conn, "medications", kind="otc", name_as_stated="none", status="active")
    assert build(conn).medications.state == "none_stated"


def test_goals_active_only(conn: sqlite3.Connection) -> None:
    add(conn, "goals", statement="walk more", status="active")
    add(conn, "goals", statement="old goal", status="dropped")
    c = build(conn)
    assert c.goals == cx.Known.provided(("walk more",))


def test_allergies_from_diet_notes_and_section(conn: sqlite3.Connection) -> None:
    add(conn, "diet_notes", kind="allergy_as_stated", body="peanuts")
    add(conn, "diet_notes", kind="restriction_as_stated", body="vegetarian")
    add(conn, "diet_notes", kind="preference", body="likes spicy food")
    repo.set_context_section(conn, "allergies_as_stated", "shellfish", NOW)
    c = build(conn)
    assert c.allergies.value is not None
    assert set(c.allergies.value) == {"peanuts", "shellfish"}
    assert c.restrictions == cx.Known.provided(("vegetarian",))
    assert c.preferences == cx.Known.provided(("likes spicy food",))


def test_allergy_none_phrase_is_none_stated(conn: sqlite3.Connection) -> None:
    add(conn, "diet_notes", kind="allergy_as_stated", body="No known allergies")
    assert build(conn).allergies.state == "none_stated"


def test_no_allergy_rows_is_unknown_not_none(conn: sqlite3.Connection) -> None:
    assert build(conn).allergies.state == "unknown"


def test_schedule_from_routines_section(conn: sqlite3.Connection) -> None:
    repo.set_context_section(conn, "routines", "Free after 6pm on weekdays", NOW)
    assert build(conn).schedule == cx.Known.provided("Free after 6pm on weekdays")


def test_other_sections_become_other_text(conn: sqlite3.Connection) -> None:
    repo.set_context_section(conn, "other", "Notes about me", NOW)
    repo.set_context_section(conn, "care_team", "Dr A", NOW)
    c = build(conn)
    assert "Notes about me" in c.other_text
    assert "Dr A" in c.other_text


def _sleep(conn: sqlite3.Connection, night: str, bed: str, wake: str, quality: int = 3) -> None:
    add(conn, "sleep_log", night_of=night, bed_local=bed, wake_local=wake, quality=quality)


def test_sleep_pattern_median_of_recent_nights(conn: sqlite3.Connection) -> None:
    for day in range(5):
        d = datetime(2027, 1, 10 + day).date()
        nxt = d + timedelta(days=1)
        _sleep(conn, d.isoformat(), f"{d.isoformat()}T23:{10 * day:02d}", f"{nxt.isoformat()}T07:{day:02d}")
    c = build(conn)
    assert c.sleep_pattern.state == "provided"
    pattern = c.sleep_pattern.value
    assert pattern is not None
    assert pattern.nights == 5
    assert pattern.median_wake == "07:02"
    assert pattern.median_bed == "23:20"


def test_sleep_pattern_needs_three_nights(conn: sqlite3.Connection) -> None:
    _sleep(conn, "2027-01-10", "2027-01-10T23:00", "2027-01-11T07:00")
    _sleep(conn, "2027-01-11", "2027-01-11T23:00", "2027-01-12T07:00")
    assert build(conn).sleep_pattern.state == "unknown"


def test_sleep_pattern_ignores_nights_older_than_14_days(conn: sqlite3.Connection) -> None:
    for day in range(1, 5):
        d = datetime(2026, 12, day).date()
        _sleep(conn, d.isoformat(), f"{d.isoformat()}T23:00", f"{d.isoformat()}T07:00")
    assert build(conn).sleep_pattern.state == "unknown"


def test_sleep_bedtime_after_midnight_is_a_late_bedtime(conn: sqlite3.Connection) -> None:
    for day in range(10, 14):
        d = datetime(2027, 1, day).date()
        _sleep(conn, d.isoformat(), f"{d.isoformat()}T00:30", f"{d.isoformat()}T08:00")
    pattern = build(conn).sleep_pattern.value
    assert pattern is not None
    assert pattern.median_bed == "00:30"


def _activity(conn: sqlite3.Connection, day: str, minutes: int) -> None:
    add(conn, "activity_log", activity_as_stated="walk", start_local=f"{day}T08:00", duration_min=minutes)


def test_activity_baseline_is_median_weekly_minutes_of_last_three_weeks(conn: sqlite3.Connection) -> None:
    # now = Wed 2027-01-20. Weeks: [01-14..01-20]=60, [01-07..01-13]=120, [12-31..01-06]=90 -> median 90
    _activity(conn, "2027-01-18", 60)
    _activity(conn, "2027-01-10", 120)
    _activity(conn, "2027-01-02", 90)
    c = build(conn)
    assert c.activity_baseline_min_per_week == cx.Known.provided(90)


def test_activity_baseline_unknown_without_logs(conn: sqlite3.Connection) -> None:
    assert build(conn).activity_baseline_min_per_week.state == "unknown"


def test_activity_older_than_three_weeks_is_unknown_not_zero(conn: sqlite3.Connection) -> None:
    _activity(conn, "2026-11-01", 60)
    assert build(conn).activity_baseline_min_per_week.state == "unknown"


def test_activity_with_no_duration_is_not_counted(conn: sqlite3.Connection) -> None:
    add(conn, "activity_log", activity_as_stated="walk", start_local="2027-01-18T08:00")
    assert build(conn).activity_baseline_min_per_week.state == "unknown"


def test_ed_caution_flag_from_profile_time(conn: sqlite3.Connection) -> None:
    repo.upsert_profile(conn, NOW, adult_confirmed=1, ed_caution_until_utc=NOW + 3600)
    assert build(conn).flags.ed_caution_active is True
    repo.upsert_profile(conn, NOW, ed_caution_until_utc=NOW - 3600)
    assert build(conn).flags.ed_caution_active is False


def _event(conn: sqlite3.Connection, detector: str, created: int) -> None:
    conn.execute(
        "INSERT INTO safety_events(detector, rule_id, ruleset_version, stage, variant, action, excerpt_hash, created_utc)"
        " VALUES (?, 'r', '1', 'pre', NULL, 'a', ?, ?)",
        (detector, "0" * 64, created),
    )


def test_recent_ed_risk_event_sets_flag(conn: sqlite3.Connection) -> None:
    _event(conn, "ed_risk", NOW - 86400)
    assert build(conn).flags.ed_risk_event_recent is True


def test_an_old_ed_risk_event_does_not_expire(conn: sqlite3.Connection) -> None:
    """Red-team finding 3: no 30-day lapse; only the Settings action clears it (tests/integration/test_redteam_ed_sticky)."""
    _event(conn, "ed_risk", NOW - 400 * 86400)
    assert build(conn).flags.ed_risk_event_recent is True


def test_other_detectors_do_not_set_ed_flag(conn: sqlite3.Connection) -> None:
    _event(conn, "red_flag", NOW - 100)
    assert build(conn).flags.ed_risk_event_recent is False


def test_minor_signal_from_pause_reason_or_event(conn: sqlite3.Connection) -> None:
    repo.upsert_profile(conn, NOW, adult_confirmed=1, llm_paused_reason="possible_minor")
    assert build(conn).flags.minor_signal is True
    repo.upsert_profile(conn, NOW, llm_paused_reason=None)
    assert build(conn).flags.minor_signal is False
    _event(conn, "minor", NOW - 100)
    assert build(conn).flags.minor_signal is True


def test_recent_symptom_and_pain_counts(conn: sqlite3.Connection) -> None:
    add(conn, "symptom_log", symptom_as_stated="knee pain after run", created_utc=NOW)
    add(conn, "symptom_log", symptom_as_stated="headache")
    flags = build(conn).flags
    assert flags.recent_symptom_entries == 2
    assert flags.recent_pain_entries == 1


def test_old_symptoms_do_not_count(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO symptom_log(symptom_as_stated, original_text, tz, origin, created_utc, updated_utc)"
        " VALUES ('sore back', 'x', 'UTC', 'user', ?, ?)",
        (NOW - 10 * 86400, NOW - 10 * 86400),
    )
    assert build(conn).flags.recent_symptom_entries == 0


def test_context_never_infers_conditions_from_medications(conn: sqlite3.Connection) -> None:
    add(conn, "medications", kind="prescription", name_as_stated="metformin", status="active")
    c = build(conn)
    assert c.conditions.state == "unknown"


def test_context_is_frozen() -> None:
    c = cx.PlanContext.empty()
    with pytest.raises(AttributeError):
        c.goals = cx.Known.provided(("x",))  # type: ignore[misc]


def test_build_context_does_not_write(conn: sqlite3.Connection) -> None:
    before = conn.total_changes
    build(conn)
    assert conn.total_changes == before


def test_long_text_is_carried_whole(conn: sqlite3.Connection) -> None:
    body = "x " * 3900 + "diabetes"
    repo.set_context_section(conn, "other", body, NOW)
    assert any(t.endswith("diabetes") for t in build(conn).other_text)


def test_preferences_section_and_diet_notes_merge(conn: sqlite3.Connection) -> None:
    repo.set_context_section(conn, "preferences", "no mushrooms", NOW)
    add(conn, "diet_notes", kind="preference", body="vegan")
    c = build(conn)
    assert c.preferences.value is not None
    assert set(c.preferences.value) == {"no mushrooms", "vegan"}
