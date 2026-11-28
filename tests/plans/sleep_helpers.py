# ruff: noqa: E501
"""Builders for the sleep and daily-action tests (phase H15)."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from gate_helpers import mk

from vitalis.clock import FakeClock
from vitalis.plans import context as cx
from vitalis.plans import loader, sleep

NOW = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)
TODAY = NOW.date()
NUM = re.compile(r"\d+")
TIME = re.compile(r"\b\d{2}:\d{2}\b")


def clock(at: datetime = NOW) -> FakeClock:
    return FakeClock(at)


def ctx(*, schedule: str | None = None, activity: int | None = None, region: str | None = None, **spec: Any) -> cx.PlanContext:
    """An adult context built with the gate helper; extra keywords go to `mk`."""
    c = mk(**spec)
    if schedule:
        c = replace(c, schedule=cx.Known.provided(schedule))
    if activity is not None:
        c = replace(c, activity_baseline_min_per_week=cx.Known.provided(activity))
    if region:
        c = replace(c, region=cx.Known.provided(region))
    return c


def night(days_ago: int, *, quality: int | None = 3, bed: str | None = "23:00", wake: str | None = "07:00",
          text: str = "") -> sleep.SleepNight:
    return sleep.SleepNight(TODAY - timedelta(days=days_ago), bed, wake, quality, text)


def nights(count: int, *, quality: int | None = 3, start: int = 1, **kw: Any) -> tuple[sleep.SleepNight, ...]:
    """`count` consecutive nights ending `start` days ago."""
    return tuple(night(start + i, quality=quality, **kw) for i in range(count))


def mixed(poor: int, good: int, *, start: int = 1) -> tuple[sleep.SleepNight, ...]:
    """The most recent `poor` nights rate 1 or 2, the next `good` nights rate 4."""
    out = [night(start + i, quality=1 + (i % 2)) for i in range(poor)]
    out += [night(start + poor + i, quality=4) for i in range(good)]
    return tuple(out)


def plan(c: cx.PlanContext, logged: Any = (), **kw: Any) -> sleep.SleepPlan:
    return sleep.build_sleep_plan(c, logged, kw.pop("clock", clock()), **kw)


def injected(**changes: Any) -> Any:
    """A real ruleset whose only ordinary sleep rule is a copy of sleep.bedroom with `changes` (a hostile rule)."""
    rs = loader.load_ruleset(clock())
    keep = [r for r in rs.rules if r.id == "sleep.talk_to_provider"]
    base = next(r for r in rs.rules if r.id == "sleep.bedroom")
    return replace(rs, rules=(replace(base, **changes), *keep))


def ids(p: sleep.SleepPlan) -> list[str]:
    return [i.rule_id for i in p.items]


def card_ids(p: sleep.SleepPlan) -> list[str]:
    return [c.card_id for c in p.cards]


def shown_strings(p: sleep.SleepPlan) -> list[str]:
    """Every string a sleep plan can show except source quotes (see `quotes`)."""
    out: list[str] = [*p.notes]
    if p.message:
        out.append(p.message)
    for c in p.cards:
        out += [c.text, *c.lines]
    for i in p.items:
        out += [i.text, i.status_text, *i.personal]
    return out


def quotes(p: sleep.SleepPlan) -> list[str]:
    return [s.quote for i in p.items for s in (i.source, *i.also)] + [
        s.quote for c in p.cards for s in getattr(c, "sources", ())
    ]


def guideline_numbers() -> set[str]:
    """Every number in the loaded guideline data (item texts and quotes): the only fixed numbers a plan may carry."""
    rs = loader.load_ruleset(clock())
    out: set[str] = set()
    for r in rs.rules:
        for s in (r.text, r.quoted_line, *(c.quoted_line for c in r.corroboration)):
            out |= set(NUM.findall(s))
    return out


def independent_poor(logged: Any) -> int:
    """Poor nights among the 14 most recent logged nights, computed here from the input (not from the code)."""
    recent = sorted(logged, key=lambda n: n.night_of, reverse=True)[:14]
    return sum(1 for n in recent if n.quality is not None and n.quality <= 2)
