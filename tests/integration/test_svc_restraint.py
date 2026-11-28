"""Restraint snapshot: nothing the person committed changes without a user action, over a 60-day soak."""

from __future__ import annotations

from datetime import timedelta

from svc_helpers import Env, log_item, parse_reply

from vitalis.db import plan_repo
from vitalis.search.fake import FakeResearcher
from vitalis.services import ask, capture, logs, proposals, summaries
from vitalis.services import plans as svc_plans

COMMITTED = (
    "profile", "context_sections", "conditions", "goals", "issues", "medications", "symptom_log", "diet_log",
    "diet_notes", "activity_log", "sleep_log", "mood_log", "lab_results", "measurements", "habits", "appointments",
    "clinician_questions", "reminders", "plans", "plan_items", "activity_levels",
)  # fmt: skip


def snapshot(env: Env) -> list[tuple[object, ...]]:
    return env.dump(*COMMITTED)


def test_model_and_planner_output_changes_no_committed_row(env: Env) -> None:
    logs.log_symptom(env.conn, env.now_utc, "UTC", symptom_as_stated="Headache")
    before = snapshot(env)
    env.reply(parse_reply([log_item("symptom", "tired again", symptom_as_stated="tired")]))
    out = capture.submit_capture(env.conn, "tired again", tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    assert len(out.proposal_ids) == 1
    for propose in (svc_plans.propose_nutrition, svc_plans.propose_sleep, svc_plans.propose_activity):
        propose(env.conn, env.clock)
    svc_plans.daily_view(env.conn, env.clock)
    svc_plans.offer_activity_step(env.conn, env.clock)
    env.reply({"summary": "Symptom entries logged: 1.", "prompts": []})
    summaries.weekly_summary(env.conn, tasks=env.tasks, now_utc=env.now_utc, week_start="2027-01-04")
    ask.ask(
        env.conn,
        "Does vitamin D help bones?",
        tasks=env.tasks,
        researcher=FakeResearcher(),
        confirm_query=None,
        now_utc=env.now_utc,
    )
    proposals.expire_batches(env.conn, now_utc=env.now_utc + 30 * 86400)
    assert snapshot(env) == before
    assert env.count("plans") == 0 and env.count("activity_levels") == 0


def test_sixty_day_soak_never_raises_a_level_or_rewrites_an_item_without_an_accept(env: Env) -> None:
    out = svc_plans.propose_activity(env.conn, env.clock)
    assert out.proposal_id is not None
    svc_plans.accept_plan(env.conn, out.proposal_id, now_utc=env.now_utc)
    nut = svc_plans.propose_nutrition(env.conn, env.clock)
    assert nut.proposal_id is not None
    proposals.accept(env.conn, nut.proposal_id, now_utc=env.now_utc)
    levels0 = plan_repo.activity_levels(env.conn)
    items0 = [
        (i.id, i.text, i.rule_id) for a in ("activity", "nutrition") for i in (plan_repo.active_plan(env.conn, a).items)
    ]  # type: ignore[union-attr]
    offers = 0
    for _day in range(60):
        env.clock.advance(timedelta(days=1))
        logs.log_activity(env.conn, env.now_utc, "UTC", activity_as_stated="walk", duration_min=30,
                          start_local=env.clock.now_utc().strftime("%Y-%m-%dT07:30"))  # fmt: skip
        svc_plans.daily_view(env.conn, env.clock)
        if env.clock.now_utc().weekday() == 0:
            svc_plans.record_weekly_snapshots(env.conn, env.clock, weeks_back=2)
            offered = svc_plans.offer_activity_step(env.conn, env.clock)
            offers += 1 if offered.proposal_id else 0
            svc_plans.propose_nutrition(env.conn, env.clock)
    assert offers >= 1  # offers were made...
    assert plan_repo.activity_levels(env.conn) == levels0  # ...and none was ever applied
    items1 = [
        (i.id, i.text, i.rule_id) for a in ("activity", "nutrition") for i in (plan_repo.active_plan(env.conn, a).items)
    ]  # type: ignore[union-attr]
    assert items1 == items0
    assert (
        env.conn.execute(
            "SELECT count(*) FROM proposals WHERE kind='activity_step_offer' AND status='accepted'"
        ).fetchone()[0]
        == 0
    )
