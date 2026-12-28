"""Builders for gate tests: a PlanContext from a compact spec, and shortcuts to read a result."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from vitalis.plans import context as ctxmod
from vitalis.plans import gates

AREAS = ("nutrition", "activity", "sleep", "daily_actions")


def mk(
    *,
    cond: list[str] | None = None,
    unsure: list[str] | None = None,
    meds: list[str] | None = None,
    med_kind: str = "prescription",
    free: list[str] | None = None,
    preg: str | None = "none",
    sex: str | None = None,
    ed: bool = False,
    ed_event: bool = False,
    minor: bool = False,
    adult: bool | None = True,
    paused: str | None = None,
    pain: int = 0,
    goals: list[str] | None = None,
    prefs: list[str] | None = None,
) -> ctxmod.PlanContext:
    c = ctxmod.PlanContext.empty()
    if adult is not None:
        c = replace(c, adult_confirmed=ctxmod.Known.provided(adult))
    entries = [ctxmod.ConditionEntry(t) for t in cond or []] + [
        ctxmod.ConditionEntry(t, "unsure") for t in unsure or []
    ]
    if entries:
        c = replace(c, conditions=ctxmod.Known.provided(tuple(entries)))
    if meds:
        c = replace(c, medications=ctxmod.Known.provided(tuple(ctxmod.MedicationEntry(t, med_kind) for t in meds)))
    if preg == "none":
        c = replace(c, pregnancy_status=ctxmod.Known.none_stated())
    elif preg == "unknown":
        pass  # the intake question was never answered
    elif preg in ("prefer_not", "declined"):
        c = replace(c, pregnancy_status=ctxmod.Known.declined())
    elif preg is not None:
        c = replace(c, pregnancy_status=ctxmod.Known.provided(preg))
    if sex is not None:
        c = replace(c, sex=ctxmod.Known.provided(sex))
    if goals:
        c = replace(c, goals=ctxmod.Known.provided(tuple(goals)))
    if prefs:
        c = replace(c, preferences=ctxmod.Known.provided(tuple(prefs)))
    flags = ctxmod.Flags(
        ed_caution_active=ed,
        ed_risk_event_recent=ed_event,
        minor_signal=minor,
        llm_paused_reason=paused,
        recent_pain_entries=pain,
    )
    return replace(c, other_text=tuple(free or ()), flags=flags)


def run(**spec: Any) -> gates.GateResult:
    return gates.evaluate_gates(mk(**spec))


def acts(result: gates.GateResult) -> dict[str, str]:
    return {area: result.areas[area].action.value for area in AREAS}


def gate_ids(result: gates.GateResult) -> set[str]:
    return {m.gate_id for m in result.matches}
