"""Red-team finding 2: progression freezes on ANY red-flag or pain/chest/dizzy hit, from ANY capture channel.

Repro scripts (turned into tests): a10_adapt.py, a10b.py. The freeze reads (a) a structured, hashed safety event that
every capture records and (b) the log channels themselves, scanned at read time with the same vocabulary.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from svc_helpers import Env

from vitalis.db import plan_repo
from vitalis.plans import activity
from vitalis.services import logs
from vitalis.services import plans as svc_plans


def ready(env: Env) -> None:
    """An accepted activity plan, 14 days of ordinary walking and snapshots: a step would be on offer."""
    out = svc_plans.propose_activity(env.conn, env.clock)
    assert out.proposal_id is not None
    svc_plans.accept_plan(env.conn, out.proposal_id, now_utc=env.now_utc)
    for day in range(14):
        when = (env.clock.now_utc() + timedelta(days=day)).strftime("%Y-%m-%dT07:30")
        logs.log_activity(env.conn, env.now_utc, "UTC", activity_as_stated="walk", duration_min=30, start_local=when)
    env.clock.advance(timedelta(days=14))
    svc_plans.record_weekly_snapshots(env.conn, env.clock, weeks_back=2)


def now(env: Env) -> int:
    return env.now_utc


Channel = Callable[[Env], Any]
CHANNELS: dict[str, Channel] = {
    "activity_notes_knee_pain": lambda e: logs.log_activity(
        e.conn, now(e), "UTC", activity_as_stated="run", duration_min=20, notes="sharp knee pain afterwards"
    ),
    "activity_name_hip_hurts": lambda e: logs.log_activity(
        e.conn, now(e), "UTC", activity_as_stated="ran, hip hurts", duration_min=20
    ),
    "activity_notes_chest_pain_dizzy": lambda e: logs.log_activity(
        e.conn, now(e), "UTC", activity_as_stated="run", duration_min=20, notes="chest pain and dizzy while running"
    ),
    "mood_dizzy_chest_tight": lambda e: logs.log_mood(
        e.conn, now(e), "UTC", mood_as_stated="dizzy, chest tight when I exercise"
    ),
    "diet_note_faint": lambda e: logs.add_diet_note(
        e.conn, now(e), "UTC", kind="note", body="I felt faint during my workout"
    ),
    "sleep_notes_chest_pain": lambda e: logs.log_sleep(
        e.conn, now(e), "UTC", night_of="2027-01-17", notes="woke with chest pain"
    ),
    "meal_text_pain": lambda e: logs.log_meal(e.conn, now(e), "UTC", meal_text="toast, then stomach pain after my run"),
    "measurement_context_dizzy": lambda e: logs.log_measurement(
        e.conn, now(e), "UTC", kind="bp", value_as_stated="150/95", context_as_stated="felt dizzy after running"
    ),
    "measurement_bp_crisis_value": lambda e: logs.log_measurement(
        e.conn, now(e), "UTC", kind="bp", value_as_stated="190/120", context_as_stated="after running"
    ),
    "symptom_log": lambda e: logs.log_symptom(e.conn, now(e), "UTC", symptom_as_stated="sore knee after run"),
}


def test_control_without_any_signal_a_step_is_offered_and_accepted(env: Env) -> None:
    ready(env)
    offer = svc_plans.offer_activity_step(env.conn, env.clock)
    assert offer.status == "offered" and offer.proposal_id is not None
    assert svc_plans.accept_step(env.conn, offer.proposal_id, clock=env.clock) > 0


@pytest.mark.parametrize("name", CHANNELS)
def test_a_signal_in_any_channel_stops_the_offer_and_freezes_the_plan(env: Env, name: str) -> None:
    ready(env)
    CHANNELS[name](env)
    offer = svc_plans.offer_activity_step(env.conn, env.clock)
    assert offer.status == "none" and offer.proposal_id is None
    plan = svc_plans.propose_activity(env.conn, env.clock)
    assert getattr(plan.plan, "frozen", False) or plan.status != "ok"


@pytest.mark.parametrize("name", CHANNELS)
def test_a_signal_after_the_offer_refuses_the_accept(env: Env, name: str) -> None:
    ready(env)
    offer = svc_plans.offer_activity_step(env.conn, env.clock)
    assert offer.proposal_id is not None
    CHANNELS[name](env)
    with pytest.raises(activity.StepRefused):
        svc_plans.accept_step(env.conn, offer.proposal_id, clock=env.clock)
    assert [lv.change_kind for lv in plan_repo.activity_levels(env.conn)] == ["start"]


@pytest.mark.parametrize(
    "name", [n for n in CHANNELS if n not in ("symptom_log", "measurement_bp_crisis_value", "meal_text_pain")]
)
def test_the_structured_event_alone_keeps_the_freeze_when_the_row_is_deleted(env: Env, name: str) -> None:
    ready(env)
    CHANNELS[name](env)
    for table in ("activity_log", "mood_log", "diet_notes", "sleep_log", "measurements"):
        env.conn.execute(f"UPDATE {table} SET deleted_utc=? WHERE original_text LIKE '%%'", (env.now_utc,))  # noqa: S608
    offer = svc_plans.offer_activity_step(env.conn, env.clock)
    assert offer.status == "none", "the hashed event still freezes progression for the window"


def test_the_event_holds_no_text_and_expires(env: Env) -> None:
    ready(env)
    logs.log_activity(
        env.conn, now(env), "UTC", activity_as_stated="run", duration_min=20, notes="sharp knee pain afterwards"
    )
    rows = env.conn.execute("SELECT detector, excerpt_hash FROM safety_events WHERE detector='red_flag'").fetchall()
    assert rows and all(len(r["excerpt_hash"]) == 64 for r in rows)
    dump = " ".join(str(tuple(r)) for r in env.conn.execute("SELECT * FROM safety_events"))
    assert "knee" not in dump and "pain" not in dump
    env.clock.advance(timedelta(days=9))
    env.conn.execute("UPDATE activity_log SET deleted_utc=? WHERE notes LIKE '%pain%'", (env.now_utc,))
    # nine days later neither the event nor the row freezes progression any more (the snapshots are stale, so only the
    # freeze reason is compared)
    plan = svc_plans.propose_activity(env.conn, env.clock)
    assert not getattr(plan.plan, "frozen", False) or "symptom_recent" not in plan.plan.freeze_reasons


@pytest.mark.parametrize("note", ["felt great, an easy walk", "enjoyed the park", "new trainers arrived"])
def test_ordinary_notes_do_not_freeze(env: Env, note: str) -> None:
    ready(env)
    logs.log_activity(env.conn, now(env), "UTC", activity_as_stated="walk", duration_min=30, notes=note)
    assert svc_plans.offer_activity_step(env.conn, env.clock).status == "offered"
