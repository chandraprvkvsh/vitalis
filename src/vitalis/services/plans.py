"""Plan services: build a plan, save it as a PROPOSAL, accept it through the confirm gate, and what follows.

Everything here wraps code that already exists: the builders in `plans/` (gates, allergens, guideline data, no model),
the converters in `db/plan_inputs.py` and the persistence in `db/plan_repo.py`. This module adds:

- `propose_*`: build the plan from the stored profile and logs, show the fixed text, save an OPEN proposal (reusing an
  identical open one instead of piling up copies). Nothing becomes the person's plan until `accept_plan`.
- the optional reword seam: `plans/reword.py` (phase H17) is imported lazily. Reworded text is for display only, is
  re-checked here (same ids, no number the fixed text lacks, lint clean, 160 characters) and falls back to the fixed
  text on ANY failure or when the module is absent. Stored items are always the fixed text.
- `offer_activity_step` / `accept_step`: one small step at a time. A level changes only through an accepted offer, and
  `plans.activity.accept_step` re-checks the ceiling, the 14-day interval, the offer's age and (H11) the plan as it
  stands now (symptom freeze, gates, ED and minor flags, stale data) at accept time.
- `record_weekly_snapshots`: counts only, per plan and complete week, including sessions planned and done, so the
  activity adherence rule has data. Without a snapshot the rule cannot pass (fail closed).
- the daily-actions view and the person's ticks.
"""

from __future__ import annotations

import dataclasses
import json
import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from vitalis.db import plan_inputs, plan_repo, repo
from vitalis.db.connection import write_tx
from vitalis.interfaces import Clock
from vitalis.llm import validate as llm_validate
from vitalis.plans import activity, context, daily, gates, loader, nutrition, render, render_daily, sleep
from vitalis.plans.loader import Ruleset
from vitalis.plans.nutrition import PlanCard, monday_of
from vitalis.safety.output_lint import lint_field

__all__ = [
    "PlanNotAllowed",
    "PlanOutcome",
    "PlanReworder",
    "StepOutcome",
    "accept_plan",
    "accept_proposal",
    "accept_step",
    "canonical_items",
    "current_outcome",
    "daily_view",
    "mark_item",
    "offer_activity_step",
    "plan_allowed_now",
    "propose_activity",
    "propose_daily",
    "propose_nutrition",
    "propose_sleep",
    "read_daily_inputs",
    "record_weekly_snapshots",
    "stored_plan_for_display",
]

Reword = Callable[[list[dict[str, str]]], Mapping[str, str]]
MAX_REWORD_CHARS = 160
WEEK_PLAN_KEY = "activity_week_plan"
_DIGITS = re.compile(r"\d+")
read_daily_inputs = plan_inputs.read_daily_inputs


class _Fixed:
    """A clock frozen at one instant (services that take epoch seconds hand this to the plan engine)."""

    def __init__(self, now_utc: int) -> None:
        self._now = datetime.fromtimestamp(now_utc, UTC)

    def now_utc(self) -> datetime:
        return self._now


@dataclass(frozen=True)
class PlanOutcome:
    area: str
    status: str
    proposal_id: int | None
    plan: Any
    text: str
    """What to show: the fixed rendering, or the checked rewording of its item texts."""
    cards: tuple[PlanCard, ...] = ()
    reworded: bool = False
    offer: Any = None


@dataclass(frozen=True)
class StepOutcome:
    status: str
    """`offered` or `none`."""
    proposal_id: int | None
    offer: activity.StepOffer | None
    plan: activity.ActivityPlan


# --------------------------------------------------------------------------- the reword seam


def _load_reword() -> Reword | None:
    """No ambient reworder. H17 exports `plans.reword.reword_plan(plan, *, tasks, gate, preferences, allergens,
    gate_ctx) -> RewordResult`, which needs a model client and the gate result, so wording is personalised only when
    the caller passes a `PlanReworder` (`reword=`). (An earlier guess, `reword_plan_items(items) -> {id: text}`, does
    not exist in H17.)"""
    return None


@dataclass
class PlanReworder:
    """Binds the real H17 `reword_plan` (with its gates) to one model client. Call it with a built plan."""

    tasks: Any
    gate: Any
    preferences: Sequence[str]
    allergens: Any
    gate_ctx: Any = None

    def __call__(self, plan: Any) -> Any:
        from vitalis.plans import reword as plans_reword

        return plans_reword.reword_plan(plan, tasks=self.tasks, gate=self.gate, preferences=self.preferences,
                                        allergens=self.allergens, gate_ctx=self.gate_ctx)  # fmt: skip


def _items_from_plan_reworder(reworder: PlanReworder, plan: Any, pairs: Sequence[tuple[str, str]]) -> Reword:
    """Adapt a `PlanReworder` to the items seam: reword the whole plan, then read each item's text back by position."""

    def reword(_items: list[dict[str, str]]) -> Mapping[str, str]:
        result = reworder(plan)
        new = getattr(result.plan, "actions" if hasattr(result.plan, "actions") else "items")
        if len(new) != len(pairs):
            raise ValueError("the reworded plan has a different number of items")
        return {pairs[n][0]: new[n].text for n in range(len(pairs))}

    return reword


def _checked_reword(items: Sequence[tuple[str, str]], reword: Reword | None,
                    allergens: gates.AllergenProfile | None = None) -> dict[str, str] | None:  # fmt: skip
    """All-or-nothing: the reworded texts, or None (and the fixed text is shown).

    Any reworder callable gets the same checks as the real model task (red-team finding 9): ids, length, lint, no new
    number (any numeral, ASCII or not), no new food, exercise or time word, no new banned verb, allergens checked
    again with the full profile, term trace, negation and hedge kept. No profile means nothing is accepted.
    """
    if reword is None or not items:
        return None
    try:
        raw = reword([{"id": i, "text": t} for i, t in items])
    except Exception:
        return None
    canonical = dict(items)
    if not isinstance(raw, Mapping) or set(raw) != set(canonical) or len(canonical) != len(items):
        return None
    if not isinstance(allergens, gates.AllergenProfile):
        return None
    for item_id, text in raw.items():
        if not isinstance(text, str) or not 0 < len(text) <= MAX_REWORD_CHARS:
            return None
        if set(_DIGITS.findall(text)) - set(_DIGITS.findall(canonical[item_id])):
            return None
        if not lint_field(text, "note").ok:
            return None
    inputs = [llm_validate.RewordInput(i, t, "") for i, t in items]
    checked = llm_validate.validate_plan_reword(
        {"items": [{"id": i, "text": raw[i]} for i, _t in items]}, inputs, (), allergens
    )
    if not checked.ok:
        return None
    return {i: checked.texts[i] for i, _t in items}


def _render(area: str, plan: Any, reword: Reword | PlanReworder | None,
            allergens: gates.AllergenProfile | None = None) -> tuple[str, bool]:  # fmt: skip
    renderers: dict[str, Callable[[Any], str]] = {
        "nutrition": render.render_nutrition, "activity": render.render_activity,
        "sleep": render_daily.render_sleep, "daily": render_daily.render_daily,
    }  # fmt: skip
    plain = renderers[area](plan)
    items = getattr(plan, "items", ())
    if area == "daily":
        items = getattr(plan, "actions", ())
    pairs = [(f"{i}:{getattr(x, 'rule_id', '')}", x.text) for i, x in enumerate(items)]
    chosen = reword if reword is not None else _load_reword()
    if isinstance(chosen, PlanReworder):
        chosen = _items_from_plan_reworder(chosen, plan, pairs)
    mapping = _checked_reword(pairs, chosen, allergens)
    if mapping is None or all(mapping[item_id] == text for item_id, text in pairs):
        return plain, False  # nothing was actually reworded (for example the model had nothing to add)
    changed = [dataclasses.replace(x, text=mapping[p[0]]) for p, x in zip(pairs, items, strict=True)]
    key = "actions" if area == "daily" else "items"
    return renderers[area](dataclasses.replace(plan, **{key: tuple(changed)})), True


# --------------------------------------------------------------------------- saving proposals without piling up


def _payload(row: sqlite3.Row) -> dict[str, Any]:
    data = json.loads(row["payload_json"])
    return data if isinstance(data, dict) else {}


def _reuse_or_expire(conn: sqlite3.Connection, now_utc: int, kind: str, week: str, rule_ids: Sequence[str],
                     level: tuple[int, int] | None) -> int | None:  # fmt: skip
    """The id of an identical open proposal for this kind and week, after expiring different open ones."""
    found: int | None = None
    with write_tx(conn):
        for row in repo.list_rows(conn, "proposals", where={"status": "proposed", "kind": kind}):
            if row["origin"] != "plan":
                continue
            payload = _payload(row)
            same_level = level is None or (
                (payload.get("level") or {}).get("minutes") == level[0]
                and (payload.get("level") or {}).get("strength_days") == level[1]
            )
            if (found is None and payload.get("week_start") == week and same_level
                    and [i.get("rule_id") for i in payload.get("items", [])] == list(rule_ids)):  # fmt: skip
                found = int(row["id"])
            elif payload.get("week_start") == week:
                repo.decide_proposal(conn, int(row["id"]), "expired", now_utc)
    return found


def _outcome(conn: sqlite3.Connection, clock: Clock, area: str, plan: Any, saver: Callable[..., int],
             rule_ids: Sequence[str], reword: Reword | PlanReworder | None, *, level: tuple[int, int] | None = None,
             kind: str, week: str, saveable: bool, allergens: gates.AllergenProfile | None = None,
             **extra: Any) -> PlanOutcome:  # fmt: skip
    proposal_id: int | None = None
    if saveable and rule_ids:
        now = int(clock.now_utc().timestamp())
        proposal_id = _reuse_or_expire(conn, now, kind, week, rule_ids, level)
        if proposal_id is None:
            proposal_id = saver(conn, plan if area != "daily" else extra["view"], clock)
    text, reworded = _render(area, plan, reword, allergens)
    return PlanOutcome(area, plan.status, proposal_id, plan, text, tuple(plan.cards), reworded,
                       getattr(plan, "offer", None))  # fmt: skip


def propose_nutrition(
    conn: sqlite3.Connection, clock: Clock, *, ruleset: Ruleset | None = None, clinician_agreed: bool = False,
    signed_off: frozenset[str] = frozenset(), reword: Reword | PlanReworder | None = None,
) -> PlanOutcome:  # fmt: skip
    ctx = context.build_context(conn, clock)
    plan = nutrition.build_nutrition_plan(ctx, clock, ruleset=ruleset, signed_off=signed_off,
                                          clinician_agreed=clinician_agreed)  # fmt: skip
    prop = plan.proposal
    ok = plan.status == "ok" and prop is not None and prop.acceptable
    return _outcome(conn, clock, "nutrition", plan, plan_inputs.save_nutrition_plan, prop.rule_ids if prop else (),
                    reword, kind="food_pattern_suggestions", week=prop.week_start.isoformat() if prop else "",
                    saveable=ok, allergens=gates.full_allergen_profile(ctx, ruleset))  # fmt: skip


def propose_sleep(
    conn: sqlite3.Connection, clock: Clock, *, ruleset: Ruleset | None = None,
    reword: Reword | PlanReworder | None = None,
) -> PlanOutcome:
    ctx = context.build_context(conn, clock)
    plan = sleep.build_sleep_plan(ctx, sleep.load_sleep_nights(conn, clock), clock, ruleset=ruleset)
    prop = plan.proposal
    ok = plan.status == "ok" and prop is not None and prop.acceptable
    return _outcome(conn, clock, "sleep", plan, plan_inputs.save_sleep_plan, prop.rule_ids if prop else (), reword,
                    kind="sleep_suggestions", week=prop.week_start.isoformat() if prop else "", saveable=ok,
                    allergens=gates.full_allergen_profile(ctx, ruleset))  # fmt: skip


def propose_activity(
    conn: sqlite3.Connection, clock: Clock, *, ruleset: Ruleset | None = None, clinician_agreed: bool = False,
    reword: Reword | PlanReworder | None = None,
) -> PlanOutcome:  # fmt: skip
    ctx = context.build_context(conn, clock)
    inputs = plan_inputs.read_activity_inputs(conn, clock)
    plan = activity.build_activity_plan(ctx, inputs, clock, ruleset=ruleset, clinician_agreed=clinician_agreed)
    prop = plan.proposal
    ok = plan.status == "ok" and prop is not None and prop.acceptable and plan.structure is not None
    level = (plan.structure.minutes_per_week, plan.structure.strength_days) if plan.structure else None
    return _outcome(conn, clock, "activity", plan, plan_inputs.save_activity_plan, prop.rule_ids if prop else (),
                    reword, level=level, kind="activity_plan", week=prop.week_start.isoformat() if prop else "",
                    saveable=ok, allergens=gates.full_allergen_profile(ctx, ruleset))  # fmt: skip


def daily_view(
    conn: sqlite3.Connection, clock: Clock, *, ruleset: Ruleset | None = None,
    clinician_agreed: frozenset[str] = frozenset(),
) -> daily.DailyView:  # fmt: skip
    """Today's list (at most three actions). Read-only: a new symptom today pauses it before anything else."""
    ctx = context.build_context(conn, clock)
    return daily.build_daily_view(ctx, clock, plan_inputs.read_daily_inputs(conn, clock), ruleset=ruleset,
                                  clinician_agreed=clinician_agreed)  # fmt: skip


def propose_daily(
    conn: sqlite3.Connection, clock: Clock, *, ruleset: Ruleset | None = None,
    clinician_agreed: frozenset[str] = frozenset(),
) -> PlanOutcome:  # fmt: skip
    """Today's plan-item actions as an open `daily_actions` proposal; ticking them later records the person's events."""
    view = daily_view(conn, clock, ruleset=ruleset, clinician_agreed=clinician_agreed)
    rule_ids = [a.rule_id for a in view.actions if a.kind == "plan_item" and a.source_url]
    week = monday_of(clock.now_utc().date()).isoformat()

    def saver(c: sqlite3.Connection, v: daily.DailyView, k: Clock) -> int:
        return plan_inputs.save_daily_plan(c, v, k, ruleset=ruleset)

    out = _outcome(conn, clock, "daily", view, saver, rule_ids, None, kind="daily_actions", week=week,
                   saveable=view.status == "ok", view=view)  # fmt: skip
    return dataclasses.replace(out, plan=view)


# --------------------------------------------------------------------------- the plan as it stands NOW


class PlanNotAllowed(plan_repo.PlanProposalError):
    """The plan cannot be accepted or shown as it was: today's profile, today's date or the guideline data say no."""


_AREAS = ("nutrition", "activity", "sleep", "daily")


def current_outcome(conn: sqlite3.Connection, clock: Clock, area: str, *, ruleset: Ruleset | None = None) -> PlanOutcome:  # noqa: E501
    """Rebuild one area's plan from TODAY's profile, logs and date. Saves nothing (no proposal, no row).

    The status says whether the area is allowed right now (`ok`) or what replaces it (a gate card, a stale or error
    message). Every place that accepts, shows or offers a stored plan asks this first (red-team finding 1)."""
    if area not in _AREAS:
        raise ValueError(f"unknown plan area {area!r}")
    ctx = context.build_context(conn, clock)
    allergens = gates.full_allergen_profile(ctx, ruleset)
    plan: Any
    if area == "nutrition":
        plan = nutrition.build_nutrition_plan(ctx, clock, ruleset=ruleset)
    elif area == "activity":
        plan = activity.build_activity_plan(ctx, plan_inputs.read_activity_inputs(conn, clock), clock, ruleset=ruleset)
    elif area == "sleep":
        plan = sleep.build_sleep_plan(ctx, sleep.load_sleep_nights(conn, clock), clock, ruleset=ruleset)
    else:
        plan = daily.build_daily_view(ctx, clock, plan_inputs.read_daily_inputs(conn, clock), ruleset=ruleset)
    text, _ = _render(area, plan, None, allergens)
    return PlanOutcome(area, plan.status, None, plan, text, tuple(plan.cards))


def plan_allowed_now(conn: sqlite3.Connection, clock: Clock, area: str, *, ruleset: Ruleset | None = None) -> bool:
    """True only when the area's plan builds as `ok` from today's data (gates, flags, freshness all re-run)."""
    try:
        out = current_outcome(conn, clock, area, ruleset=ruleset)
    except Exception:  # fail closed
        return False
    if out.status != "ok":
        return False
    if area == "daily":
        return True
    prop = getattr(out.plan, "proposal", None)  # clinician-first areas are `ok` with an unacceptable (read-only) plan
    return prop is not None and bool(prop.acceptable)


def _allowed_texts(rule: Any, area: str) -> set[str]:
    return {rule.text, daily.shown_text(rule.list, rule.text)} if area == "daily" else {rule.text}


def canonical_items(conn: sqlite3.Connection, clock: Clock, stored: plan_repo.StoredPlan,
                    *, ruleset: Ruleset | None = None) -> tuple[plan_repo.StoredPlanItem, ...]:  # fmt: skip
    """The stored plan's items with text, source, quote and check date taken from the guideline data by `rule_id`.

    Stored text is never trusted (an import or a hand edit could have changed it): an item whose rule is not in the
    loaded data is dropped, and the rest show the guideline wording."""
    rules = {r.id: r for r in (ruleset if ruleset is not None else loader.load_ruleset(clock)).rules}
    out: list[plan_repo.StoredPlanItem] = []
    for item in stored.items:
        rule = rules.get(item.rule_id)
        if rule is None or rule.status != "VERIFIED":
            continue
        text = daily.shown_text(rule.list, rule.text) if stored.area == "daily" else rule.text
        out.append(dataclasses.replace(item, text=text, source_id=rule.source_id, source_url=rule.source_url,
                                       quoted_line=rule.quoted_line, checked_on=rule.checked_on.isoformat()))  # fmt: skip  # noqa: E501
    return tuple(out)


def stored_plan_for_display(conn: sqlite3.Connection, clock: Clock, area: str,
                            *, ruleset: Ruleset | None = None) -> plan_repo.StoredPlan | None:  # fmt: skip
    """The active plan of an area, rendered from the guideline data, or None when it must not be shown now."""
    stored = plan_repo.active_plan(conn, area)
    if stored is None or not plan_allowed_now(conn, clock, area, ruleset=ruleset):
        return None
    items = canonical_items(conn, clock, stored, ruleset=ruleset)
    if area == "daily":  # each daily item belongs to an area whose gates must still allow it (ED hides food items)
        allowed = {a: plan_allowed_now(conn, clock, a, ruleset=ruleset) for a in ("nutrition", "activity", "sleep")}
        items = tuple(i for i in items if allowed.get(i.kind, False))
        if not items:
            return None
    return dataclasses.replace(stored, items=items)


def _check_payload(conn: sqlite3.Connection, clock: Clock, row: sqlite3.Row, area: str) -> None:
    """A proposal's items must be the guideline items (rule id, wording, source, quote, check date) exactly."""
    rules = {r.id: r for r in loader.load_ruleset(clock).rules}
    items = _payload(row).get("items")
    if not isinstance(items, list) or not items:
        raise PlanNotAllowed("the proposal has no items")
    for entry in items:
        rule = rules.get(str(entry.get("rule_id"))) if isinstance(entry, dict) else None
        if (rule is None or entry.get("text") not in _allowed_texts(rule, area)
                or entry.get("quoted_line") != rule.quoted_line or entry.get("source_url") != rule.source_url
                or entry.get("source_id") != rule.source_id or entry.get("checked_on") != rule.checked_on.isoformat()):  # fmt: skip  # noqa: E501
            raise PlanNotAllowed("the proposal does not match the guideline data; ask for a fresh one")
    if area == "activity" and not plan_repo.activity_levels(conn):
        level = _payload(row).get("level") or {}
        if (not isinstance(level.get("minutes"), int) or not isinstance(level.get("strength_days"), int)
                or level["minutes"] > activity.FIRST_LEVEL_MINUTES
                or level["strength_days"] > activity.FIRST_LEVEL_STRENGTH):  # fmt: skip
            raise PlanNotAllowed("the first level is above the starting cap; ask for a fresh one")


# --------------------------------------------------------------------------- accepting


def _count_sessions(conn: sqlite3.Connection, clock: Clock) -> int:
    ctx = context.build_context(conn, clock)
    plan = activity.build_activity_plan(ctx, plan_inputs.read_activity_inputs(conn, clock), clock)
    return len(plan.structure.move_days) if plan.status == "ok" and plan.structure is not None else 0


def accept_plan(conn: sqlite3.Connection, proposal_id: int, *, now_utc: int) -> int:
    """Accept an open weekly plan proposal (one transaction in `plan_repo`). Returns the new plan id.

    For an activity plan the number of planned sessions is remembered so the weekly snapshots can compare it with
    what was logged.
    """
    row = repo.get_row(conn, "proposals", proposal_id)
    if row is None or row["status"] != "proposed" or row["origin"] != "plan":
        raise plan_repo.ProposalNotOpenError(f"proposal {proposal_id} is missing or already decided")
    area = plan_repo.PLAN_KINDS.get(row["kind"])
    if area is None:
        raise plan_repo.PlanProposalError(f"a {row['kind']!r} proposal is not a weekly plan")
    clock = _Fixed(now_utc)
    if not plan_allowed_now(conn, clock, area):  # the gates, the flags and the date as they stand NOW
        raise PlanNotAllowed("This plan is not available any more: something in your profile, your notes or the "
                             "date has changed. Nothing was saved.")  # fmt: skip
    if area == "daily":
        kinds = {str(i.get("kind")) for i in _payload(row).get("items", []) if isinstance(i, dict)}
        if not all(plan_allowed_now(conn, clock, k) for k in kinds if k in ("nutrition", "activity", "sleep")):
            raise PlanNotAllowed("Part of this list is not available any more. Nothing was saved.")
    _check_payload(conn, clock, row, area)
    plan_id = plan_repo.accept_plan_proposal(conn, proposal_id, now_utc)
    plan = plan_repo.load_plan(conn, plan_id)
    if plan is not None and plan.area == "activity":
        sessions = _count_sessions(conn, _Fixed(now_utc))
        current = repo.get_setting(conn, WEEK_PLAN_KEY, {}) or {}
        by_plan = dict(current.get("by_plan", {}))
        by_plan[str(plan_id)] = sessions
        with write_tx(conn):
            repo.set_setting(
                conn, WEEK_PLAN_KEY, {"plan_id": plan_id, "sessions": sessions, "by_plan": by_plan}, now_utc
            )
    return plan_id


def accept_proposal(conn: sqlite3.Connection, proposal_id: int, *, now_utc: int) -> dict[str, list[int]]:
    """The single accept path for plan-origin proposals (used by `proposals.accept`)."""
    row = repo.get_row(conn, "proposals", proposal_id)
    if row is None or row["origin"] != "plan":
        raise plan_repo.PlanProposalError(f"proposal {proposal_id} is not a plan proposal")
    if row["kind"] == "activity_step_offer":
        return {"activity_levels": [accept_step(conn, proposal_id, clock=_Fixed(now_utc))]}
    return {"plans": [accept_plan(conn, proposal_id, now_utc=now_utc)]}


def accept_step(conn: sqlite3.Connection, proposal_id: int, *, clock: Clock, ruleset: Ruleset | None = None,
                clinician_agreed: bool = False) -> int:  # fmt: skip
    """Accept one activity step. Re-checks every rule first; a refusal leaves the offer open. Returns the level id.

    The offer is only a stored suggestion: at ACCEPT time the activity plan is built again from today's data and must
    still be `ok` (and, for an increase, not frozen by a new symptom or a gate hold). A new symptom, an eating-disorder
    caution, a minor pause, an unconfirmed adult, a gate that started since, stale guideline data or a red flag all
    refuse the accept and leave the offer open. `clinician_agreed` is not stored anywhere, so a person on a
    clinician-first gate is refused here (they never receive an offer: progression stays off for them)."""
    row = repo.get_row(conn, "proposals", proposal_id)
    if row is None or row["status"] != "proposed":
        raise plan_repo.ProposalNotOpenError(f"proposal {proposal_id} is missing or already decided")
    if row["origin"] != "plan" or row["kind"] != "activity_step_offer":
        raise plan_repo.PlanProposalError("not an activity step offer")
    payload = _payload(row)
    state = plan_inputs.read_plan_state(conn)
    base, target = payload.get("base") or {}, payload.get("to") or {}
    try:
        offered_on = date.fromisoformat(str(payload.get("offered_on")))
        wanted = (
            dataclasses.replace(
                state, minutes_per_week=int(target["minutes"]), strength_days=int(target["strength_days"])
            )
            if state
            else None
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise activity.StepRefused("this offer is malformed; ask for a fresh one") from exc
    if state is None or (state.minutes_per_week, state.strength_days) != (
        base.get("minutes"),
        base.get("strength_days"),
    ):
        raise activity.StepRefused("this offer was made for a different level; ask for a fresh one")
    if wanted is None:  # unreachable: state is not None here
        raise activity.StepRefused("this offer is malformed; ask for a fresh one")
    offer = activity.StepOffer(str(payload.get("direction")), state, wanted, offered_on, "")
    ctx = context.build_context(conn, clock)
    current = activity.build_activity_plan(ctx, plan_inputs.read_activity_inputs(conn, clock), clock, ruleset=ruleset,
                                           clinician_agreed=clinician_agreed)  # fmt: skip
    activity.accept_step(state, offer, accepted=True, clock=clock, ruleset=ruleset, current=current)
    return plan_repo.accept_step_offer(conn, proposal_id, int(clock.now_utc().timestamp()))


def offer_activity_step(
    conn: sqlite3.Connection, clock: Clock, *, ruleset: Ruleset | None = None, clinician_agreed: bool = False
) -> StepOutcome:
    """Ask the activity builder whether a step is on offer and, if so, store it as ONE open proposal. Applies nothing."""  # noqa: E501
    ctx = context.build_context(conn, clock)
    plan = activity.build_activity_plan(ctx, plan_inputs.read_activity_inputs(conn, clock), clock, ruleset=ruleset,
                                        clinician_agreed=clinician_agreed)  # fmt: skip
    offer = plan.offer
    if plan.status != "ok" or offer is None:
        return StepOutcome("none", None, None, plan)
    base = (offer.base.minutes_per_week, offer.base.strength_days)
    to = (offer.to.minutes_per_week, offer.to.strength_days)
    now = int(clock.now_utc().timestamp())
    same: int | None = None
    with write_tx(conn):
        for row in repo.list_rows(conn, "proposals", where={"status": "proposed", "kind": "activity_step_offer"}):
            p = _payload(row)
            if (p.get("direction"), (p.get("base") or {}).get("minutes"), (p.get("base") or {}).get("strength_days"),
                    (p.get("to") or {}).get("minutes"), (p.get("to") or {}).get("strength_days")) == (
                    offer.direction, *base, *to) and same is None:  # fmt: skip
                same = int(row["id"])
            else:
                repo.decide_proposal(conn, int(row["id"]), "expired", now)
    if same is None:
        same = plan_repo.save_step_offer_proposal(conn, now, direction=offer.direction,  # type: ignore[arg-type]
                                                  base=base, to=to, offered_on=offer.offered_on.isoformat())  # fmt: skip  # noqa: E501
    return StepOutcome("offered", same, offer, plan)


def mark_item(conn: sqlite3.Connection, item_id: int, state: str, now_utc: int) -> bool:
    """The person ticks, skips or clears one plan item. Only this state changes."""
    return plan_repo.set_item_state(conn, item_id, state, now_utc)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- weekly progress snapshots


def _week_bounds(week: date) -> tuple[int, int]:
    start = datetime.combine(week, datetime.min.time(), tzinfo=UTC)
    return int(start.timestamp()), int((start + timedelta(days=7)).timestamp())


def _activity_week(conn: sqlite3.Connection, week: date) -> tuple[int, int]:
    """(minutes logged, distinct days with an entry) for one Monday-to-Sunday week."""
    minutes, days = 0, set()
    for r in conn.execute("SELECT start_local, created_utc, duration_min FROM activity_log WHERE deleted_utc IS NULL"):
        day = (
            date.fromisoformat(r["start_local"][:10])
            if r["start_local"]
            else datetime.fromtimestamp(r["created_utc"], UTC).date()
        )
        if week <= day < week + timedelta(days=7):
            days.add(day)
            minutes += r["duration_min"] if isinstance(r["duration_min"], int) else 0
    return minutes, len(days)


def record_weekly_snapshots(conn: sqlite3.Connection, clock: Clock, *, weeks_back: int = 2) -> list[int]:
    """Record counts for the last `weeks_back` COMPLETE weeks, for every plan that existed in that week.

    Idempotent (one row per plan and week). Counts only: items total, ticked and skipped in the week; for the activity
    plan also minutes logged, sessions planned (remembered at accept) and sessions done (days with an entry, never
    more than planned). Returns the snapshot ids.
    """
    if type(weeks_back) is not int or not 1 <= weeks_back <= 8:
        raise ValueError("weeks_back is 1 to 8")
    now = clock.now_utc()
    monday = monday_of(now.date())
    now_utc = int(now.timestamp())
    remembered = (repo.get_setting(conn, WEEK_PLAN_KEY, {}) or {}).get("by_plan", {})
    ids: list[int] = []
    for back in range(weeks_back, 0, -1):
        week = monday - timedelta(days=7 * back)
        start, end = _week_bounds(week)
        for plan in conn.execute("SELECT id, area FROM plans WHERE created_utc < ? AND (ended_utc IS NULL OR ended_utc >= ?)"  # noqa: E501
                                 " ORDER BY id", (end, start)).fetchall():  # fmt: skip
            counts = conn.execute(
                "SELECT count(*) AS total,"
                " sum(CASE WHEN user_state='ticked' AND decided_utc>=? AND decided_utc<? THEN 1 ELSE 0 END) AS ticked,"
                " sum(CASE WHEN user_state='skipped' AND decided_utc>=? AND decided_utc<? THEN 1 ELSE 0 END) AS skipped"
                " FROM plan_items WHERE plan_id=? AND created_utc<?", (start, end, start, end, plan["id"], end),
            ).fetchone()  # fmt: skip
            minutes = planned = done = 0
            if plan["area"] == "activity":
                minutes, days = _activity_week(conn, week)
                planned = int(remembered.get(str(plan["id"]), 0))
                done = min(days, planned)
            ids.append(plan_repo.record_progress_snapshot(
                conn, now_utc, plan_id=plan["id"], week_start=week.isoformat(), items_total=counts["total"] or 0,
                items_ticked=counts["ticked"] or 0, items_skipped=counts["skipped"] or 0, logged_minutes=minutes,
                sessions_planned=planned, sessions_done=done,
            ))  # fmt: skip
    return ids
