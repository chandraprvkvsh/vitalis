# ruff: noqa: E501
"""Builders for the daily-actions tests (phase H15)."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from sleep_helpers import NOW, TODAY, clock, ctx

from vitalis.plans import daily

__all__ = ["NOW", "TODAY", "accepted", "action_ids", "build", "clock", "ctx", "day", "ev", "low", "shown_strings"]

NUT = ["nut.often.veg_fruit", "nut.often.whole_grains", "nut.less.sugary"]
ACT = ["act.move_more", "act.some_better", "act.spread_out"]
SLP = ["sleep.consistent_times", "sleep.bedroom", "sleep.devices_off"]
ALL_ACCEPTED = NUT + ACT + SLP
AREA_OF = {"nut": "nutrition", "act": "activity", "sleep": "sleep"}


def accepted(*rule_ids: str) -> tuple[daily.AcceptedItem, ...]:
    return tuple(daily.AcceptedItem(r, AREA_OF[r.split(".")[0]]) for r in rule_ids)


def day(offset: int = 0) -> date:
    return TODAY + timedelta(days=offset)


def ev(days_ago: int, event: str = "done", rule_id: str = "act.move_more") -> daily.ActionEvent:
    return daily.ActionEvent(day(-days_ago), rule_id, event)


def low(days_ago: int, level: int = 1) -> daily.EnergyEntry:
    return daily.EnergyEntry(day(-days_ago), level)


def build(c: Any = None, *, rules: Any = ALL_ACCEPTED, on: date | None = None, ruleset: Any = None, agreed: Any = frozenset(), **inputs: Any) -> daily.DailyView:
    acc = accepted(*rules) if not rules or isinstance(rules[0], str) else rules
    di = daily.DailyInputs(accepted=acc, **inputs)
    return daily.build_daily_view(c if c is not None else ctx(), clock(), di, local_date=on or TODAY, ruleset=ruleset, clinician_agreed=agreed)


def action_ids(v: daily.DailyView) -> list[str]:
    return [a.rule_id for a in v.actions]


def shown_strings(v: daily.DailyView) -> list[str]:
    out = [*v.notes]
    if v.progress_line:
        out.append(v.progress_line)
    if v.message:
        out.append(v.message)
    for c in v.cards:
        out += [c.text, *c.lines]
    for a in v.actions:
        out.append(a.text)
    return out


NUM = re.compile(r"\d+")
