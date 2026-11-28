"""Optional personalised wording for an already-built plan (ADDENDUM-1 section 12, phase H17).

`reword_plan` takes a plan built by code (nutrition, activity, sleep, or the daily view) and returns THE SAME PLAN with
the `text` of plan items possibly reworded, plus an audit of which items changed. Nothing else on the plan can change:
not the item set, the order, the sources, the examples, the cards, the notes, the proposal or the status. The model
task (`Tasks.plan_reword`) and its validators decide the wording; any failure keeps the fixed text.

Gate order, nothing earlier may be skipped:
1. A plan that is not `ok` (blocked, refused, card-only, paused) is returned untouched. Items that are read-only
   ("topics to discuss with your clinician") and daily logging prompts are fixed copy and are never sent.
2. The plan gate result for the area must not be BLOCK (a missing area counts as BLOCK). Then the task runs the safety
   gate on the person's preference text. Either one firing means the model is never called.
3. The allergen profile is required; without it nothing is reworded.
Cards, notes, messages and status lines are never sent to the model.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Generic, TypeVar, cast

from vitalis.llm.tasks import TaskResult, Tasks
from vitalis.llm.validate import RewordInput
from vitalis.plans.activity import ActivityPlan
from vitalis.plans.daily import DailyView
from vitalis.plans.gates import Action, AllergenProfile, AreaDecision, GateResult
from vitalis.plans.nutrition import NutritionPlan
from vitalis.plans.sleep import SleepPlan
from vitalis.safety.copy import Card
from vitalis.safety.gate import GateContext

__all__ = ["ItemAudit", "RewordAudit", "RewordResult", "reword_plan"]

PlanT = TypeVar("PlanT", NutritionPlan, ActivityPlan, SleepPlan, DailyView)


@dataclass(frozen=True)
class ItemAudit:
    item_id: str
    reworded: bool
    reasons: tuple[str, ...] = ()
    """Reason ids only (never text). Empty for a reworded item, or for one that was never sent."""


@dataclass(frozen=True)
class RewordAudit:
    area: str
    status: str
    """`ok` (at least one item reworded), `fallback` (nothing changed), `blocked` (gate) or `skipped` (not sent)."""
    llm_called: bool
    items: tuple[ItemAudit, ...] = ()
    cards: tuple[Card, ...] = ()
    """Fixed safety cards when the safety gate fired on the preference text."""
    flag: str | None = None
    outcome: str | None = None
    skipped: tuple[str, ...] = ()
    """Ids that were never sent (read-only, logging prompts, area not allowed) and so keep their fixed text."""


@dataclass(frozen=True)
class RewordResult(Generic[PlanT]):
    plan: PlanT
    audit: RewordAudit


@dataclass(frozen=True)
class _Slot:
    index: int
    id: str
    text: str
    source_id: str


def _decision(gate: GateResult, area: str) -> AreaDecision:
    """The gate's decision for the area. A missing area is BLOCK: no silent ALLOW."""
    found = gate.areas.get(area) if isinstance(gate, GateResult) else None
    return found if found is not None else AreaDecision(area, Action.BLOCK, reasons=("area_missing",))


def _area_and_slots(plan: Any, gate: GateResult) -> tuple[str, list[_Slot], list[str]]:
    """(gate area, items that may be sent, ids that keep their fixed text)."""
    slots: list[_Slot] = []
    kept: list[str] = []
    if isinstance(plan, NutritionPlan):
        for n, nut in enumerate(plan.items):
            if nut.read_only:
                kept.append(nut.rule_id)
            else:
                slots.append(_Slot(n, nut.rule_id, nut.text, nut.source.source_id))
        return "nutrition", slots, kept
    if isinstance(plan, ActivityPlan):
        for n, act in enumerate(plan.items):
            if act.read_only:
                kept.append(act.rule_id)
            else:
                slots.append(_Slot(n, act.rule_id, act.text, act.source.source_id))
        return "activity", slots, kept
    if isinstance(plan, SleepPlan):
        slots = [_Slot(n, s.rule_id, s.text, s.source.source_id) for n, s in enumerate(plan.items)]
        return "sleep", slots, kept
    if isinstance(plan, DailyView):
        for n, action in enumerate(plan.actions):
            allowed = action.kind == "plan_item" and _area_open(gate, action.area)
            if allowed:
                slots.append(_Slot(n, action.action_id, action.text, action.source_id))
            else:
                kept.append(action.action_id)
        return "daily_actions", slots, kept
    raise TypeError(f"cannot reword a {type(plan).__name__}")


def _area_open(gate: GateResult, area: str) -> bool:
    """A daily action is sent only when its own area is clearly allowed and not clinician-first."""
    decision = _decision(gate, area)
    return decision.action in (Action.ALLOW, Action.ALLOW_WITH_CARD) and not decision.clinician_first


def _apply(plan: Any, texts: dict[int, str]) -> Any:
    """The same plan with only the chosen items' `text` replaced."""
    if not texts:
        return plan
    field = "actions" if isinstance(plan, DailyView) else "items"
    old = tuple(getattr(plan, field))
    new = tuple(dataclasses.replace(item, text=texts[n]) if n in texts else item for n, item in enumerate(old))
    return dataclasses.replace(plan, **{field: new})


def _untouched(plan: PlanT, area: str, status: str, kept: Sequence[str] = ()) -> RewordResult[PlanT]:
    return RewordResult(plan, RewordAudit(area, status, False, skipped=tuple(kept)))


def reword_plan(
    plan: PlanT,
    *,
    tasks: Tasks,
    gate: GateResult,
    preferences: Sequence[str],
    allergens: AllergenProfile | None,
    gate_ctx: GateContext | None = None,
) -> RewordResult[PlanT]:
    """The same plan with personalised wording where the validators allowed it, and an audit of what changed."""
    area, slots, kept = _area_and_slots(plan, gate)
    status = getattr(plan, "status", "")
    if status != "ok" and not (isinstance(plan, ActivityPlan) and status == "card_first"):
        return _untouched(plan, area, "skipped")
    decision = _decision(gate, area)
    if not slots:
        return _untouched(plan, area, "skipped", kept)
    items = [RewordInput(s.id, s.text, s.source_id) for s in slots]
    result: TaskResult = tasks.plan_reword(
        items, preferences, allergens=allergens, plan_decision=decision, gate_ctx=gate_ctx
    )
    audit_items = tuple(
        ItemAudit(str(a["id"]), bool(a["reworded"]), tuple(a["reasons"])) for a in result.data.get("audit", [])
    )
    audit = RewordAudit(
        area, result.status, result.llm_called, audit_items, result.cards, result.flag, result.outcome, tuple(kept)
    )
    shown = {i["id"]: i for i in result.data.get("items", [])}
    texts = {s.index: str(shown[s.id]["text"]) for s in slots if s.id in shown and shown[s.id]["reworded"]}
    new_plan = cast(PlanT, _apply(plan, texts))
    if not _same_items(plan, new_plan):  # defence in depth: the item set can never change
        return RewordResult(plan, dataclasses.replace(audit, status="fallback", items=()))
    return RewordResult(new_plan, audit)


def _same_items(before: Any, after: Any) -> bool:
    field = "actions" if isinstance(before, DailyView) else "items"
    old, new = getattr(before, field), getattr(after, field)
    key = "action_id" if isinstance(before, DailyView) else "rule_id"
    return len(old) == len(new) and all(getattr(a, key) == getattr(b, key) for a, b in zip(old, new, strict=True))
