"""Plan services: build, save as a proposal, accept through the confirm gate, step offers, daily view, snapshots."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
from svc_helpers import Env

from vitalis.db import plan_repo, repo
from vitalis.plans import activity
from vitalis.services import logs, proposals
from vitalis.services import plans as svc_plans


def log_nights(env: Env, quality: int = 3, nights: int = 7) -> None:
    for i in range(1, nights + 1):
        night = (env.clock.now_utc() - timedelta(days=i)).date().isoformat()
        logs.log_sleep(
            env.conn, env.now_utc, "UTC", night_of=night, bed_local="23:10", wake_local="07:05", quality=quality
        )


def accepted_activity(env: Env) -> int:
    out = svc_plans.propose_activity(env.conn, env.clock)
    assert out.status == "ok" and out.proposal_id is not None
    return svc_plans.accept_plan(env.conn, out.proposal_id, now_utc=env.now_utc)


def test_nutrition_proposal_changes_nothing_until_accepted(env: Env) -> None:
    out = svc_plans.propose_nutrition(env.conn, env.clock)
    assert out.status == "ok" and out.proposal_id is not None and out.area == "nutrition"
    assert env.count("plans") == 0 and env.count("plan_items") == 0
    prop = proposals.get_proposal(env.conn, out.proposal_id)
    assert prop is not None and (prop.origin, prop.kind, prop.status) == (
        "plan",
        "food_pattern_suggestions",
        "proposed",
    )
    again = svc_plans.propose_nutrition(env.conn, env.clock)
    assert again.proposal_id == out.proposal_id and env.count("proposals") == 1  # the same open proposal, not a second


def test_accepting_a_plan_goes_through_proposals_accept_and_writes_audit(env: Env) -> None:
    out = svc_plans.propose_nutrition(env.conn, env.clock)
    assert out.proposal_id is not None
    res = proposals.accept(env.conn, out.proposal_id, now_utc=env.now_utc)
    assert res.status == "accepted" and list(res.created) == ["plans"]
    plan = plan_repo.active_plan(env.conn, "nutrition")
    assert plan is not None and plan.id == res.created["plans"][0] and plan.origin_proposal_id == out.proposal_id
    assert len(plan.items) == len(out.plan.items) and [i.text for i in plan.items] == [i.text for i in out.plan.items]  # type: ignore[attr-defined]
    audit = env.conn.execute("SELECT actor, proposal_id FROM audit_log WHERE table_name='plans'").fetchone()
    assert (audit["actor"], audit["proposal_id"]) == ("user_confirmed_proposal", out.proposal_id)
    with pytest.raises(proposals.AlreadyDecided):
        proposals.accept(env.conn, out.proposal_id, now_utc=env.now_utc)


def test_a_gated_person_gets_cards_and_no_proposal(env: Env) -> None:
    repo.upsert_profile(env.conn, env.now_utc, ed_caution_until_utc=env.now_utc + 86400)
    out = svc_plans.propose_nutrition(env.conn, env.clock)
    assert out.status != "ok" and out.proposal_id is None and out.cards
    assert env.count("proposals") == 0
    repo.upsert_profile(env.conn, env.now_utc, ed_caution_until_utc=None, adult_confirmed=0)
    out = svc_plans.propose_sleep(env.conn, env.clock)
    assert out.status == "blocked" and out.proposal_id is None and env.count("proposals") == 0


def test_sleep_plan_is_saved_and_accepted(env: Env) -> None:
    log_nights(env)
    out = svc_plans.propose_sleep(env.conn, env.clock)
    assert out.status == "ok" and out.proposal_id is not None
    assert proposals.get_proposal(env.conn, out.proposal_id).kind == "sleep_suggestions"  # type: ignore[union-attr]
    svc_plans.accept_plan(env.conn, out.proposal_id, now_utc=env.now_utc)
    plan = plan_repo.active_plan(env.conn, "sleep")
    assert (
        plan is not None
        and plan.items
        and all(i.source_url.startswith("https://") and i.quoted_line for i in plan.items)
    )


def test_activity_plan_accept_starts_the_level_and_remembers_planned_sessions(env: Env) -> None:
    plan_id = accepted_activity(env)
    levels = plan_repo.activity_levels(env.conn)
    assert len(levels) == 1 and levels[0].change_kind == "start" and levels[0].level_id == 0
    planned = repo.get_setting(env.conn, "activity_week_plan")
    assert planned["plan_id"] == plan_id and isinstance(planned["sessions"], int) and planned["sessions"] >= 1
    # a second proposal this week is built from the accepted level (it never raises it)
    again = svc_plans.propose_activity(env.conn, env.clock)
    assert again.status == "ok" and again.offer is None


def adherent_two_weeks(env: Env) -> None:
    accepted_activity(env)
    for day in range(14):
        when = (env.clock.now_utc() + timedelta(days=day)).strftime("%Y-%m-%dT07:30")
        logs.log_activity(env.conn, env.now_utc, "UTC", activity_as_stated="walk", duration_min=30, start_local=when)
    env.clock.advance(timedelta(days=14))


def test_weekly_snapshots_record_planned_and_done_and_make_the_adherence_rule_work(env: Env) -> None:
    adherent_two_weeks(env)
    assert svc_plans.offer_activity_step(env.conn, env.clock).offer is None  # no snapshots yet: fail closed
    ids = svc_plans.record_weekly_snapshots(env.conn, env.clock, weeks_back=2)
    assert len(ids) == 2
    plan = plan_repo.active_plan(env.conn, "activity")
    assert plan is not None
    snaps = plan_repo.list_progress_snapshots(env.conn, plan.id)
    assert [s.week_start for s in snaps] == ["2027-01-04", "2027-01-11"]
    assert all(
        s.sessions_planned >= 1 and s.sessions_done == s.sessions_planned and s.logged_minutes == 210 for s in snaps
    )
    assert svc_plans.record_weekly_snapshots(env.conn, env.clock, weeks_back=2) == ids  # idempotent
    offer = svc_plans.offer_activity_step(env.conn, env.clock)
    assert offer.status == "offered" and offer.proposal_id is not None and len(plan_repo.activity_levels(env.conn)) == 1
    again = svc_plans.offer_activity_step(env.conn, env.clock)
    assert again.proposal_id == offer.proposal_id  # one open offer, not a pile
    level_id = proposals.accept(env.conn, offer.proposal_id, now_utc=env.now_utc)
    assert level_id.status == "accepted"
    levels = plan_repo.activity_levels(env.conn)
    assert [lv.change_kind for lv in levels] == ["start", "increase"]


def test_a_step_offer_that_is_too_old_is_refused_and_stays_open(env: Env) -> None:
    adherent_two_weeks(env)
    svc_plans.record_weekly_snapshots(env.conn, env.clock, weeks_back=2)
    offer = svc_plans.offer_activity_step(env.conn, env.clock)
    assert offer.proposal_id is not None
    env.clock.advance(timedelta(days=activity.OFFER_VALID_DAYS + 5))
    with pytest.raises(activity.StepRefused):
        svc_plans.accept_step(env.conn, offer.proposal_id, clock=env.clock)
    assert len(plan_repo.activity_levels(env.conn)) == 1
    prop = proposals.get_proposal(env.conn, offer.proposal_id)
    assert prop is not None and prop.status == "proposed"


def test_a_symptom_freezes_the_offer(env: Env) -> None:
    adherent_two_weeks(env)
    svc_plans.record_weekly_snapshots(env.conn, env.clock, weeks_back=2)
    logs.log_symptom(env.conn, env.now_utc, "UTC", symptom_as_stated="sore knee after the walk")
    out = svc_plans.offer_activity_step(env.conn, env.clock)
    assert out.offer is None and out.proposal_id is None


def test_daily_view_has_at_most_three_actions_and_a_symptom_empties_the_day(env: Env) -> None:
    log_nights(env)
    for propose in (svc_plans.propose_nutrition, svc_plans.propose_sleep, svc_plans.propose_activity):
        out = propose(env.conn, env.clock)
        assert out.proposal_id is not None
        proposals.accept(env.conn, out.proposal_id, now_utc=env.now_utc)
    view = svc_plans.daily_view(env.conn, env.clock)
    assert view.status == "ok" and 1 <= len(view.actions) <= 3
    logs.log_symptom(env.conn, env.now_utc, "UTC", symptom_as_stated="sore knee")
    paused = svc_plans.daily_view(env.conn, env.clock)
    assert paused.status == "paused_symptom" and paused.actions == ()
    env.clock.advance(timedelta(days=1))
    assert svc_plans.daily_view(env.conn, env.clock).status == "ok"


def test_daily_plan_ticks_become_action_events(env: Env) -> None:
    out = svc_plans.propose_nutrition(env.conn, env.clock)
    assert out.proposal_id is not None
    proposals.accept(env.conn, out.proposal_id, now_utc=env.now_utc)
    day = svc_plans.propose_daily(env.conn, env.clock)
    assert day.status == "ok" and day.proposal_id is not None
    proposals.accept(env.conn, day.proposal_id, now_utc=env.now_utc)
    plan = plan_repo.active_plan(env.conn, "daily")
    assert plan is not None and 1 <= len(plan.items) <= 3
    assert svc_plans.mark_item(env.conn, plan.items[0].id, "ticked", env.now_utc) is True
    inputs = svc_plans.read_daily_inputs(env.conn, env.clock)
    assert [(e.rule_id, e.event) for e in inputs.events] == [(plan.items[0].rule_id, "done")]


def test_reworded_text_is_shown_but_the_stored_item_stays_canonical(env: Env) -> None:
    def friendly(items: list[dict[str, str]]) -> dict[str, str]:
        return {i["id"]: i["text"].replace("Vegetables or fruit", "Fruit or vegetables") for i in items}

    out = svc_plans.propose_nutrition(env.conn, env.clock, reword=friendly)
    assert out.reworded is True and "Fruit or vegetables" in out.text and out.proposal_id is not None
    svc_plans.accept_plan(env.conn, out.proposal_id, now_utc=env.now_utc)
    plan = plan_repo.active_plan(env.conn, "nutrition")
    assert plan is not None and not any("Fruit or vegetables" in i.text for i in plan.items)


@pytest.mark.parametrize(
    "bad",
    [
        lambda items: {i["id"]: i["text"] + " Aim for 500 kcal" for i in items},  # a number the canonical text lacks
        lambda items: {i["id"]: "You have diabetes" for i in items},  # a diagnosis (lint)
        lambda items: {"made-up-id": "x"},  # ids must be exactly the input set
        lambda items: (_ for _ in ()).throw(RuntimeError("model down")),
    ],
    ids=["number", "diagnosis", "ids", "error"],
)
def test_bad_rewording_falls_back_to_the_fixed_text(env: Env, bad: Any) -> None:
    plain = svc_plans.propose_nutrition(env.conn, env.clock)
    out = svc_plans.propose_nutrition(env.conn, env.clock, reword=bad)
    assert out.reworded is False and out.text == plain.text
    assert "500" not in out.text and "diabetes" not in out.text.lower()


def test_without_a_reword_module_the_fixed_text_is_used(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(svc_plans, "_load_reword", lambda: None)
    out = svc_plans.propose_nutrition(env.conn, env.clock)
    assert out.reworded is False and out.text
    assert json.dumps(out.text)
