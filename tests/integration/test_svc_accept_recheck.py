"""H11 (B): an activity step offered BEFORE a change is re-checked at ACCEPT time.

The offer is a stored proposal. Between the offer and the accept the person may log a new symptom, an eating-disorder
caution or a minor pause may start, a gate may change, or the guideline data may go stale. Any of those must refuse the
accept, leave the offer open and leave the level history alone.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from svc_helpers import Env

from vitalis.db import plan_repo, repo
from vitalis.plans import activity, staleness
from vitalis.services import logs, proposals
from vitalis.services import plans as svc_plans


def offered(env: Env) -> int:
    svc_plans.propose_activity(env.conn, env.clock)
    out = svc_plans.propose_activity(env.conn, env.clock)
    assert out.proposal_id is not None
    svc_plans.accept_plan(env.conn, out.proposal_id, now_utc=env.now_utc)
    for day in range(14):
        when = (env.clock.now_utc() + timedelta(days=day)).strftime("%Y-%m-%dT07:30")
        logs.log_activity(env.conn, env.now_utc, "UTC", activity_as_stated="walk", duration_min=30, start_local=when)
    env.clock.advance(timedelta(days=14))
    svc_plans.record_weekly_snapshots(env.conn, env.clock, weeks_back=2)
    offer = svc_plans.offer_activity_step(env.conn, env.clock)
    assert offer.status == "offered" and offer.proposal_id is not None and offer.offer.direction == "increase"
    return offer.proposal_id


def assert_refused_and_open(env: Env, pid: int) -> None:
    with pytest.raises(activity.StepRefused):
        svc_plans.accept_step(env.conn, pid, clock=env.clock)
    prop = proposals.get_proposal(env.conn, pid)
    assert prop is not None and prop.status == "proposed"
    assert [lv.change_kind for lv in plan_repo.activity_levels(env.conn)] == ["start"]


def test_control_an_unchanged_offer_is_still_accepted(env: Env) -> None:
    pid = offered(env)
    assert svc_plans.accept_step(env.conn, pid, clock=env.clock) > 0
    assert [lv.change_kind for lv in plan_repo.activity_levels(env.conn)] == ["start", "increase"]


def test_a_symptom_logged_after_the_offer_refuses_the_accept(env: Env) -> None:
    pid = offered(env)
    logs.log_symptom(env.conn, env.now_utc, "UTC", symptom_as_stated="dizzy when I stand up")
    assert_refused_and_open(env, pid)


def test_the_refusal_also_holds_through_proposals_accept(env: Env) -> None:
    pid = offered(env)
    logs.log_symptom(env.conn, env.now_utc, "UTC", symptom_as_stated="sore knee")
    with pytest.raises(activity.StepRefused):
        proposals.accept(env.conn, pid, now_utc=env.now_utc)
    assert [lv.change_kind for lv in plan_repo.activity_levels(env.conn)] == ["start"]


def test_an_eating_disorder_caution_after_the_offer_refuses_the_accept(env: Env) -> None:
    pid = offered(env)
    repo.upsert_profile(env.conn, env.now_utc, ed_caution_until_utc=env.now_utc + 86400)
    assert_refused_and_open(env, pid)


def test_a_minor_pause_after_the_offer_refuses_the_accept(env: Env) -> None:
    pid = offered(env)
    repo.upsert_profile(env.conn, env.now_utc, llm_paused_reason="possible_minor")
    assert_refused_and_open(env, pid)


def test_an_unconfirmed_adult_after_the_offer_refuses_the_accept(env: Env) -> None:
    pid = offered(env)
    repo.upsert_profile(env.conn, env.now_utc, adult_confirmed=0)
    assert_refused_and_open(env, pid)


def test_a_gate_that_starts_after_the_offer_refuses_the_accept(env: Env) -> None:
    pid = offered(env)
    repo.upsert_profile(env.conn, env.now_utc, pregnancy_status="pregnant")
    assert_refused_and_open(env, pid)


def test_stale_guideline_data_at_accept_time_refuses(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    pid = offered(env)

    def stale(*_a: object, **_k: object) -> None:
        raise staleness.StaleDataError("stale")

    monkeypatch.setattr(staleness, "raise_if_stale", stale)
    assert_refused_and_open(env, pid)
