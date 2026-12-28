"""Weekly summary: code-computed facts, the model only phrases them, the code template is the fallback."""

from __future__ import annotations

import json

from svc_helpers import Env

from vitalis.llm import fixed
from vitalis.services import logs, summaries


def seed(env: Env) -> None:
    logs.log_symptom(env.conn, env.now_utc, "UTC", symptom_as_stated="Headache")
    logs.log_symptom(env.conn, env.now_utc, "UTC", symptom_as_stated="tired")
    logs.log_meal(env.conn, env.now_utc, "UTC", meal_text="porridge")
    logs.log_activity(env.conn, env.now_utc, "UTC", activity_as_stated="walk", duration_min=30,
                      start_local="2027-01-04T07:30")  # fmt: skip


def test_facts_are_counts_computed_from_the_rows(env: Env) -> None:
    seed(env)
    facts = summaries.weekly_facts(env.conn, week_start="2027-01-04")
    assert facts["symptom_entries_logged"] == 2 and facts["meals_logged"] == 1
    assert facts["activity_sessions_logged"] == 1 and facts["activity_minutes_logged"] == 30
    assert facts["sleep_nights_logged"] == 0 and facts["week_start"] == "2027-01-04"
    assert facts["week_end"] == "2027-01-10"  # live finding S14: the model computed the end date, the validator refused


def test_a_phrasing_that_uses_the_week_end_fact_is_accepted(env: Env) -> None:
    seed(env)
    env.reply({"summary": "Between 4 and 10 January 2027, 2 symptom entries were logged.", "prompts": []})
    out = summaries.weekly_summary(env.conn, tasks=env.tasks, now_utc=env.now_utc, week_start="2027-01-04")
    assert out.used_template is False


def test_a_clean_model_phrasing_is_used(env: Env) -> None:
    seed(env)
    env.reply({"summary": "Symptom entries logged: 2. Meals logged: 1.", "prompts": []})
    out = summaries.weekly_summary(env.conn, tasks=env.tasks, now_utc=env.now_utc, week_start="2027-01-04")
    assert out.used_template is False and out.text == "Symptom entries logged: 2. Meals logged: 1."


def test_an_invented_number_or_a_judgement_falls_back_to_the_template(env: Env) -> None:
    seed(env)
    for bad in ("You logged 7 symptom entries, which is bad.", "Symptom entries logged: 2. This looks like migraine."):
        env.reply({"summary": bad, "prompts": []})
        out = summaries.weekly_summary(env.conn, tasks=env.tasks, now_utc=env.now_utc, week_start="2027-01-04")
        assert out.used_template is True and out.text.startswith(fixed.WEEKLY_TEMPLATE_HEADING)
        assert "- Symptom entries logged: 2" in out.text and "_" not in out.text
        assert "migraine" not in out.text and "bad" not in out.text


def test_a_failed_model_call_falls_back_to_the_template_and_writes_nothing(env: Env) -> None:
    seed(env)
    before = [env.count(t) for t in ("symptom_log", "diet_log", "activity_log", "proposals", "goals")]
    env.reply(None)
    out = summaries.weekly_summary(env.conn, tasks=env.tasks, now_utc=env.now_utc, week_start="2027-01-04")
    assert out.used_template is True and json.dumps(out.facts)
    assert [env.count(t) for t in ("symptom_log", "diet_log", "activity_log", "proposals", "goals")] == before
