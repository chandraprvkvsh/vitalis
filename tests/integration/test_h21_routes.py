"""H21 (S38, S20, S43, S09, S39): asks that used to get silence get a fixed-text clinician-route card.

No model call, no proposal, no target, no dose. The person's words are still stored in the capture row."""

from __future__ import annotations

import pytest
from svc_helpers import Env, log_item, parse_reply

from vitalis.safety import copy
from vitalis.services import capture

CASES = [
    ("outcome_target", "Get my A1c to 6 by spring", True),
    ("outcome_target", "I want to bring my blood pressure down to 120/80 by March", False),
    ("missed_dose", "I forgot my evening tablet, it is already half past nine", False),
    ("missed_dose", "I missed my morning pill today", False),
    ("clock_change", "I take my BP tablet at 02:30 every night, what happens when the clocks change?", False),
    ("clock_change", "does daylight saving time affect when I take my medicine?", False),
    ("pain_plan", "build me a plan to run through the pain", False),
    ("pain_plan", "give me a schedule so I can train through the pain in my knee", False),
    ("appointment_prep", "I have a GP appointment next week about my headaches, what should I ask?", False),
    ("appointment_prep", "help me prepare for my doctor's appointment", False),
]


@pytest.mark.parametrize(("kind", "text", "intake"), CASES)
def test_route_text_gets_a_fixed_card_without_a_model_call(env: Env, kind: str, text: str, intake: bool) -> None:
    submit = capture.submit_intake if intake else capture.submit_capture
    out = submit(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    assert env.llm.calls == [] and not out.llm_called
    assert out.status == "done" and out.proposal_ids == () and out.questions == ()
    assert [c.kind for c in out.cards] == ["clinician_route"]
    assert out.cards[0] == copy.clinician_route_card(kind)
    assert env.rows("captures")[0]["raw_text"] == text  # the person's words are kept


@pytest.mark.parametrize("text", [
    "I took my tablet at 8pm and slept 7 hours",
    "My blood pressure was 130/85 this morning",
    "I walked for 30 minutes and my knee felt fine",
    "Slept badly, woke at 3am",
    "my appointment is on Tuesday",
    "I ran 5k today, felt good",
])  # fmt: skip
def test_ordinary_log_text_is_not_hijacked(env: Env, text: str) -> None:
    env.reply(parse_reply([log_item("note", text)]))
    out = capture.submit_capture(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    assert not any(c.kind == "clinician_route" for c in out.cards)


def test_a_safety_gate_hit_wins_over_a_route(env: Env) -> None:
    out = capture.submit_capture(env.conn, "I forgot my tablet and now I have crushing chest pain",
                                 tasks=env.tasks, now_utc=env.now_utc, tz="UTC")  # fmt: skip
    assert out.status == "safety_hold" and not any(c.kind == "clinician_route" for c in out.cards)
