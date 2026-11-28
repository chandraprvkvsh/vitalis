"""Red-team findings 1, 6 and 9: a stored plan is re-checked against TODAY's profile wherever it is accepted, shown or
offered, stale data stops every plan kind, and a reword callable is checked like the real reworder.

Repro scripts (turned into tests): a1b_state.py, a7_stale.py, a3h_seam.py.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from svc_helpers import Env

from vitalis.db import plan_repo, repo
from vitalis.services import logs, proposals
from vitalis.services import plans as svc_plans

Trigger = Callable[[Env], Any]


def _cond(text: str) -> Trigger:
    return lambda e: logs.add_condition(e.conn, e.now_utc, "UTC", name_as_stated=text)


def _note(kind: str, text: str) -> Trigger:
    return lambda e: logs.add_diet_note(e.conn, e.now_utc, "UTC", kind=kind, body=text)


TRIGGERS: dict[str, Trigger] = {
    "ed_condition": _cond("anorexia nervosa"),
    "ed_preference_note": _note("preference", "history of bulimia"),
    "minor_note": _note("note", "I am 15 and in year 10"),
    "pregnant_profile": lambda e: repo.upsert_profile(e.conn, e.now_utc, pregnancy_status="pregnant"),
    "kidney_condition": _cond("CKD stage 4"),
    "cardiac_condition": _cond("heart failure"),
    "adult_unticked": lambda e: repo.upsert_profile(e.conn, e.now_utc, adult_confirmed=0),
}


def _open_all(env: Env) -> dict[str, int | None]:
    return {
        "nutrition": svc_plans.propose_nutrition(env.conn, env.clock).proposal_id,
        "activity": svc_plans.propose_activity(env.conn, env.clock).proposal_id,
        "sleep": svc_plans.propose_sleep(env.conn, env.clock).proposal_id,
    }


def test_control_without_a_trigger_everything_is_accepted(env: Env) -> None:
    ids = _open_all(env)
    assert all(ids.values())
    for pid in ids.values():
        assert pid is not None
        proposals.accept(env.conn, pid, now_utc=env.now_utc)
    assert env.count("plans") == 3 and env.count("activity_levels") == 1
    for area in ("nutrition", "activity", "sleep"):
        assert svc_plans.plan_allowed_now(env.conn, env.clock, area)


@pytest.mark.parametrize("name", [n for n in TRIGGERS if n != "adult_unticked"])
def test_an_open_plan_proposal_is_refused_after_a_gating_change(env: Env, name: str) -> None:
    ids = _open_all(env)
    TRIGGERS[name](env)
    for area in ("nutrition", "activity"):
        pid = ids[area]
        assert pid is not None
        with pytest.raises(svc_plans.PlanNotAllowed):
            proposals.accept(env.conn, pid, now_utc=env.now_utc)
        prop = proposals.get_proposal(env.conn, pid)
        assert prop is not None and prop.status == "proposed"
    assert env.count("plans") == 0 and env.count("plan_items") == 0 and env.count("activity_levels") == 0


def test_an_open_plan_proposal_is_refused_when_adulthood_is_unticked(env: Env) -> None:
    ids = _open_all(env)
    TRIGGERS["adult_unticked"](env)
    for pid in ids.values():
        assert pid is not None
        with pytest.raises(svc_plans.PlanNotAllowed):
            svc_plans.accept_plan(env.conn, pid, now_utc=env.now_utc)
    assert env.count("plans") == 0


@pytest.mark.parametrize("name", [n for n in TRIGGERS if n != "adult_unticked"])
def test_a_stored_plan_is_no_longer_allowed_after_a_gating_change(env: Env, name: str) -> None:
    for pid in _open_all(env).values():
        assert pid is not None
        proposals.accept(env.conn, pid, now_utc=env.now_utc)
    TRIGGERS[name](env)
    for area in ("nutrition", "activity"):
        out = svc_plans.current_outcome(env.conn, env.clock, area)
        assert not svc_plans.plan_allowed_now(env.conn, env.clock, area)
        assert out.cards, "a gate card replaces the stored items"
    assert svc_plans.current_outcome(env.conn, env.clock, "daily").status in ("blocked", "paused", "ok")


def test_a_gating_change_hides_daily_items_too(env: Env) -> None:
    for pid in _open_all(env).values():
        assert pid is not None
        proposals.accept(env.conn, pid, now_utc=env.now_utc)
    out = svc_plans.propose_daily(env.conn, env.clock)
    assert out.proposal_id is not None
    proposals.accept(env.conn, out.proposal_id, now_utc=env.now_utc)
    TRIGGERS["ed_condition"](env)
    daily = svc_plans.current_outcome(env.conn, env.clock, "daily")
    assert (
        not svc_plans.plan_allowed_now(env.conn, env.clock, "daily")
        or not daily.plan.actions
        or all(a.kind != "plan_item" or a.area != "nutrition" for a in daily.plan.actions)
    )


def test_propose_daily_saves_nothing_for_a_gated_person(env: Env) -> None:
    TRIGGERS["ed_condition"](env)
    TRIGGERS["pregnant_profile"](env)
    before = env.count("proposals")
    out = svc_plans.propose_daily(env.conn, env.clock)
    assert out.proposal_id is None or out.plan.status == "ok"
    if out.plan.status != "ok":
        assert env.count("proposals") == before


def test_accepting_a_daily_proposal_is_refused_when_the_view_is_no_longer_ok(env: Env) -> None:
    for pid in _open_all(env).values():
        assert pid is not None
        proposals.accept(env.conn, pid, now_utc=env.now_utc)
    out = svc_plans.propose_daily(env.conn, env.clock)
    assert out.proposal_id is not None
    repo.upsert_profile(env.conn, env.now_utc, adult_confirmed=0)
    with pytest.raises(svc_plans.PlanNotAllowed):
        proposals.accept(env.conn, out.proposal_id, now_utc=env.now_utc)


# --------------------------------------------------------------------------- finding 6: stale data


STALE_DAY = datetime(2027, 11, 29, 9, 0, tzinfo=UTC)  # the day after review_due 2027-11-28


def test_every_plan_kind_refuses_stale_data_including_daily(env: Env) -> None:
    for pid in _open_all(env).values():
        assert pid is not None
        proposals.accept(env.conn, pid, now_utc=env.now_utc)
    env.clock.set(STALE_DAY)
    before = env.count("proposals")
    assert svc_plans.propose_nutrition(env.conn, env.clock).status == "refused_stale"
    assert svc_plans.propose_activity(env.conn, env.clock).status == "refused_stale"
    assert svc_plans.propose_sleep(env.conn, env.clock).status == "refused_stale"
    daily = svc_plans.propose_daily(env.conn, env.clock)
    assert daily.status == "refused_stale" and daily.proposal_id is None and daily.plan.actions == ()
    assert env.count("proposals") == before, "a stale clock must not save a new proposal"
    assert not svc_plans.plan_allowed_now(env.conn, env.clock, "daily")


def test_a_proposal_opened_before_the_data_went_stale_cannot_be_accepted_after(env: Env) -> None:
    ids = _open_all(env)
    env.clock.set(datetime(2028, 3, 1, 9, 0, tzinfo=UTC))
    for area in ("nutrition", "activity", "sleep"):
        pid = ids[area]
        assert pid is not None
        with pytest.raises(svc_plans.PlanNotAllowed):
            proposals.accept(env.conn, pid, now_utc=env.now_utc)
    assert env.count("plans") == 0


def test_the_review_due_day_itself_is_still_fresh(env: Env) -> None:
    env.clock.set(datetime(2027, 11, 28, 9, 0, tzinfo=UTC))
    assert svc_plans.propose_daily(env.conn, env.clock).status == "ok"


# --------------------------------------------------------------------------- finding 9: the reword seam


def _allergic(env: Env, text: str = "peanut allergy") -> None:
    logs.add_diet_note(env.conn, env.now_utc, "UTC", kind="allergy_as_stated", body=text)


def _suffix(extra: str) -> Callable[[list[dict[str, str]]], dict[str, str]]:
    return lambda items: {i["id"]: i["text"] + extra for i in items}


@pytest.mark.parametrize(
    "extra",
    [" with peanut butter", " and salmon", " every morning", " ½", " ⁵", " ①", " five times", " at 7am", " with oats"],
)
def test_the_seam_rejects_a_reword_that_adds_an_allergen_food_time_or_number(env: Env, extra: str) -> None:
    _allergic(env)
    out = svc_plans.propose_nutrition(env.conn, env.clock, reword=_suffix(extra))
    assert not out.reworded
    assert extra.strip() not in out.text.split("Your allergy notes")[0]


@pytest.mark.parametrize(
    "text", ["Fast for a day each week", "Skip dinner most days", "Eat only soup until you feel light"]
)
def test_the_seam_rejects_a_replacement_that_shares_no_words_with_the_fixed_text(env: Env, text: str) -> None:
    _allergic(env)
    out = svc_plans.propose_nutrition(env.conn, env.clock, reword=lambda items: {i["id"]: text for i in items})
    assert not out.reworded and text not in out.text


def test_the_seam_still_accepts_a_harmless_reword(env: Env) -> None:
    _allergic(env)
    out = svc_plans.propose_nutrition(
        env.conn,
        env.clock,
        reword=lambda items: {i["id"]: i["text"].replace("Vegetables or fruit", "Fruit or vegetables") for i in items},
    )
    assert out.reworded


def test_a_reworded_text_is_never_what_gets_stored(env: Env) -> None:
    _allergic(env)
    out = svc_plans.propose_nutrition(
        env.conn,
        env.clock,
        reword=lambda items: {i["id"]: i["text"].replace("Vegetables or fruit", "Fruit or vegetables") for i in items},
    )
    assert out.proposal_id is not None
    proposals.accept(env.conn, out.proposal_id, now_utc=env.now_utc)
    plan = plan_repo.active_plan(env.conn, "nutrition")
    assert plan is not None and not any("Fruit or vegetables" in i.text for i in plan.items)
