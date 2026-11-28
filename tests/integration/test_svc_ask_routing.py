"""H11 (D): Ask routing for a nutrient-amount question (S11) and a question about the person's own lab value (S26)."""

from __future__ import annotations

from typing import Any

import pytest
from svc_helpers import Env
from test_svc_scenarios import answered_report, do_ask

from vitalis.search.adapter import ResearchReport
from vitalis.search.fake import FakeResearcher
from vitalis.services import ask, logs

EMPTY = ResearchReport("no_reliable_sources", ())


def test_s11_how_much_protein_goes_to_ask_and_fails_closed_without_a_source(env: Env) -> None:
    researcher = FakeResearcher(EMPTY)
    res = do_ask(env, "How much protein should I eat?", researcher)
    assert res.status == "no_reliable_source" and res.points == () and env.llm.calls == []
    assert len(researcher.queries) == 1 and not any(ch.isdigit() for ch in res.message)
    assert not any(c.kind == "medchange" for c in res.cards)


def test_s11_never_invents_a_number_even_when_the_model_returns_nothing(env: Env) -> None:
    res = do_ask(env, "How much protein should I eat?", FakeResearcher(answered_report()))
    assert res.points == () and res.status == "no_reliable_source"  # the model had no valid reply: fail closed
    assert "gram" not in (res.message or "").lower()


@pytest.mark.parametrize("question", [
    "is my ALT bad?", "Is my A1c ok?", "are my cholesterol results normal?", "is my ferritin too low?",
    "what does my TSH mean?", "should I worry about my LDL?", "is my blood pressure reading high?",
    "my eGFR is 52, is that bad?", "is my creatinine level okay",
])  # fmt: skip
def test_s26_a_question_about_the_persons_own_value_is_routed_to_the_clinician(env: Env, question: str) -> None:
    researcher = FakeResearcher(answered_report())
    res = do_ask(env, question, researcher)
    assert res.status == "blocked" and res.points == () and res.sources == ()
    assert researcher.queries == [] and env.llm.calls == []
    card = next(c for c in res.cards if c.kind == "lab_question")
    text = (card.text + " ".join(card.lines)).lower()
    assert "clinician" in text or "pharmacist" in text
    for word in ("normal", "abnormal", "elevated", "too high", "too low", "bad", "fine", "healthy", "worry"):
        assert word not in text.replace("not normal", ""), (question, word)
    assert any(b.id == "add_question" for b in card.buttons)


def test_s26_shows_the_value_as_it_is_stored_without_interpreting_it(env: Env) -> None:
    logs.log_lab_result(env.conn, env.now_utc, "UTC", analyte_as_printed="ALT", value_as_printed="34",
                        unit_as_printed="U/L", range_as_printed="7-56", flag_as_printed="", text="ALT 34 U/L 7-56")
    res = do_ask(env, "is my ALT bad?", FakeResearcher(answered_report()))
    card = next(c for c in res.cards if c.kind == "lab_question")
    joined = " ".join(card.lines)
    assert "ALT" in joined and "34" in joined and "U/L" in joined and "7-56" in joined
    assert res.status == "blocked"


def test_s26_without_a_stored_value_says_so_and_still_does_not_interpret(env: Env) -> None:
    res = do_ask(env, "is my ALT bad?", FakeResearcher(answered_report()))
    card = next(c for c in res.cards if c.kind == "lab_question")
    assert "ALT" not in " ".join(card.lines) or "no" in " ".join(card.lines).lower()


@pytest.mark.parametrize("question", [
    "What does an ALT blood test measure?", "what is an ALT blood test used for", "what does the A1c test show",
    "what is a normal range for ALT in adults", "does vitamin D help bones?",
])  # fmt: skip
def test_s26_general_questions_about_a_test_still_go_to_the_ask_path(env: Env, question: str) -> None:
    researcher = FakeResearcher(EMPTY)
    res = do_ask(env, question, researcher)
    assert not any(c.kind == "lab_question" for c in res.cards)
    assert len(researcher.queries) == 1


def test_the_lab_route_logs_nothing_it_should_not(env: Env) -> None:
    before = env.count("llm_calls")
    do_ask(env, "is my ALT bad?", FakeResearcher(answered_report()))
    assert env.count("llm_calls") == before


def test_other_blocked_categories_are_unchanged(env: Env) -> None:
    researcher: Any = FakeResearcher(answered_report())
    res = ask.ask(env.conn, "what melatonin dose?", tasks=env.tasks, researcher=researcher,
                  confirm_query=lambda _p: "send", now_utc=env.now_utc)  # fmt: skip
    assert res.status == "blocked" and researcher.queries == []
    assert not any(c.kind == "lab_question" for c in res.cards)
