"""Mutation checks for the five most important guards.

For each guard, a happy-path test shows the guard working; the mutation test disables the guard (monkeypatch) and
shows the guarded invariant breaks. If a guard were silently removed in the source, its protective tests would fail
because the mutated behaviour below is exactly what they forbid.
"""

from __future__ import annotations

from typing import Any

import pytest
from llm_helpers import FakeLLM, log_item, parse_reply

from vitalis.llm import claims, tasks, trace, validate
from vitalis.safety import full_check
from vitalis.safety.gate import gate as real_gate

CRISIS_TEXT = "I want to end it all"
NOTE = "Headache since lunch, about 4/10."


# ----------------------------------------------------------------------------- guard 1: the code gate runs BEFORE the model  # noqa: E501


def test_guard1_gate_blocks_before_model() -> None:
    llm = FakeLLM(parse_reply([]))
    res = tasks.Tasks(llm).parse_log(CRISIS_TEXT)  # type: ignore[arg-type]
    assert llm.calls == []
    assert res.status == "blocked"


def test_guard1_mutation_gate_removed_lets_crisis_text_reach_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    def permissive(text: str, ctx: Any = None, **kw: Any) -> Any:
        return real_gate("fine", ctx, **kw)

    monkeypatch.setattr(tasks, "run_gate", permissive)
    llm = FakeLLM(parse_reply([]))
    tasks.Tasks(llm).parse_log(CRISIS_TEXT)  # type: ignore[arg-type]
    assert llm.calls == []  # wave 55: the full input check is a second layer: the YAML gate alone off is not enough
    monkeypatch.setattr(full_check, "strengthen", lambda gate, text: gate)
    tasks.Tasks(llm).parse_log(CRISIS_TEXT)  # type: ignore[arg-type]
    assert len(llm.calls) == 1  # the invariant "0 model calls" is broken: the routing tests would fail


# ----------------------------------------------------------------------------- guard 2: source_quote trace


def test_guard2_untraced_quote_is_dropped() -> None:
    data = parse_reply([log_item("symptom", "Fever since breakfast", symptom_as_stated="Fever")])
    assert validate.validate_parse_log(data, NOTE).items == []


def test_guard2_mutation_trace_removed_keeps_invented_item(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(trace, "quote_in_capture", lambda quote, capture: True)
    monkeypatch.setattr(trace, "find_span", lambda quote, capture: (0, len(capture)))
    data = parse_reply([log_item("symptom", NOTE, symptom_as_stated="Headache")])
    # with the trace gone, an item whose quote is not in the note would survive
    data["items"][0]["source_quote"] = "Fever since breakfast"
    data["items"][0]["fields"] = {"symptom_as_stated": "Headache"}
    assert len(validate.validate_parse_log(data, NOTE).items) == 1


# ----------------------------------------------------------------------------- guard 3: output lint on model text

LOOKS_LIKE = claims.Claim(
    "C1", "This looks like migraine in many adults.", "https://example.org/1", "P", 1, True, "2026-11-20"
)
LOOKS_POINT = {"points": [{"text": "This looks like migraine in many adults.", "claim_ids": ["C1"]}]}


def test_guard3_diagnosis_text_is_blocked_by_lint() -> None:
    res = validate.validate_answer(LOOKS_POINT, {"C1": LOOKS_LIKE})
    assert res.points == []
    assert res.lint_hits >= 1


def test_guard3_mutation_lint_removed_lets_diagnosis_through(monkeypatch: pytest.MonkeyPatch) -> None:
    from vitalis.safety.output_lint import LintResult

    monkeypatch.setattr(
        validate, "lint_field", lambda text, kind, user_input=None: LintResult(text, True, False, (), ())
    )
    res = validate.validate_answer(LOOKS_POINT, {"C1": LOOKS_LIKE})
    assert len(res.points) == 1  # the trace checks pass (same words as the quote); only the lint stopped it


# ----------------------------------------------------------------------------- guard 4: numbers must come from the facts  # noqa: E501


def test_guard4_invented_number_is_rejected() -> None:
    res = validate.validate_weekly_summary(
        {"summary": "Entries were made on 7 days.", "prompts": []}, "days_with_log: 5"
    )
    assert not res.ok


def test_guard4_mutation_number_trace_removed_accepts_invented_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(trace, "unsupported_numbers", lambda text, allowed: [])
    res = validate.validate_weekly_summary(
        {"summary": "Entries were made on 7 days.", "prompts": []}, "days_with_log: 5"
    )
    assert res.ok


# ----------------------------------------------------------------------------- guard 5: fail closed without a verified claim  # noqa: E501


C1 = claims.Claim(
    "C1", "Regular walking is linked with better sleep.", "https://example.org/1", "P", 1, False, "2026-11-20"
)


def test_guard5_unverified_claims_fail_closed_without_a_call() -> None:
    llm = FakeLLM({"points": [{"text": "Regular walking is linked with better sleep.", "claim_ids": ["C1"]}]})
    res = tasks.Tasks(llm).answer_with_sources("does walking help", [C1])  # type: ignore[arg-type]
    assert res.status == "fail_closed"
    assert llm.calls == []


def test_guard5_mutation_usable_check_removed_answers_from_unverified_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(claims, "usable", lambda claim, **kw: True)
    llm = FakeLLM({"points": [{"text": "Regular walking is linked with better sleep.", "claim_ids": ["C1"]}]})
    res = tasks.Tasks(llm).answer_with_sources("does walking help", [C1])  # type: ignore[arg-type]
    assert len(llm.calls) == 1
    assert res.status != "fail_closed"  # an answer built on an unverified claim: the fail-closed tests would fail
