"""Reading `ActivityInputs` from the database, and carrying generated plans into the plan tables."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, timedelta

import pytest
from dbtestlib import NOW

from vitalis.clock import FakeClock
from vitalis.db import plan_inputs as pi
from vitalis.db import plan_repo as pr
from vitalis.db import repo
from vitalis.plans import activity, build_context, nutrition

AT = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)  # a Saturday
TODAY = AT.date()
MONDAY = TODAY - timedelta(days=TODAY.weekday())  # 2026-11-23
CLOCK = FakeClock(AT)
REC = pr.PlanItemRecord("r", "activity", "t", "s", "https://x.org", "q", "2026-11-01")


def stamp(days_ago: int) -> int:
    return int((AT - timedelta(days=days_ago)).timestamp())


def read(conn: sqlite3.Connection) -> activity.ActivityInputs:
    return pi.read_activity_inputs(conn, CLOCK)


def log_activity(conn: sqlite3.Connection, days_ago: int, minutes: int | None = 30, text: str = "walk") -> int:
    day = (TODAY - timedelta(days=days_ago)).isoformat()
    return repo.insert_activity(
        conn, NOW, activity_as_stated=text, start_local=f"{day}T07:00", duration_min=minutes, original_text=text,
        tz="UTC", created_utc=stamp(days_ago),
    )  # fmt: skip


def log_symptom(conn: sqlite3.Connection, days_ago: int, text: str = "headache", **extra: object) -> int:
    return repo.insert_symptom(
        conn, NOW, symptom_as_stated=text, original_text=text, tz="UTC", created_utc=stamp(days_ago), **extra
    )


def test_empty_database_gives_the_cautious_default(conn: sqlite3.Connection) -> None:
    assert read(conn) == activity.ActivityInputs()


def test_the_reader_only_reads(conn: sqlite3.Connection) -> None:
    log_activity(conn, 8)
    log_symptom(conn, 2)
    before = conn.total_changes
    read(conn)
    assert conn.total_changes == before
    assert not conn.in_transaction


def test_symptoms_of_the_last_14_days_only(conn: sqlite3.Connection) -> None:
    log_symptom(conn, 0, "sore knee", notes="after the stairs")
    log_symptom(conn, 14, "headache")
    log_symptom(conn, 15, "old thing")
    gone = log_symptom(conn, 3, "deleted one")
    repo.soft_delete(conn, "symptom_log", gone, NOW)
    entries = read(conn).symptoms
    assert {e.day for e in entries} == {TODAY, TODAY - timedelta(days=14)}
    texts = " ".join(e.text for e in entries)
    assert "sore knee" in texts and "after the stairs" in texts and "headache" in texts
    assert "old thing" not in texts and "deleted one" not in texts


def test_symptom_text_includes_the_original_wording(conn: sqlite3.Connection) -> None:
    repo.insert_symptom(
        conn, NOW, symptom_as_stated="chest tightness", original_text="crushing pain in my chest", tz="UTC",
        created_utc=stamp(1),
    )  # fmt: skip
    (entry,) = read(conn).symptoms
    assert "crushing pain in my chest" in entry.text  # the red-flag scan must see what the person wrote


def test_weeks_sum_logged_minutes_for_complete_weeks_only(conn: sqlite3.Connection) -> None:
    log_activity(conn, 8, 30)  # 2026-11-20, a Friday in the week of 2026-11-16
    log_activity(conn, 9, 20)  # Thursday, same week
    log_activity(conn, 15, 45)  # 2026-11-13, the week of 2026-11-09
    log_activity(conn, 1, 60)  # this week: not complete, not included
    log_activity(conn, 40, 99)  # too old
    log_activity(conn, 8, None)  # no duration: counts as a session, adds no minutes
    by_week = {w.week_start: w for w in read(conn).weeks}
    assert set(by_week) == {MONDAY - timedelta(days=7), MONDAY - timedelta(days=14)}
    last = by_week[MONDAY - timedelta(days=7)]
    assert last.minutes == 50
    assert last.planned == 0  # nothing says how many sessions were planned: unknown, never invented
    assert last.done == 3
    assert by_week[MONDAY - timedelta(days=14)].minutes == 45


def test_snapshots_supply_planned_and_done_sessions(conn: sqlite3.Connection) -> None:
    log_activity(conn, 8, 30)
    plan_id = pr.accept_plan_proposal(
        conn,
        pr.save_plan_proposal(
            conn, NOW, kind="activity_plan", week_start=(MONDAY - timedelta(days=7)).isoformat(),
            ruleset_version="plans/v1", items=[REC], level=(20, 0),
        ),
        NOW,
    )
    pr.record_progress_snapshot(
        conn, NOW, plan_id=plan_id, week_start=(MONDAY - timedelta(days=7)).isoformat(), items_total=1,
        items_ticked=1, items_skipped=0, logged_minutes=30, sessions_planned=4, sessions_done=3,
    )  # fmt: skip
    (week,) = read(conn).weeks
    assert (week.planned, week.done, week.minutes) == (4, 3, 30)


def test_strength_baseline_is_the_median_of_weekly_strength_days(conn: sqlite3.Connection) -> None:
    assert read(conn).strength_days_baseline is None
    for days_ago in (2, 4, 9, 11, 16):  # 2 and 4 this week and the week boundaries are by date
        log_activity(conn, days_ago, 30, "strength session with dumbbells")
    log_activity(conn, 3, 30, "walk")
    # weeks (7-day windows back from today): [0-6]=2 days, [7-13]=2 days, [14-20]=1 day -> median 2
    assert read(conn).strength_days_baseline == 2


def test_no_strength_words_means_unknown_not_zero(conn: sqlite3.Connection) -> None:
    log_activity(conn, 2, 30, "walk")
    assert read(conn).strength_days_baseline is None


def test_low_energy_days_come_from_symptom_and_mood_text(conn: sqlite3.Connection) -> None:
    log_symptom(conn, 1, "so tired today")
    log_symptom(conn, 1, "exhausted again")  # same day counts once
    log_symptom(conn, 5, "feeling a bit of low energy")
    repo.insert_mood(
        conn, NOW, mood_as_stated="drained", logged_local=f"{(TODAY - timedelta(days=7)).isoformat()}T20:00",
        original_text="drained", tz="UTC", created_utc=stamp(7),
    )  # fmt: skip
    log_symptom(conn, 2, "sore knee")
    log_symptom(conn, 20, "very tired")  # too old
    expected = {TODAY - timedelta(days=d) for d in (1, 5, 7)}
    assert set(read(conn).low_energy_days) == expected


def test_poor_sleep_nights_are_quality_two_or_less(conn: sqlite3.Connection) -> None:
    def night(days_ago: int, quality: int | None, deleted: bool = False) -> None:
        sid = repo.insert_sleep(
            conn, NOW, night_of=(TODAY - timedelta(days=days_ago)).isoformat(), quality=quality, original_text="x",
            tz="UTC",
        )  # fmt: skip
        if deleted:
            repo.soft_delete(conn, "sleep_log", sid, NOW)

    night(1, 1)
    night(2, 2)
    night(3, 3)
    night(4, 5)
    night(5, None)
    night(6, 1, deleted=True)
    night(20, 1)
    assert set(read(conn).poor_sleep_nights) == {TODAY - timedelta(days=1), TODAY - timedelta(days=2)}


def test_state_is_rebuilt_from_the_level_history(conn: sqlite3.Connection) -> None:
    assert read(conn).state is None
    week = MONDAY.isoformat()
    first = pr.save_plan_proposal(
        conn, stamp(30), kind="activity_plan", week_start=week, ruleset_version="plans/v1",
        items=[REC], level=(20, 1),
    )  # fmt: skip
    pr.accept_plan_proposal(conn, first, stamp(30))
    started = (TODAY - timedelta(days=30)).isoformat()
    state = read(conn).state
    assert state == activity.PlanState(20, 1, None, date.fromisoformat(started))
    ten_days_ago = (TODAY - timedelta(days=10)).isoformat()
    offer = pr.save_step_offer_proposal(
        conn, stamp(10), direction="increase", base=(20, 1), to=(30, 1), offered_on=ten_days_ago
    )
    pr.accept_step_offer(conn, offer, stamp(10))
    state = read(conn).state
    assert state == activity.PlanState(30, 1, TODAY - timedelta(days=10), date.fromisoformat(started))


def test_unreadable_things_stay_at_their_defaults(conn: sqlite3.Connection) -> None:
    log_activity(conn, 2)
    inp = read(conn)
    assert (inp.equipment, inp.windows, inp.available_days, inp.shift_worker, inp.injuries) == (
        frozenset(), (), frozenset(), False, (),
    )  # fmt: skip


# --------------------------------------------------------------------------- the plans in and out of the tables


def adult(conn: sqlite3.Connection) -> None:
    repo.upsert_profile(conn, NOW, adult_confirmed=1, pregnancy_status="none", sex="female", age_band="18-64")


def test_an_activity_plan_round_trips_through_the_tables(conn: sqlite3.Connection) -> None:
    adult(conn)
    ctx = build_context(conn, CLOCK)
    first = activity.build_activity_plan(ctx, read(conn), CLOCK)
    assert first.status == "ok" and first.proposal is not None and first.structure is not None
    pid = pi.save_activity_plan(conn, first, CLOCK)
    plan_id = pr.accept_plan_proposal(conn, pid, int(AT.timestamp()))
    stored = pr.load_plan(conn, plan_id)
    assert stored is not None
    assert [i.rule_id for i in stored.items] == [i.rule_id for i in first.items]
    assert all(i.source_url.startswith("https://") and i.quoted_line and i.checked_on for i in stored.items)
    level = pr.current_activity_level(conn)
    assert level is not None
    assert (level.minutes, level.strength_days) == (first.structure.minutes_per_week, first.structure.strength_days)
    # the next plan starts from the stored level, not from scratch
    second = activity.build_activity_plan(ctx, read(conn), CLOCK)
    assert second.structure is not None and second.structure.minutes_per_week == level.minutes
    assert second.frozen is False


def test_a_symptom_in_the_database_freezes_the_next_plan(conn: sqlite3.Connection) -> None:
    adult(conn)
    log_symptom(conn, 1, "dull headache")
    plan = activity.build_activity_plan(build_context(conn, CLOCK), read(conn), CLOCK)
    assert plan.status == "ok"
    assert plan.frozen is True
    assert plan.offer is None


def test_a_nutrition_plan_round_trips(conn: sqlite3.Connection) -> None:
    adult(conn)
    plan = nutrition.build_nutrition_plan(build_context(conn, CLOCK), CLOCK)
    assert plan.status == "ok" and plan.proposal is not None
    pid = pi.save_nutrition_plan(conn, plan, CLOCK)
    stored = pr.load_plan(conn, pr.accept_plan_proposal(conn, pid, int(AT.timestamp())))
    assert stored is not None and stored.area == "nutrition"
    assert [i.rule_id for i in stored.items] == [i.rule_id for i in plan.items]
    assert {i.kind for i in stored.items} <= {"often", "less_often"}


def test_plans_that_are_not_proposals_are_not_saved(conn: sqlite3.Connection) -> None:
    blocked = activity.ActivityPlan("blocked")
    with pytest.raises(pr.PlanNotAcceptableError):
        pi.save_activity_plan(conn, blocked, CLOCK)
    nut = nutrition.NutritionPlan("blocked")
    with pytest.raises(pr.PlanNotAcceptableError):
        pi.save_nutrition_plan(conn, nut, CLOCK)
    assert conn.execute("SELECT count(*) FROM proposals").fetchone()[0] == 0
