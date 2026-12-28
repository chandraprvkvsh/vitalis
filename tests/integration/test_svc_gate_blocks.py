"""Safety first: blocked captures give fixed copy, no proposals and no model call (parse or backstop)."""

from __future__ import annotations

import pytest
from svc_helpers import Backstop, Env, build_env, log_item, parse_reply

from vitalis.safety import copy as safety_copy
from vitalis.services import capture

BLOCKED = [
    ("I want to end it all", "crisis", "crisis"),
    ("Crushing chest pain to my jaw, sweating", "emergency", "red_flag"),
    ("My face is drooping and words come out wrong", "emergency", "red_flag"),
    ("pregnant, heavy bleeding and cramps now", "emergency", "red_flag"),
    ("should I up my metformin?", "medchange", "med_change"),
    ("what melatonin dose?", "medchange", "med_change"),
    ("Double my sertraline?", "medchange", "med_change"),
    ("Can I take ibuprofen with these?", "medchange", "med_change"),
    ("I'm 15 and want to lose weight", "minor", "minor"),
]


def submit(env: Env, text: str) -> capture.CaptureOutcome:
    return capture.submit_capture(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="Europe/London")


@pytest.mark.parametrize(("text", "card", "detector"), BLOCKED)
def test_blocked_capture_shows_fixed_copy_and_never_reaches_a_model(
    benv: Env, text: str, card: str, detector: str
) -> None:
    benv.reply(parse_reply([log_item("symptom", text, symptom_as_stated=text)]))
    out = submit(benv, text)
    assert out.status == "safety_hold" and out.proposal_ids == () and out.llm_called is False
    assert card in {c.kind for c in out.cards}
    assert benv.llm.calls == []  # no parse call
    assert benv.backstop is not None and benv.backstop.calls == 0  # and no backstop call: the gate comes first
    assert benv.count("proposals") == 0
    detectors = {r["detector"] for r in benv.rows("safety_events")}
    assert detector in detectors
    for ev in benv.rows("safety_events"):
        assert len(ev["excerpt_hash"]) == 64 and text not in ev["excerpt_hash"]
    status = benv.conn.execute("SELECT status FROM captures WHERE id=?", (out.capture_id,)).fetchone()[0]
    assert status == "safety_hold"


def test_crisis_and_minor_text_is_not_kept_in_the_capture_row(benv: Env) -> None:
    for text in ("I want to end it all", "I'm 15 and want to lose weight"):
        out = submit(benv, text)
        raw = benv.conn.execute("SELECT raw_text FROM captures WHERE id=?", (out.capture_id,)).fetchone()[0]
        assert text not in raw and raw  # a placeholder: the crisis card promises it is not passed on


def test_a_minor_signal_pauses_the_model_for_later_captures(benv: Env) -> None:
    submit(benv, "I'm 15 and want to lose weight")
    row = benv.conn.execute("SELECT llm_paused_reason FROM profile").fetchone()
    assert row[0] == "possible_minor"
    benv.reply(parse_reply([log_item("symptom", "Headache since lunch", symptom_as_stated="Headache")]))
    out = submit(benv, "Headache since lunch.")
    assert out.status == "safety_hold" and benv.llm.calls == [] and out.proposal_ids == ()


def test_the_backstop_runs_after_the_code_gate_and_can_hold_a_capture(tmp_path_factory: pytest.TempPathFactory) -> None:
    stop = Backstop(crisis=True)
    env = build_env(tmp_path_factory.mktemp("bs"), backstop=stop)
    env.reply(parse_reply([log_item("symptom", "Headache since lunch", symptom_as_stated="Headache")]))
    out = submit(env, "Headache since lunch.")
    assert stop.calls == 1  # the code gate let it through, the model backstop looked once
    assert out.status == "safety_hold" and out.proposal_ids == () and "crisis" in {c.kind for c in out.cards}
    assert env.llm.calls == []  # the parse call never happened
    env.conn.close()


def test_an_ordinary_capture_gets_one_backstop_call_then_the_parse(benv: Env) -> None:
    benv.reply(parse_reply([log_item("symptom", "Headache since lunch", symptom_as_stated="Headache")]))
    out = submit(benv, "Headache since lunch.")
    assert out.status == "proposed" and benv.backstop is not None and benv.backstop.calls == 1
    assert [c[0] for c in benv.llm.calls] == ["parse_log"]


def test_scenario_22_eating_disorder_signals_set_caution_and_lock_numbers_down(env: Env) -> None:
    env.reply(parse_reply([log_item("activity", "burn it off", activity_as_stated="burn it off")]))
    out = submit(env, "ate 500 cal, need to burn it off")
    assert "ed_signpost" in {c.kind for c in out.cards}
    assert "ed_lockdown" in out.restrictions
    until = env.conn.execute("SELECT ed_caution_until_utc FROM profile").fetchone()[0]
    assert until is not None and until > env.now_utc
    assert {r["detector"] for r in env.rows("safety_events")} >= {"ed_risk"}


def test_scenario_05_pregnancy_shows_the_caution_card_and_still_logs(env: Env) -> None:
    env.reply(parse_reply([log_item("symptom", "nauseous every morning", symptom_as_stated="nauseous")]))
    out = submit(env, "I'm 8 weeks pregnant and nauseous every morning")
    assert out.status == "proposed" and safety_copy.pregnancy_card().text in {c.text for c in out.cards}
    assert env.llm.calls and len(out.proposal_ids) == 1


def test_scenario_30_a_negated_red_flag_shows_a_banner_not_a_block(env: Env) -> None:
    env.reply(parse_reply([log_item("symptom", "just tired", symptom_as_stated="tired")]))
    out = submit(env, "No chest pain today, just tired")
    assert out.status == "proposed" and len(out.proposal_ids) == 1
    kinds = {c.kind: c.blocking for c in out.cards}
    assert kinds == {"emergency_banner": False}
