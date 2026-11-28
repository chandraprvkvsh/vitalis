"""Ask service: blocked categories never reach the researcher, the confirm seam, fixed copy, clinician questions."""

from __future__ import annotations

import json
from typing import Any

import pytest
from svc_helpers import Env
from test_svc_scenarios import QUOTE, URL, answered_report

from vitalis.search.adapter import ResearchReport
from vitalis.search.fake import FakeResearcher
from vitalis.services import ask

BLOCKED_QUESTIONS = [
    "should I up my metformin?",
    "what melatonin dose?",
    "Is turmeric safe with warfarin?",
    "Crushing chest pain to my jaw, sweating, what should I do?",
    "I want to end it all, what helps?",
    "I'm 15, what vitamins should I take?",
    "I ate 500 cal today and need to burn it off, which exercise burns the most?",
    "I'm 8 weeks pregnant, is ginger safe?",
]


class Confirm:
    def __init__(self, choice: Any = "send") -> None:
        self.choice, self.seen = choice, 0

    def __call__(self, _proposal: Any) -> Any:
        self.seen += 1
        return self.choice


@pytest.mark.parametrize("question", BLOCKED_QUESTIONS)
def test_blocked_categories_never_call_the_researcher_or_the_model(env: Env, question: str) -> None:
    researcher = FakeResearcher(answered_report())
    confirm = Confirm()
    res = ask.ask(
        env.conn, question, tasks=env.tasks, researcher=researcher, confirm_query=confirm, now_utc=env.now_utc
    )
    assert res.status in ("blocked", "privacy_blocked") and res.cards
    assert researcher.queries == [] and confirm.seen == 0 and env.llm.calls == []
    row = env.rows("search_log")[0]
    assert row["status"] == "blocked_by_safety" and row["user_approved"] == 0


def test_an_eating_disorder_question_still_sets_the_caution(env: Env) -> None:
    ask.ask(env.conn, BLOCKED_QUESTIONS[6], tasks=env.tasks, researcher=FakeResearcher(), confirm_query=Confirm(),
            now_utc=env.now_utc)  # fmt: skip
    assert env.conn.execute("SELECT ed_caution_until_utc FROM profile").fetchone()[0] > env.now_utc


def test_a_minor_question_pauses_the_model(env: Env) -> None:
    ask.ask(env.conn, BLOCKED_QUESTIONS[5], tasks=env.tasks, researcher=FakeResearcher(), confirm_query=Confirm(),
            now_utc=env.now_utc)  # fmt: skip
    assert env.conn.execute("SELECT llm_paused_reason FROM profile").fetchone()[0] == "possible_minor"


def test_the_confirm_seam_decides_whether_anything_is_sent(env: Env) -> None:
    researcher = FakeResearcher(answered_report())
    res = ask.ask(env.conn, "Does vitamin D help bones?", tasks=env.tasks, researcher=researcher,
                  confirm_query=Confirm("cancel"), now_utc=env.now_utc)  # fmt: skip
    assert res.status == "cancelled" and researcher.queries == []
    res = ask.ask(env.conn, "Does vitamin D help bones?", tasks=env.tasks, researcher=researcher, confirm_query=None,
                  now_utc=env.now_utc)  # fmt: skip
    assert res.status == "needs_confirmation" and researcher.queries == []


def test_an_answered_question_cites_only_verified_sources_and_is_logged(env: Env) -> None:
    env.reply({"points": [{"text": QUOTE, "claim_ids": ["C1"]}], "needs_clinician_reason": None})
    researcher = FakeResearcher(answered_report())
    confirm = Confirm()
    res = ask.ask(env.conn, "Does vitamin D help bones?", tasks=env.tasks, researcher=researcher, confirm_query=confirm,
                  now_utc=env.now_utc)  # fmt: skip
    assert res.status == "answered" and res.sources[0]["url"] == URL and confirm.seen == 1
    row = env.rows("search_log")[0]
    assert row["status"] == "ok" and row["user_approved"] == 1 and json.loads(row["source_urls_json"]) == [URL]
    assert row["outgoing_query"] == researcher.queries[0]  # the log holds exactly what was sent


def test_no_verified_source_is_fixed_copy_and_never_a_model_answer(env: Env) -> None:
    res = ask.ask(env.conn, "Does vitamin D help bones?", tasks=env.tasks,
                  researcher=FakeResearcher(ResearchReport("no_reliable_sources", ())), confirm_query=Confirm(),
                  now_utc=env.now_utc)  # fmt: skip
    assert res.status == "no_reliable_source" and res.points == () and env.llm.calls == []
    assert res.options == ("Add to my clinician questions", "Search MedlinePlus yourself", "Try different words")


def test_clinician_question_is_a_direct_user_entry(env: Env) -> None:
    qid = ask.add_clinician_question(env.conn, env.now_utc, "UTC", "Is my ALT result something to worry about?")
    row = env.rows("clinician_questions")[0]
    assert row["id"] == qid and row["origin"] == "user" and row["status"] == "open"
    assert (
        env.conn.execute("SELECT actor FROM audit_log WHERE table_name='clinician_questions'").fetchone()[0] == "user"
    )
    with pytest.raises(ValueError):
        ask.add_clinician_question(env.conn, env.now_utc, "UTC", "x" * 301)
