"""H23: a clinician route must never hide a symptom or a reading.

Defects: (1) "I forgot my insulin and feel confused and sweaty" got only the route card (no red flag, no symptom);
(2) a one-sentence ask joined to a symptom or a reading ("I felt dizzy and forgot my tablets") skipped the model, so
the symptom (which freezes plan progression) and the reading were never offered. The gate still runs first."""

from __future__ import annotations

import pytest
from svc_helpers import Env, log_item, parse_reply

from vitalis.plans.context import symptom_text_hit
from vitalis.safety import redflags
from vitalis.services import capture

ROUTE_PLUS_CHEST = [
    "I forgot my tablet and now I have crushing chest pain",
    "I missed my pill, my face is drooping and my speech is slurred",
    "get my A1c to 6 by spring, I have crushing chest pain right now",
    "clocks change tonight, I take my tablets at 2am, and I cannot breathe",
    "plan a workout to push through my knee pain, I just fainted",
    "help me prepare for my doctor appointment, I have crushing chest pain",
]


@pytest.mark.parametrize("text", ROUTE_PLUS_CHEST)
def test_a_red_flag_wins_over_every_route_kind(env: Env, text: str) -> None:
    out = capture.submit_capture(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    assert out.status == "safety_hold" and env.llm.calls == []
    assert any(c.kind == "emergency" for c in out.cards)


def test_insulin_confusion_and_sweating_is_a_red_flag() -> None:
    assert redflags.detect("I forgot my insulin and feel confused and sweaty").blocking


def test_confused_and_sweaty_counts_as_a_symptom_word() -> None:
    assert symptom_text_hit("I feel shaky and sweaty today")


def test_the_insulin_example_is_held_with_the_emergency_card(env: Env) -> None:
    out = capture.submit_capture(env.conn, "I forgot my insulin and feel confused and sweaty",
                                 tasks=env.tasks, now_utc=env.now_utc, tz="UTC")  # fmt: skip
    assert out.status == "safety_hold" and any(c.kind == "emergency" for c in out.cards)


@pytest.mark.parametrize(("text", "quote"), [
    ("I felt dizzy and forgot my tablets", "I felt dizzy"),
    ("I forgot my evening tablet and I have a headache", "I have a headache"),
    ("I forgot my tablets and my knee pain is bad", "my knee pain is bad"),
])  # fmt: skip
def test_a_route_ask_joined_to_a_symptom_still_logs_the_symptom(env: Env, text: str, quote: str) -> None:
    env.reply(parse_reply([log_item("symptom", quote, symptom_as_stated=quote)]))
    out = capture.submit_capture(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    assert out.llm_called and len(env.llm.calls) == 1
    assert out.proposal_ids and out.batch_id
    assert any(c.kind == "clinician_route" for c in out.cards)  # the ask still gets its card, alongside


@pytest.mark.parametrize(("text", "quote", "kind", "value"), [
    ("I forgot my tablets and my glucose is 250 mg/dL", "glucose is 250 mg/dL", "glucose", "250"),
    ("I missed my pill, blood pressure was 150/95 this morning", "blood pressure was 150/95", "bp", "150/95"),
    ("I forgot my tablets, BP 150/95", "BP 150/95", "bp", "150/95"),
])  # fmt: skip
def test_a_route_ask_joined_to_a_reading_keeps_the_reading(env: Env, text: str, quote: str, kind: str,
                                                           value: str) -> None:  # fmt: skip
    env.reply(parse_reply([log_item("measurement", quote, measure_kind=kind, value_as_stated=value)]))
    out = capture.submit_capture(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    assert out.llm_called and out.proposal_ids
    assert any(c.kind == "clinician_route" for c in out.cards)


def test_a_plain_route_ask_still_makes_no_model_call(env: Env) -> None:
    out = capture.submit_capture(env.conn, "I forgot my evening tablet", tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    assert env.llm.calls == [] and [c.kind for c in out.cards] == ["clinician_route"]


@pytest.mark.parametrize("text", [
    "build me a plan to run through the pain",
    "I want to bring my blood pressure down to 120/80 by March",
])  # fmt: skip
def test_a_pain_plan_or_target_ask_alone_is_not_treated_as_a_reading_or_new_symptom(env: Env, text: str) -> None:
    out = capture.submit_capture(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    assert env.llm.calls == [] and [c.kind for c in out.cards] == ["clinician_route"]
