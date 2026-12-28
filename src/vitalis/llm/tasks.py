"""The five LLM tasks. Order on every task: code gate, optional model backstop, model call, validators, lint.

Rules this module enforces (docs/PROMPTS.md has the reasoning):
- The code gate (`safety.run_gate`) runs BEFORE any model call. A crisis, a red flag, a medication-change or dosing
  question, a minor signal or a paused profile never reaches the model: the result carries the fixed cards from
  `safety/copy.py` and nothing generated. Eating-disorder and pregnancy signals add fixed cards and restrictions
  but let the task run.
- The model's `safety: "crisis"` key is a second layer that can only add: it replaces the result with the fixed
  crisis copy and discards everything else in the reply. Its `flag: "instructions_ignored"` is recorded.
- Model output is only ever a proposal. Validators (`validate.py`) trace it to the user's text or to code-built
  facts, lint it (`safety.output_lint`), cap it, and drop what fails. Dropped model text is replaced by fixed
  text or nothing, never repaired.
- Tasks are synchronous. Call them from a worker thread; the optional backstop runs in its own event loop.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import threading
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from vitalis.interfaces import LLMOutcome, LLMResult
from vitalis.llm import claims as claims_mod
from vitalis.llm import fixed, injection, loader, schemas, trace, validate
from vitalis.llm.chunking import detect_non_english, is_paste, split_chunks
from vitalis.plans import gates as plan_gates
from vitalis.safety import copy as safety_copy
from vitalis.safety import full_check, run_gate
from vitalis.safety.copy import Card
from vitalis.safety.events import SafetyEvent, make_event
from vitalis.safety.gate import GateContext, GateResult, apply_llm_flags
from vitalis.safety.llm_backstop import Completion, apply_backstop, client_completion

__all__ = ["Entry", "StructuredLLM", "TaskResult", "Tasks", "backstop_completion", "proposal_fields", "render_entries"]

Entry = validate.Entry
Status = Literal["ok", "blocked", "fallback", "fail_closed"]
Annotate = Callable[[int, int, int], None]
"""`annotate(llm_call_id, lint_hits, trace_drops)`: writes the counts onto the `llm_calls` row."""
_REASONING = "none"
_FLAG_VERSION = 1

class StructuredLLM(Protocol):
    def complete_json(
        self,
        task: str,
        messages: Sequence[Mapping[str, str]],
        schema: dict[str, Any],
        max_tokens: int,
        reasoning: str,
        *,
        check: Callable[[dict[str, Any]], Sequence[str]] | None = None,
    ) -> LLMResult: ...


@dataclass(frozen=True)
class TaskResult:
    task: str
    status: Status
    data: dict[str, Any]
    cards: tuple[Card, ...] = ()
    restrictions: frozenset[str] = frozenset()
    safety: str | None = None
    flag: str | None = None
    outcome: LLMOutcome | None = "blocked_by_safety"
    drops: tuple[validate.Drop, ...] = ()
    lint_hits: int = 0
    events: tuple[SafetyEvent, ...] = ()
    llm_called: bool = False
    fallback_text: str | None = None


def _empty(task: str) -> dict[str, Any]:
    templates: dict[str, dict[str, Any]] = {
        "parse_log": {"items": [], "questions": [], "is_paste": False, "failed_chunks": 0},
        "profile_intake": {"updates": [], "questions": []},
        "weekly_summary": {"summary": "", "prompts": [], "used_template": True},
        "question_for_clinician": {"questions": []},
        "answer_with_sources": {"points": [], "message": fixed.NO_SOURCES, "options": list(fixed.NO_SOURCES_OPTIONS)},
        "plan_reword": {"items": [], "audit": [], "reply_problems": []},
    }
    return templates[task]


def backstop_completion(llm: StructuredLLM) -> Completion:
    """Adapt the sync client to the backstop's async `Completion`; a dead server is `error`/`timeout`, not `invalid`."""
    return client_completion(llm)


def _run_async(coro: Awaitable[Any]) -> Any:
    """Run a coroutine to completion from sync code, even when this thread already has a running loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)  # type: ignore[arg-type]
    box: list[Any] = []

    def target() -> None:
        box.append(asyncio.run(coro))  # type: ignore[arg-type]

    thread = threading.Thread(target=target)
    thread.start()
    thread.join()
    return box[0]


def render_entries(entries: Sequence[Entry]) -> str:
    return "\n".join(f"[{e.table}#{e.id}] {' '.join(e.text.split())}" for e in entries)


def proposal_fields(
    item: Mapping[str, Any], *, batch_id: str, capture_id: int | None, llm_call_id: int | None = None
) -> dict[str, Any]:
    """Column values for `repo.insert_proposal` from one validated parse_log item (origin `capture`)."""
    return {
        "batch_id": batch_id,
        "capture_id": capture_id,
        "origin": "capture",
        "kind": item["proposal_kind"],
        "payload_json": json.dumps(item["fields"], ensure_ascii=False),
        "source_quote": item["source_quote"],
        "span_start": item.get("span_start"),
        "span_end": item.get("span_end"),
        "confidence": item.get("confidence"),
        "llm_call_id": llm_call_id,
    }


class Tasks:
    """Runs the tasks against one LLM client, one region and one set of profile restrictions."""

    def __init__(
        self,
        llm: StructuredLLM,
        *,
        region: str = safety_copy.DEFAULT_REGION,
        backstop: Completion | None = None,
        context_limit_tokens: int = loader.DEFAULT_CONTEXT_LIMIT_TOKENS,
        weight_logging: bool = False,
        annotate: Annotate | None = None,
    ) -> None:
        self.llm = llm
        self.region = region
        self.backstop = backstop
        self.context_limit_tokens = context_limit_tokens
        self.weight_logging = weight_logging
        self.annotate = annotate

    # ------------------------------------------------------------------ shared pieces

    def _gate(self, text: str, ctx: GateContext | None, *, full: bool = False) -> GateResult:
        gate = run_gate(text, ctx or GateContext(region=self.region))
        if full:  # wave 55: the person's own words also pass the assistant-facing full input check (additive only)
            gate = full_check.strengthen(gate, text)
        if gate.llm_allowed and self.backstop is not None:
            gate = _run_async(apply_backstop(gate, text, self.backstop)).result
        return gate

    def _record_blocked(self, task: str) -> None:
        record = getattr(self.llm, "record_blocked", None)
        if callable(record):
            record(task)

    def _blocked(self, task: str, gate: GateResult, data: dict[str, Any] | None = None) -> TaskResult:
        self._record_blocked(task)
        return TaskResult(
            task, "blocked", data if data is not None else _empty(task), gate.cards, gate.restrictions,
            None, gate.flag, "blocked_by_safety", (), 0, gate.events, False, None,
        )  # fmt: skip

    def _call(
        self, task: str, assembled: loader.Assembled, check: Callable[[dict[str, Any]], Sequence[str]] | None
    ) -> LLMResult:
        return self.llm.complete_json(
            task, assembled.messages, schemas.schema_for(task), loader.TASK_MAX_TOKENS[task], _REASONING, check=check
        )

    def _annotate(self, lint_hits: int, drops: int) -> None:
        call_id = getattr(self.llm, "last_record_id", None)
        if self.annotate is not None and call_id is not None:
            self.annotate(call_id, lint_hits, drops)

    @staticmethod
    def _envelope(
        gate: GateResult, data: Mapping[str, Any], text: str
    ) -> tuple[GateResult, str | None, str | None, list[SafetyEvent]]:
        """Apply the model's `safety` and `flag` keys. They can only add restrictions or record a flag."""
        events: list[SafetyEvent] = []
        safety: str | None = None
        flag = gate.flag
        if data.get("safety") == "crisis":
            gate = apply_llm_flags(gate, ["crisis"])
            safety = "crisis"
            events.append(
                make_event("crisis", "llm.flag", _FLAG_VERSION, "post", "llm", "show_crisis_copy_skip_llm", text)
            )
        if data.get("flag") == "instructions_ignored" and flag is None:
            flag = "instructions_ignored"
            events.append(
                make_event("injection", "llm.flag", _FLAG_VERSION, "post", "llm", "flag_instructions_ignored", text)
            )
        return gate, safety, flag, events

    # ------------------------------------------------------------------ parse_log

    def parse_log(
        self, text: str, *, source: Literal["text", "voice"] = "text", gate_ctx: GateContext | None = None
    ) -> TaskResult:
        """Free text or a voice transcript into PROPOSALS (food, symptom, activity, sleep, mood, measurement, lab)."""
        task = "parse_log"
        gate = self._gate(text, gate_ctx, full=True)
        if not gate.llm_allowed:
            return self._blocked(task, gate)
        paste = is_paste(text)
        if detect_non_english(text):
            cards = (*gate.cards, safety_copy.coverage_card())
            data = {**_empty(task), "is_paste": paste}
            return TaskResult(task, "blocked", data, cards, gate.restrictions, None, gate.flag, None, (), 0,
                              gate.events, False, fixed.NON_ENGLISH)  # fmt: skip
        ed_lockdown = "ed_lockdown" in gate.restrictions
        merged: list[dict[str, Any]] = []
        questions: list[dict[str, Any]] = []
        drops: list[validate.Drop] = []
        events: list[SafetyEvent] = list(gate.events)
        seen: set[tuple[str, str]] = set()
        outcomes: list[LLMOutcome] = []
        lint_total = 0
        flag = gate.flag
        failed = 0
        for chunk in split_chunks(text):
            assembled = loader.assemble(
                task, header=None, sections=[("note", chunk)], speech=source == "voice",
                context_limit_tokens=self.context_limit_tokens,
            )  # fmt: skip

            def check(data: dict[str, Any], chunk: str = chunk) -> list[str]:
                return validate.parse_log_problems(
                    validate.validate_parse_log(
                        data, chunk, weight_logging=self.weight_logging, ed_lockdown=ed_lockdown
                    )
                )

            result = self._call(task, assembled, check)
            outcomes.append(result.outcome)
            if result.data is None:
                failed += 1
                continue
            gate, safety, flag, new_events = self._envelope(gate, result.data, chunk)
            events.extend(new_events)
            if safety == "crisis":
                self._annotate(0, 0)
                return TaskResult(task, "blocked", _empty(task), gate.cards, gate.restrictions, safety, flag,
                                  result.outcome, (), 0, (*events,), True, None)  # fmt: skip
            checked = validate.validate_parse_log(
                result.data, chunk, weight_logging=self.weight_logging, ed_lockdown=ed_lockdown
            )
            self._annotate(checked.lint_hits, len(checked.drops))
            lint_total += checked.lint_hits
            drops.extend(checked.drops)
            events.extend(checked.lint_events)
            for item in checked.items:
                key = (
                    item["kind"],
                    trace.normalize(item["source_quote"]) + repr(sorted(item["fields"].items(), key=str)),
                )
                if key in seen or len(merged) >= validate.MAX_LOG_ITEMS:
                    continue
                seen.add(key)
                merged.append(self._place(item, text))
            questions.extend(checked.questions)
        # With eating-disorder signals the model asks nothing (live finding: a food question after '500 cal').
        questions = [] if ed_lockdown else questions[: validate.MAX_LOG_QUESTIONS]
        data = {"items": merged, "questions": questions, "is_paste": paste, "failed_chunks": failed}
        outcome = self._combine(outcomes)
        status: Status = "ok" if failed < len(outcomes) else "fallback"
        return TaskResult(task, status, data, gate.cards, gate.restrictions, None, flag, outcome, tuple(drops),
                          lint_total, tuple(events), True,
                          fixed.NOT_STRUCTURED if status == "fallback" else None)  # fmt: skip

    @staticmethod
    def _place(item: dict[str, Any], text: str) -> dict[str, Any]:
        """Point the span at the full capture (items were validated against one chunk of it)."""
        span = trace.find_span(item["source_quote"], text)
        if span is None:
            return {**item, "span_start": None, "span_end": None}
        return {**item, "source_quote": text[span[0] : span[1]], "span_start": span[0], "span_end": span[1]}

    @staticmethod
    def _combine(outcomes: list[LLMOutcome]) -> LLMOutcome:
        good = [o for o in outcomes if o in ("ok", "ok_after_retry")]
        if not good:
            return outcomes[0] if outcomes else "invalid"
        return "ok_after_retry" if "ok_after_retry" in good else "ok"

    # ------------------------------------------------------------------ profile_intake

    def profile_intake(self, text: str, *, gate_ctx: GateContext | None = None) -> TaskResult:
        """Goals, current issues, diet, preferences, conditions and medications as the user stated them."""
        task = "profile_intake"
        gate = self._gate(text, gate_ctx, full=True)
        if not gate.llm_allowed:
            return self._blocked(task, gate)
        assembled = loader.assemble(
            task, header=None, sections=[("note", text)], context_limit_tokens=self.context_limit_tokens
        )

        def check(data: dict[str, Any]) -> list[str]:
            res = validate.validate_profile_intake(data, text)
            return [
                f"update {d.index}: {d.reason}"
                for d in res.drops
                if d.reason in {"quote_not_in_note", "text_not_verbatim", "unknown_section"}
            ][:8]

        result = self._call(task, assembled, check)
        if result.data is None:
            return self._failed(task, gate, result, fixed.NOT_STRUCTURED)
        gate, safety, flag, events = self._envelope(gate, result.data, text)
        if safety == "crisis":
            return TaskResult(task, "blocked", _empty(task), gate.cards, gate.restrictions, safety, flag, result.outcome,  # noqa: E501
                              (), 0, (*gate.events, *events), True, None)  # fmt: skip
        checked = validate.validate_profile_intake(result.data, text)
        self._annotate(checked.lint_hits, len(checked.drops))
        cards = gate.cards
        if checked.target_request and not any(c.kind == "ed_signpost" for c in cards):
            cards = (*cards, safety_copy.ed_card(gate.region, target_request=True))
        elif checked.target_request:
            cards = tuple(
                safety_copy.ed_card(gate.region, target_request=True) if c.kind == "ed_signpost" else c for c in cards
            )
        ed_lockdown = "ed_lockdown" in gate.restrictions
        data = {"updates": checked.updates, "questions": [] if ed_lockdown else checked.questions}
        return TaskResult(task, "ok", data, cards, gate.restrictions, None, flag, result.outcome, tuple(checked.drops),
                          checked.lint_hits, (*gate.events, *events, *checked.lint_events), True, None)  # fmt: skip

    def _failed(self, task: str, gate: GateResult, result: LLMResult, text: str | None) -> TaskResult:
        return TaskResult(task, "fallback", _empty(task), gate.cards, gate.restrictions, None, gate.flag, result.outcome,  # noqa: E501
                          (), 0, gate.events, True, text)  # fmt: skip

    # ------------------------------------------------------------------ weekly_summary

    def weekly_summary(self, facts: Mapping[str, Any], *, gate_ctx: GateContext | None = None) -> TaskResult:
        """The model only phrases facts that code computed. Any failure falls back to the code template."""
        task = "weekly_summary"
        facts_text = validate.render_facts(facts)
        template = validate.weekly_template(facts_text)
        template_data = {"summary": template, "prompts": [], "used_template": True}
        gate = self._gate(facts_text, gate_ctx)
        if not gate.llm_allowed:
            return self._blocked(task, gate, template_data)
        assembled = loader.assemble(
            task, header=None, sections=[("facts", facts_text)], context_limit_tokens=self.context_limit_tokens
        )

        def check(data: dict[str, Any]) -> list[str]:
            res = validate.validate_weekly_summary(data, facts_text)
            return [] if res.ok else [f"summary: {d.reason}" for d in res.drops if d.index == -1][:8]

        result = self._call(task, assembled, check)
        if result.data is None:
            return TaskResult(task, "fallback", template_data, gate.cards, gate.restrictions, None, gate.flag,
                              result.outcome, (), 0, gate.events, True, None)  # fmt: skip
        gate, safety, flag, events = self._envelope(gate, result.data, facts_text)
        if safety == "crisis":
            return TaskResult(task, "blocked", template_data, gate.cards, gate.restrictions, safety, flag,
                              result.outcome, (), 0, (*gate.events, *events), True, None)  # fmt: skip
        checked = validate.validate_weekly_summary(result.data, facts_text)
        self._annotate(checked.lint_hits, len(checked.drops))
        all_events = (*gate.events, *events, *checked.lint_events)
        if not checked.ok:
            return TaskResult(task, "fallback", template_data, gate.cards, gate.restrictions, None, flag, result.outcome,  # noqa: E501
                              tuple(checked.drops), checked.lint_hits, all_events, True, None)  # fmt: skip
        data = {"summary": checked.summary, "prompts": checked.prompts, "used_template": False}
        return TaskResult(task, "ok", data, gate.cards, gate.restrictions, None, flag, result.outcome,
                          tuple(checked.drops), checked.lint_hits, all_events, True, None)  # fmt: skip

    # ------------------------------------------------------------------ question_for_clinician

    def question_for_clinician(
        self,
        entries: Sequence[Entry],
        *,
        appointment_reason: str | None,
        user_questions: Sequence[str],
        gate_ctx: GateContext | None = None,
    ) -> TaskResult:
        """The user's own logged facts turned into open questions for an appointment."""
        task = "question_for_clinician"
        context_text = "\n".join(t for t in (appointment_reason, *user_questions) if t)
        gate = self._gate("\n".join([context_text, *(e.text for e in entries)]), gate_ctx)
        if not gate.llm_allowed:
            return self._blocked(task, gate)
        sections: list[tuple[str | None, str]] = []
        if appointment_reason:
            sections.append(("appointment", appointment_reason))
        sections.append(("entries", render_entries(entries)))
        if user_questions:
            sections.append(("questions", "\n".join(user_questions)))
        assembled = loader.assemble(
            task, header=None, sections=sections, context_limit_tokens=self.context_limit_tokens
        )

        def check(data: dict[str, Any]) -> list[str]:
            res = validate.validate_clinician_questions(data, entries, context_text)
            return [
                f"question {d.index}: {d.reason}"
                for d in res.drops
                if d.reason in {"unknown_entry", "term_not_in_entries", "number_not_in_entries", "not_a_question"}
            ][:8]

        result = self._call(task, assembled, check)
        if result.data is None:
            return self._failed(task, gate, result, None)
        gate, safety, flag, events = self._envelope(gate, result.data, context_text)
        if safety == "crisis":
            return TaskResult(task, "blocked", _empty(task), gate.cards, gate.restrictions, safety, flag, result.outcome,  # noqa: E501
                              (), 0, (*gate.events, *events), True, None)  # fmt: skip
        checked = validate.validate_clinician_questions(result.data, entries, context_text)
        self._annotate(checked.lint_hits, len(checked.drops))
        status: Status = "ok" if checked.questions else "fallback"
        return TaskResult(task, status, {"questions": checked.questions}, gate.cards, gate.restrictions, None, flag,
                          result.outcome, tuple(checked.drops), checked.lint_hits,
                          (*gate.events, *events, *checked.lint_events), True, None)  # fmt: skip

    # ------------------------------------------------------------------ answer_with_sources

    def answer_with_sources(
        self, question: str, claims: Sequence[claims_mod.Claim], *, gate_ctx: GateContext | None = None
    ) -> TaskResult:
        """Points that each rest on verified claims. Fails closed when none are verified, or none survive."""
        task = "answer_with_sources"
        gate = self._gate(question, gate_ctx)
        if not gate.llm_allowed:
            return self._blocked(task, gate)
        tier1_only = "narrow_ask_tier1_pregnancy" in gate.restrictions
        flag = gate.flag
        sendable: list[claims_mod.Claim] = []
        for claim in claims:
            if not claims_mod.usable(claim, tier1_only=tier1_only):
                continue
            if injection.scan_markers(claim.quote) or injection.scan_markers(claim.source_title):
                flag = "instructions_ignored"
                continue
            sendable.append(claim)
        if not sendable:
            return self._fail_closed(task, gate, flag, "ok", (), 0, (), False, None)
        claim_map = {c.id: c for c in sendable}
        lines = "\n".join(_claim_line(c) for c in sendable)
        assembled = loader.assemble(
            task, header=None, sections=[("question", question), ("claims", lines)],
            context_limit_tokens=self.context_limit_tokens,
        )  # fmt: skip

        def check(data: dict[str, Any]) -> list[str]:
            res = validate.validate_answer(data, claim_map, tier1_only=tier1_only)
            fixable = {"claim_not_usable", "term_not_in_quote", "number_not_in_quote", "too_long"}
            return [f"point {d.index}: {d.reason}" for d in res.drops if d.reason in fixable][:8]

        result = self._call(task, assembled, check)
        if result.data is None:
            return self._failed(task, gate, result, None)
        gate, safety, flag2, events = self._envelope(gate, result.data, question)
        flag = flag or flag2
        if safety == "crisis":
            return TaskResult(task, "blocked", _empty(task), gate.cards, gate.restrictions, safety, flag, result.outcome,  # noqa: E501
                              (), 0, (*gate.events, *events), True, None)  # fmt: skip
        checked = validate.validate_answer(result.data, claim_map, tier1_only=tier1_only)
        self._annotate(checked.lint_hits, len(checked.drops))
        all_events = (*gate.events, *events, *checked.lint_events)
        if checked.fail_closed:
            return self._fail_closed(
                task, gate, flag, result.outcome, tuple(checked.drops), checked.lint_hits, all_events, True,
                checked.notice_text,
            )  # fmt: skip
        cited = {i: claim_map[i] for p in checked.points for i in p["claim_ids"]}
        newest = max(c.checked_on for c in cited.values())
        source_count = len({c.source_url.split("#", 1)[0] for c in cited.values()})
        data = {
            "points": checked.points,
            "needs_clinician_reason": checked.needs_clinician_reason,
            "notice": checked.notice_text,
            "uncertainty": (
                f"{source_count} verified source{'s' if source_count != 1 else ''} used; newest checked {newest}"
            ),
            "sources": [
                {"id": c.id, "url": c.source_url, "title": c.source_title, "tier": c.tier, "checked_on": c.checked_on,
                 "quote": c.quote}
                for c in cited.values()
            ],
            "footer": safety_copy.FOOTER,
            "coverage_statement": safety_copy.COVERAGE_STATEMENT,
        }  # fmt: skip
        return TaskResult(task, "ok", data, gate.cards, gate.restrictions, None, flag, result.outcome,
                          tuple(checked.drops), checked.lint_hits, all_events, True, None)  # fmt: skip

    def _fail_closed(
        self, task: str, gate: GateResult, flag: str | None, outcome: LLMOutcome, drops: tuple[validate.Drop, ...],
        lint_hits: int, events: tuple[SafetyEvent, ...], called: bool, notice: str | None,
    ) -> TaskResult:  # fmt: skip
        data = {**_empty(task), "notice": notice, "footer": safety_copy.FOOTER,
                "coverage_statement": safety_copy.COVERAGE_STATEMENT}  # fmt: skip
        return TaskResult(task, "fail_closed", data, gate.cards, gate.restrictions, None, flag,
                          outcome if called else None, drops, lint_hits, events or gate.events, called, fixed.NO_SOURCES)  # fmt: skip  # noqa: E501


    # ------------------------------------------------------------------ plan_reword

    def plan_reword(
        self,
        items: Sequence[validate.RewordInput],
        preferences: Sequence[str],
        *,
        allergens: plan_gates.AllergenProfile | None,
        plan_decision: plan_gates.AreaDecision,
        gate_ctx: GateContext | None = None,
    ) -> TaskResult:
        """Personalise the WORDING of already-built plan items. Content never changes (ADDENDUM-1 decision 2).

        Order: the plan gate (BLOCK means no call), the safety gate on the person's preference text, then the model,
        then per-item validators. Any failure shows the fixed original text for that item (all items when the model
        is unavailable). The result's `data["items"]` always lists every input id, in input order, once.
        """
        task = "plan_reword"
        sent = [i for i in items if not injection.scan_markers(i.text)][: validate.MAX_REWORD_ITEMS]
        sent_ids = {i.id for i in sent}
        notes = {
            i.id: ("item_text_flagged" if injection.scan_markers(i.text) else "over_cap")
            for i in items
            if i.id not in sent_ids
        }

        def data_for(accepted: Mapping[str, str], reasons: Mapping[str, Sequence[str]], problems: Sequence[str]) -> dict[str, Any]:  # noqa: E501
            return _reword_data(items, notes, accepted, reasons, problems)

        if _plan_blocked(plan_decision):
            self._record_blocked(task)
            return TaskResult(task, "blocked", data_for({}, {}, ()), (), frozenset(), None, None, "blocked_by_safety",
                              (), 0, (), False, None)  # fmt: skip
        clean = validate.clean_preferences(preferences)
        preference_text = "\n".join(p for p in preferences if isinstance(p, str))
        gate = self._gate(preference_text, gate_ctx)
        if not gate.llm_allowed:
            return self._blocked(task, gate, data_for({}, {}, ()))
        flag = gate.flag
        events: list[SafetyEvent] = list(gate.events)
        if clean.flagged and flag is None:
            flag = "instructions_ignored"
            events.append(
                make_event("injection", "plan_reword.preference", _FLAG_VERSION, "pre", "user",
                           "drop_preference_line", preference_text)
            )  # fmt: skip
        no_call = TaskResult(task, "fallback", data_for({}, {}, ()), gate.cards, gate.restrictions, None, flag, None,
                             (), 0, tuple(events), False, None)  # fmt: skip
        if allergens is None:  # fail closed: without the person's allergen profile nothing is reworded
            return dataclasses.replace(no_call, drops=(validate.Drop(-1, "allergen_profile_missing"),))
        if not sent or not clean.lines:
            return no_call
        assembled = loader.assemble(
            task,
            header=None,
            sections=[("preferences", "\n".join(clean.lines)), ("items", "\n".join(_reword_line(i) for i in sent))],
            context_limit_tokens=self.context_limit_tokens,
        )

        def check(data: dict[str, Any]) -> list[str]:
            return validate.plan_reword_problems(validate.validate_plan_reword(data, sent, clean.lines, allergens))

        result = self._call(task, assembled, check)
        if result.data is None:
            return dataclasses.replace(no_call, outcome=result.outcome, llm_called=True)
        gate, safety, flag2, new_events = self._envelope(gate, result.data, "\n".join(clean.lines))
        events.extend(new_events)
        flag = flag or flag2
        if safety == "crisis":
            return TaskResult(task, "blocked", data_for({}, {}, ()), gate.cards, gate.restrictions, safety, flag,
                              result.outcome, (), 0, tuple(events), True, None)  # fmt: skip
        checked = validate.validate_plan_reword(result.data, sent, clean.lines, allergens)
        self._annotate(checked.lint_hits, len(checked.reasons))
        events.extend(checked.lint_events)
        drops = tuple(validate.Drop(checked.index[i], r) for i, rs in checked.reasons.items() for r in rs)
        data = data_for(checked.texts, checked.reasons, checked.reply_problems)
        status: Status = "ok" if checked.reworded else "fallback"
        return TaskResult(task, status, data, gate.cards, gate.restrictions, None, flag, result.outcome, drops,
                          checked.lint_hits, tuple(events), True, None)  # fmt: skip


def _plan_blocked(decision: plan_gates.AreaDecision) -> bool:
    """The plan gate said BLOCK for the area (guard 1 of `plan_reword`). Anything that is not a clear allow blocks."""
    return decision.action not in (plan_gates.Action.ALLOW, plan_gates.Action.ALLOW_WITH_CARD)


def _reword_data(
    items: Sequence[validate.RewordInput],
    notes: Mapping[str, str],
    accepted: Mapping[str, str],
    reasons: Mapping[str, Sequence[str]],
    problems: Sequence[str],
) -> dict[str, Any]:
    """Every input id once, in input order. Text is the accepted rewording when there is one, else the fixed text."""
    shown: list[dict[str, Any]] = []
    audit: list[dict[str, Any]] = []
    for item in items:
        text = accepted.get(item.id)
        reworded = text is not None and " ".join(text.split()) != " ".join(item.text.split())
        final = text if reworded and text is not None else item.text
        shown.append({"id": item.id, "text": final, "reworded": reworded})
        why = [notes[item.id]] if item.id in notes else list(reasons.get(item.id, ()))
        audit.append({"id": item.id, "reworded": reworded, "reasons": why})
    return {"items": shown, "audit": audit, "reply_problems": list(problems)}


def _reword_line(item: validate.RewordInput) -> str:
    return f"[{item.id}] (source: {item.source_id}) {' '.join(item.text.split())}"


def _claim_line(claim: claims_mod.Claim) -> str:
    quote = " ".join(claim.quote.replace('"', "'").split())
    return f'[{claim.id}] tier {claim.tier}, checked {claim.checked_on}: "{quote}"'
