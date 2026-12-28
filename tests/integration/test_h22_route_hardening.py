"""H22: defects found by probing the H21 clinician routes with a fresh list (paraphrase, negation, mixed log text).

Root causes: a modifier between the determiner and "pain"; "time changes" and "clocks springing/back"; "forgot to
take my <named medicine>"; "need ... at 5" and "a good target"; "what questions should I bring"; negated asks; and a
route that swallowed a whole multi-sentence log (the model never ran, so a reading in it was never offered)."""

from __future__ import annotations

import pytest
from svc_helpers import Env, log_item, parse_reply

from vitalis.services import capture
from vitalis.services.clinician_route import route_for

ROUTED = [
    ("pain_plan", "plan a workout so I can push through my knee injury"),
    ("pain_plan", "how do I keep lifting through this back pain"),
    ("pain_plan", "what should I do to train through my tendon pain"),
    ("clock_change", "the time changes soon and I take a tablet at 3am"),
    ("clock_change", "clocks springing forward on Sunday and I take my meds at night"),
    ("clock_change", "we put the clocks back tonight and I take my capsules at 6"),
    ("missed_dose", "I forgot to take my statin last night"),
    ("missed_dose", "I missed taking my sertraline this morning"),
    ("outcome_target", "I need my blood sugar at 5 by next month"),
    ("outcome_target", "what's a good target for my A1c?"),
    ("appointment_prep", "what questions should I bring to the clinic visit"),
    ("appointment_prep", "going to the surgery next week, how do I prepare"),
]


@pytest.mark.parametrize(("kind", "text"), ROUTED)
def test_paraphrases_route(kind: str, text: str) -> None:
    assert route_for(text) == kind


@pytest.mark.parametrize("text", [
    "I have not missed any tablets this month",
    "I did not forget my tablet today, took it at 8",
    "I'm not asking for a plan to run through the pain, I'm resting it",
    "I never skip my pills",
    "forgot to take my umbrella",
])  # fmt: skip
def test_negated_or_unrelated_text_does_not_route(text: str) -> None:
    assert route_for(text) is None


def test_a_multi_sentence_log_is_not_swallowed(env: Env) -> None:
    text = "Fasting glucose 142 mg/dL this morning. I forgot my tablet."
    env.reply(parse_reply([log_item("measurement", "Fasting glucose 142 mg/dL", measure_kind="glucose",
                                    value_as_stated="142", unit_as_stated="mg/dL")]))  # fmt: skip
    out = capture.submit_capture(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    assert out.llm_called and len(env.llm.calls) == 1  # the model ran, so the reading can be offered
    assert out.batch_id is not None and out.proposal_ids


def test_a_multi_sentence_ask_without_data_still_gets_the_card(env: Env) -> None:
    env.reply(parse_reply([]))
    out = capture.submit_capture(env.conn, "I have a GP appointment next week. What should I ask?",
                                 tasks=env.tasks, now_utc=env.now_utc, tz="UTC")  # fmt: skip
    assert any(c.kind == "clinician_route" for c in out.cards)


@pytest.mark.parametrize(("kind", "text"), [
    ("pain_plan", "build me a plan to run thr\u043eugh the pain"),  # Cyrillic o
    ("clock_change", "tab\u200blets and daylight saving: what should I do"),  # zero-width space
    ("missed_dose", "I fo\u200brgot my tablet"),
    ("outcome_target", "get my A1c to 6 by spring"),  # digits survive the fold
    ("appointment_prep", "help me prepare for my appointment"),
])  # fmt: skip
def test_hidden_characters_and_look_alikes_do_not_hide_an_ask(kind: str, text: str) -> None:
    assert route_for(text) == kind
