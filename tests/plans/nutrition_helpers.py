"""Builders for the nutrition plan tests (phase H13)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from gate_helpers import mk

from vitalis.clock import FakeClock
from vitalis.plans import context as cx
from vitalis.plans import nutrition

NOW = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)


def clock(at: datetime = NOW) -> FakeClock:
    return FakeClock(at)


def profile(
    *,
    allergies: list[str] | str | None = "none",
    restrictions: list[str] | None = None,
    prefs: list[str] | None = None,
    schedule: str | None = None,
    region: str | None = None,
    **spec: Any,
) -> cx.PlanContext:
    """An adult context. `allergies="none"` means the person said none; None or [] means never stated."""
    ctx = mk(prefs=prefs, **spec)
    if allergies == "none":
        ctx = replace(ctx, allergies=cx.Known.none_stated())
    elif allergies:
        assert isinstance(allergies, list)
        ctx = replace(ctx, allergies=cx.Known.provided(tuple(allergies)))
    if restrictions:
        ctx = replace(ctx, restrictions=cx.Known.provided(tuple(restrictions)))
    if schedule:
        ctx = replace(ctx, schedule=cx.Known.provided(schedule))
    if region:
        ctx = replace(ctx, region=cx.Known.provided(region))
    return ctx


def plan(ctx: cx.PlanContext, **kw: Any) -> nutrition.NutritionPlan:
    return nutrition.build_nutrition_plan(ctx, kw.pop("clock", clock()), **kw)


def shown_strings(p: nutrition.NutritionPlan) -> list[str]:
    """Every string a plan can show, with quotes and source dates excluded when `quotes=False` is wanted by callers."""
    out: list[str] = [*p.allergy_lines, *p.notes]
    if p.message:
        out.append(p.message)
    for c in p.cards:
        out += [c.text, *c.lines]
    for i in p.items:
        out += [i.text, i.status_text, *i.examples, *i.hints]
        if i.badge:
            out.append(i.badge)
    return out


def quotes(p: nutrition.NutritionPlan) -> list[str]:
    return [s.quote for i in p.items for s in (i.source, *i.also)]


def injected(**changes: Any) -> Any:
    """A real ruleset whose only nutrition rule is a copy of veg_fruit with `changes` applied (a hostile candidate)."""
    from vitalis.plans import loader

    rs = loader.load_ruleset(clock())
    base = next(r for r in rs.rules if r.id == "nut.often.veg_fruit")
    return replace(rs, rules=(replace(base, **changes),))


def regex_for(term: str) -> Any:
    import re

    return re.compile(rf"\b{re.escape(term.lower())}(?:s|es)?\b")
