# ruff: noqa: E501
"""Builders for the adaptation and progress tests (phase H16). Independent word lists: not imported from the code under test."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from activity_helpers import TODAY, day, state, symptom, weeks

from vitalis.plans import adapt

__all__ = ["BANNED", "TODAY", "day", "inp", "low_days", "poor_nights", "records", "shown", "state", "symptom", "tomorrow", "weeks"]

# Every word or phrase the brief bans from progress and adaptation copy, plus shame and judgement words.
BANNED = re.compile(
    r"\b(?:diagnos\w*|on track|off track|behind|ahead|streaks?|scores?|scoring|goals? met|goals? reached|"
    r"lazy|laziness|fail\w*|missed|slack\w*|guilt\w*|shame\w*|ashamed|weak|pathetic|excuses?|give up|"
    r"good|bad|great|well done|keep it up|improv\w*|worse|worst|better|best|healthy|unhealthy|normal|abnormal|"
    r"poor|success\w*|congrat\w*|proud|perfect|winning|points?|grade|rank\w*|"
    r"calor\w*|kcal|bmi|weights?|should|must|need to)\b",
    re.I,
)


def inp(**kw: Any) -> adapt.AdaptInputs:
    return adapt.AdaptInputs(today=kw.pop("today", TODAY), **kw)


def low_days(*ago: int) -> tuple[date, ...]:
    return tuple(TODAY - timedelta(days=n) for n in ago)


def poor_nights(*ago: int) -> tuple[date, ...]:
    return tuple(TODAY - timedelta(days=n) for n in ago)


def records(result: adapt.AdaptResult) -> list[tuple[str, str]]:
    return [(r.adaptation, r.reason_code) for r in result.records]


def shown(result: adapt.AdaptResult) -> list[str]:
    """Every string an adaptation result can show."""
    out = [*result.notes]
    if result.message:
        out.append(result.message)
    for c in result.cards:
        out += [c.text, *c.lines]
    if result.proposal:
        out.append(result.proposal.text)
    return out


def tomorrow(n: int = 1) -> date:
    return TODAY + timedelta(days=n)
