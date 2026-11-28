"""Builders for the activity plan tests (phase H14)."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from gate_helpers import mk

from vitalis.clock import FakeClock
from vitalis.plans import activity
from vitalis.plans import context as cx

NOW = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)  # a Saturday
TODAY = NOW.date()
CEILING_MINUTES = 150  # written out on purpose: the guideline figure, not read back from the code under test
CEILING_STRENGTH = 2
DIGITS = re.compile(r"\d+")
# an independent list of judgement words (not imported from the code under test)
JUDGEMENT = re.compile(
    r"\b(?:good|great|bad|poor|poorly|well|better|best|worse|worst|improv\w*|declin\w*|excellent|healthy|unhealthy|"
    r"concern\w*|worr\w*|positive|negative|success\w*|fail\w*|on track|off track|behind|ahead|congrat\w*|proud|"
    r"keep it up|well done|unfortunately|fortunately|should|must|need to|try to|recommend\w*|suggest\w*|"
    r"progress\w*|regress\w*|normal|abnormal|too much|too little|lazy|nice|amazing|terrible|awful|fine|missed|"
    r"streak|slack\w*|effort)\b",
    re.I,
)
BANNED = re.compile(
    r"\b(?:calor\w*|kcal|macros?|protein|bmi|weights?|avoid\w*|detox\w*|cleans\w*|fasting|targets?|goal|deficit|"
    r"supplements?|burn\w*|lose|losing|heart rate|bpm|zone|zones|pace|push|melatonin|creatine)\b",
    re.I,
)


def clock(at: datetime = NOW) -> FakeClock:
    return FakeClock(at)


def profile(
    *,
    baseline: int | None = None,
    age_band: str | None = None,
    schedule: str | None = None,
    region: str | None = None,
    **spec: Any,
) -> cx.PlanContext:
    """An adult context. `baseline=None` means no activity was ever logged (unknown, not zero)."""
    ctx = mk(**spec)
    if baseline is not None:
        ctx = replace(ctx, activity_baseline_min_per_week=cx.Known.provided(baseline))
    if age_band:
        ctx = replace(ctx, age_band=cx.Known.provided(age_band))
    if schedule:
        ctx = replace(ctx, schedule=cx.Known.provided(schedule))
    if region:
        ctx = replace(ctx, region=cx.Known.provided(region))
    return ctx


def inputs(**kw: Any) -> activity.ActivityInputs:
    return activity.ActivityInputs(**kw)


def state(minutes: int, strength: int = 0, *, stepped_days_ago: int | None = 30, started_days_ago: int = 60):
    return activity.PlanState(
        minutes_per_week=minutes,
        strength_days=strength,
        last_step_on=None if stepped_days_ago is None else TODAY - timedelta(days=stepped_days_ago),
        started_on=TODAY - timedelta(days=started_days_ago),
    )


def weeks(*specs: tuple[int, int, int], first_weeks_ago: int | None = None) -> tuple[activity.WeekLog, ...]:
    """(planned, done, minutes) per complete week, oldest first, ending with last week."""
    n = len(specs)
    first = first_weeks_ago if first_weeks_ago is not None else n
    out = []
    monday = TODAY - timedelta(days=TODAY.weekday())
    for i, (planned, done, minutes) in enumerate(specs):
        out.append(activity.WeekLog(monday - timedelta(days=7 * (first - i)), planned, done, minutes))
    return tuple(out)


def good_weeks(n: int = 3) -> tuple[activity.WeekLog, ...]:
    return weeks(*[(4, 4, 60)] * n)


def symptom(days_ago: int, text: str = "headache") -> activity.SymptomEntry:
    return activity.SymptomEntry(TODAY - timedelta(days=days_ago), text)


def day(days_ago: int) -> date:
    return TODAY - timedelta(days=days_ago)


def plan(ctx: cx.PlanContext, inp: activity.ActivityInputs | None = None, **kw: Any) -> activity.ActivityPlan:
    return activity.build_activity_plan(ctx, inp, kw.pop("clock", clock()), **kw)


def ready(**spec: Any) -> tuple[cx.PlanContext, activity.ActivityInputs]:
    """A person who qualifies for an increase offer: state below the ceiling, 3 good weeks, nothing else going on."""
    return profile(baseline=60, **spec), inputs(state=state(60, 0), weeks=good_weeks(3))


def shown_strings(p: activity.ActivityPlan) -> list[str]:
    """Every string a plan can show except source quotes (those are verbatim guideline text)."""
    out: list[str] = [*p.notes, *p.trends]
    if p.message:
        out.append(p.message)
    for c in p.cards:
        out += [c.text, *c.lines]
    for i in p.items:
        out += [i.text, i.status_text]
    if p.structure:
        out += list(p.structure.lines())
    if p.offer:
        out += [p.offer.text]
    return out


def quotes(p: activity.ActivityPlan) -> list[str]:
    refs = [s for i in p.items for s in (i.source, *i.also)]
    if p.structure:
        refs += list(p.structure.sources)
    return [r.quote for r in refs]


def strip_known(p: activity.ActivityPlan, text: str) -> str:
    """Remove what may legitimately hold digits: source quotes, urls, ids and checked dates, and fixed card copy."""
    refs = [s for i in p.items for s in (i.source, *i.also)]
    if p.structure:
        refs += list(p.structure.sources)
    for q in sorted((r.quote for r in refs), key=len, reverse=True):
        text = text.replace(q, "")
    for c in p.cards:
        for piece in (c.text, *c.lines, *c.urls):
            text = text.replace(piece, "")
    for r in refs:
        for piece in (r.checked_on, r.url, r.source_id):
            text = text.replace(piece, "")
    return text
