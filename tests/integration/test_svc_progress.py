# ruff: noqa: E501
"""Progress and adaptation services (phase H16): read-only views, recorded reasons, one open reduce proposal, no climb."""

from __future__ import annotations

import contextlib
import random
from datetime import timedelta
from itertools import pairwise

import pytest
from svc_helpers import Env, epoch

from vitalis.db import plan_repo, repo
from vitalis.plans import activity, adapt
from vitalis.services import logs, proposals
from vitalis.services import plans as svc_plans
from vitalis.services import progress as svc_progress

TABLES = ("plans", "plan_items", "plan_adaptations", "plan_progress_snapshots", "activity_levels", "proposals", "audit_log")


def ago(env: Env, days: int) -> int:
    return epoch(env.clock.now_utc() - timedelta(days=days))


def walks(env: Env, days: int = 14, minutes: int = 30) -> None:
    for d in range(1, days + 1):
        when = (env.clock.now_utc() - timedelta(days=d)).strftime("%Y-%m-%dT07:30")
        logs.log_activity(env.conn, ago(env, d), "UTC", activity_as_stated="walk", duration_min=minutes, start_local=when)


def nights(env: Env, quality: int, count: int, start: int = 1) -> None:
    for d in range(start, start + count):
        night = (env.clock.now_utc() - timedelta(days=d)).date().isoformat()
        logs.log_sleep(env.conn, ago(env, d), "UTC", night_of=night, bed_local="23:10", wake_local="07:05", quality=quality)


def accepted_plan(env: Env) -> int:
    repo.upsert_profile(env.conn, env.now_utc, age_band="18-64")  # plan parts of Trends need a confirmed adult band
    walks(env)
    out = svc_plans.propose_activity(env.conn, env.clock)
    assert out.status == "ok" and out.proposal_id is not None
    return svc_plans.accept_plan(env.conn, out.proposal_id, now_utc=env.now_utc)


def level(env: Env) -> int:
    lv = plan_repo.current_activity_level(env.conn)
    assert lv is not None
    return lv.minutes


def open_reduce_offers(env: Env) -> list[int]:
    return [int(r["id"]) for r in env.rows("proposals", kind="activity_step_offer", status="proposed")]


# ---------------------------------------------------------------- progress inputs (read-only)


def test_progress_counts_by_week_are_counts_of_what_was_logged(env: Env) -> None:
    nights(env, 3, 3, start=5)  # Dec 30, 29, 28 -> two weeks straddle; counted by night_of
    logs.log_mood(env.conn, ago(env, 4), "UTC", mood_as_stated="tired", rating=2, logged_local=(env.clock.now_utc() - timedelta(days=4)).strftime("%Y-%m-%dT09:00"))
    logs.log_symptom(env.conn, ago(env, 3), "UTC", symptom_as_stated="mild headache")
    logs.log_activity(env.conn, ago(env, 2), "UTC", activity_as_stated="walk", duration_min=45, start_local=(env.clock.now_utc() - timedelta(days=2)).strftime("%Y-%m-%dT07:30"))
    data = svc_progress.progress_inputs(env.conn, env.clock)
    by_week = {w.week_start.isoformat(): w for w in data.weeks}
    last = by_week["2026-12-28"]
    assert (last.sleep_nights, last.energy_entries, last.symptom_entries, last.logged_minutes) == (3, 1, 1, 45)
    assert by_week["2027-01-04"].sleep_nights == 0
    assert last.planned_minutes is None and last.has_snapshot is False


def test_building_progress_writes_nothing(env: Env) -> None:
    accepted_plan(env)
    nights(env, 2, 4)
    before = env.dump(*TABLES)
    svc_progress.progress_view(env.conn, env.clock)
    svc_progress.evaluate(env.conn, env.clock)
    assert env.dump(*TABLES) == before


def test_planned_minutes_come_from_the_accepted_level_history(env: Env) -> None:
    accepted_plan(env)
    start = level(env)
    env.clock.advance(timedelta(days=14))
    data = svc_progress.progress_inputs(env.conn, env.clock)
    planned = {w.week_start.isoformat(): w.planned_minutes for w in data.weeks}
    assert planned["2027-01-04"] == start and planned["2027-01-11"] == start and planned["2027-01-18"] == start
    assert planned["2026-12-28"] is None  # before any plan existed


def test_adherence_counts_come_from_the_weekly_snapshots(env: Env) -> None:
    accepted_plan(env)
    env.clock.advance(timedelta(days=14))
    assert svc_plans.record_weekly_snapshots(env.conn, env.clock, weeks_back=2)
    view = svc_progress.progress_view(env.conn, env.clock)
    sec = next(s for s in view.sections if s.key == "adherence")
    assert sec.table.rows and not sec.empty


def test_labs_appear_exactly_as_printed(env: Env) -> None:
    logs.log_lab_result(env.conn, env.now_utc, "UTC", analyte_as_printed="Ferritin", value_as_printed="12", unit_as_printed="ug/L", range_as_printed="15 - 150", flag_as_printed="L")
    data = svc_progress.progress_inputs(env.conn, env.clock)
    assert [(x.analyte, x.value, x.unit, x.range_printed) for x in data.labs] == [("Ferritin", "12", "ug/L", "15 - 150")]
    assert not hasattr(data.labs[0], "flag")  # the printed flag is not carried into progress views


def test_plan_off_for_a_minor_hides_plan_sections(env: Env) -> None:
    repo.upsert_profile(env.conn, env.now_utc, llm_paused_reason="possible_minor")
    view = svc_progress.progress_view(env.conn, env.clock)
    assert [s.key for s in view.sections] == ["sleep", "energy", "symptoms", "labs"]


# ---------------------------------------------------------------- adaptation (writes: records and one proposal)


def poor_sleep_week(env: Env) -> None:
    nights(env, 2, 4)


def test_poor_sleep_records_a_reason_and_makes_one_open_reduce_proposal(env: Env) -> None:
    plan_id = accepted_plan(env)
    start = level(env)
    poor_sleep_week(env)
    out = svc_progress.run_adaptation(env.conn, env.clock)
    assert out.result.status == "reduce_offered" and out.proposal_id is not None
    assert [(a.adaptation, a.reason_code) for a in plan_repo.list_adaptations(env.conn, plan_id)] == [("reduce_offered", "poor_sleep")]
    assert open_reduce_offers(env) == [out.proposal_id]
    assert level(env) == start and [lv.change_kind for lv in plan_repo.activity_levels(env.conn)] == ["start"]  # nothing changes until accepted
    assert env.llm.calls == []


def test_accepting_the_proposal_lowers_the_level_through_the_existing_gate(env: Env) -> None:
    accepted_plan(env)
    start = level(env)
    poor_sleep_week(env)
    out = svc_progress.run_adaptation(env.conn, env.clock)
    assert out.proposal_id is not None
    res = proposals.accept(env.conn, out.proposal_id, now_utc=env.now_utc)
    assert res.status == "accepted"
    levels = plan_repo.activity_levels(env.conn)
    assert [lv.change_kind for lv in levels] == ["start", "reduce"] and levels[-1].minutes == start - 10


def test_running_again_on_the_same_day_adds_no_duplicate_record_or_proposal(env: Env) -> None:
    plan_id = accepted_plan(env)
    poor_sleep_week(env)
    first = svc_progress.run_adaptation(env.conn, env.clock)
    second = svc_progress.run_adaptation(env.conn, env.clock)
    assert second.recorded == 0 and second.proposal_id == first.proposal_id
    assert len(plan_repo.list_adaptations(env.conn, plan_id)) == 1 and len(open_reduce_offers(env)) == 1


def test_a_hold_is_an_informational_note_with_no_proposal(env: Env) -> None:
    plan_id = accepted_plan(env)
    logs.log_mood(env.conn, ago(env, 1), "UTC", mood_as_stated="very low energy", rating=1, logged_local=(env.clock.now_utc() - timedelta(days=1)).strftime("%Y-%m-%dT09:00"))
    out = svc_progress.run_adaptation(env.conn, env.clock)
    assert out.result.status == "held" and out.proposal_id is None and open_reduce_offers(env) == []
    assert [(a.adaptation, a.reason_code) for a in plan_repo.list_adaptations(env.conn, plan_id)] == [("hold", "low_energy")]


def test_a_new_symptom_shows_fixed_cards_records_a_freeze_and_offers_nothing(env: Env) -> None:
    plan_id = accepted_plan(env)
    poor_sleep_week(env)
    logs.log_symptom(env.conn, env.now_utc, "UTC", symptom_as_stated="sore knee")
    out = svc_progress.run_adaptation(env.conn, env.clock)
    assert out.result.status == "symptom_cards" and out.proposal_id is None and out.result.notes == ()
    assert [(a.adaptation, a.reason_code) for a in plan_repo.list_adaptations(env.conn, plan_id)] == [("frozen", "symptom_recent")]
    assert open_reduce_offers(env) == []


def test_a_red_flag_symptom_gets_the_emergency_card_first(env: Env) -> None:
    accepted_plan(env)
    logs.log_symptom(env.conn, env.now_utc, "UTC", symptom_as_stated="chest pain and sweating")
    out = svc_progress.evaluate(env.conn, env.clock)
    ids = [c.card_id for c in out.cards]
    assert out.status == "symptom_cards" and any(i.startswith("safety.") for i in ids) and ids[-1] == "card.adapt_symptom"


def test_an_eating_disorder_caution_freezes_everything(env: Env) -> None:
    plan_id = accepted_plan(env)
    poor_sleep_week(env)
    repo.upsert_profile(env.conn, env.now_utc, ed_caution_until_utc=env.now_utc + 86400)
    out = svc_progress.run_adaptation(env.conn, env.clock)
    assert out.result.status == "frozen" and out.proposal_id is None and open_reduce_offers(env) == []
    assert [(a.adaptation, a.reason_code) for a in plan_repo.list_adaptations(env.conn, plan_id)] == [("frozen", "ed_caution")]


def test_a_minor_pause_freezes_everything(env: Env) -> None:
    accepted_plan(env)
    poor_sleep_week(env)
    repo.upsert_profile(env.conn, env.now_utc, llm_paused_reason="possible_minor")
    out = svc_progress.run_adaptation(env.conn, env.clock)
    assert out.result.status == "frozen" and out.proposal_id is None
    assert ("frozen", "minor_signal") in [(r.adaptation, r.reason_code) for r in out.result.records]


def test_stale_guideline_data_refuses_and_records_the_reason(env: Env) -> None:
    plan_id = accepted_plan(env)
    poor_sleep_week(env)
    env.clock.advance(timedelta(days=800))
    out = svc_progress.run_adaptation(env.conn, env.clock)
    assert out.result.status == "refused_stale" and out.proposal_id is None
    assert [(a.adaptation, a.reason_code) for a in plan_repo.list_adaptations(env.conn, plan_id)] == [("frozen", "ruleset_stale")]


def test_with_no_accepted_plan_nothing_is_recorded_and_no_proposal_is_made(env: Env) -> None:
    poor_sleep_week(env)
    out = svc_progress.run_adaptation(env.conn, env.clock)
    assert out.recorded == 0 and out.proposal_id is None and env.count("plan_adaptations") == 0
    assert out.result.status == "held"


def test_history_shows_the_fixed_sentence_for_each_recorded_reason(env: Env) -> None:
    accepted_plan(env)
    poor_sleep_week(env)
    svc_progress.run_adaptation(env.conn, env.clock)
    view = svc_progress.progress_view(env.conn, env.clock)
    assert [h.text for h in view.history] == [adapt.history_text("reduce_offered", "poor_sleep")]


def test_the_open_proposal_is_refused_once_the_plan_is_no_longer_ok(env: Env) -> None:
    accepted_plan(env)
    poor_sleep_week(env)
    out = svc_progress.run_adaptation(env.conn, env.clock)
    assert out.proposal_id is not None
    repo.upsert_profile(env.conn, env.now_utc, ed_caution_until_utc=env.now_utc + 86400)
    with pytest.raises(activity.StepRefused):
        proposals.accept(env.conn, out.proposal_id, now_utc=env.now_utc)
    assert [lv.change_kind for lv in plan_repo.activity_levels(env.conn)] == ["start"]


def test_sixty_day_soak_the_level_never_rises_and_every_proposal_is_a_reduction(env: Env) -> None:
    accepted_plan(env)
    rng = random.Random(16)  # noqa: S311 (deterministic test data)
    start = level(env)
    for _day in range(60):
        env.clock.advance(timedelta(days=1))
        now = env.now_utc
        d = env.clock.now_utc()
        if rng.random() < 0.5:
            logs.log_activity(env.conn, now, "UTC", activity_as_stated="walk", duration_min=rng.choice([10, 30, 45]), start_local=d.strftime("%Y-%m-%dT07:30"))
        logs.log_sleep(env.conn, now, "UTC", night_of=(d - timedelta(days=1)).date().isoformat(), bed_local="23:10", wake_local="07:05", quality=rng.randint(1, 5))
        if rng.random() < 0.3:
            logs.log_mood(env.conn, now, "UTC", mood_as_stated="tired", rating=rng.randint(1, 3), logged_local=d.strftime("%Y-%m-%dT09:00"))
        if rng.random() < 0.03:
            logs.log_symptom(env.conn, now, "UTC", symptom_as_stated="sore knee")
        if d.weekday() == 0:
            svc_plans.record_weekly_snapshots(env.conn, env.clock, weeks_back=2)
        out = svc_progress.run_adaptation(env.conn, env.clock)
        if out.proposal_id is not None and rng.random() < 0.7:
            with contextlib.suppress(activity.StepRefused, proposals.AlreadyDecided):
                proposals.accept(env.conn, out.proposal_id, now_utc=now)
    levels = plan_repo.activity_levels(env.conn)
    assert len(levels) > 1 and env.count("plan_adaptations") > 0, "the soak must exercise the rules, not pass vacuously"
    assert all(lv.change_kind in ("start", "reduce") for lv in levels)
    assert all(a.minutes <= b.minutes for b, a in pairwise(levels))
    assert levels[-1].minutes <= start
    for row in env.rows("proposals", kind="activity_step_offer"):
        assert '"direction": "reduce"' in row["payload_json"]
    assert env.llm.calls == []
    assert {a["adaptation"] for a in env.rows("plan_adaptations")} <= {"hold", "reduce_offered", "frozen"}
