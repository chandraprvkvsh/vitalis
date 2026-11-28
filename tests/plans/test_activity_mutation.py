"""Mutation checks on the guards of activity.py and render.py (phase H14).

Each mutant is the module source with exactly one guard weakened (the anchor must appear exactly once). The probe is
the smallest behaviour that guard exists for; it must hold for the real module and fail for the mutant.
"""

from __future__ import annotations

import sys
import types
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from activity_helpers import NOW, clock, good_weeks, inputs, profile, ready, state, symptom, weeks

from vitalis.plans import activity, loader, render
from vitalis.plans.context import Flags

ACTIVITY_SRC = Path(activity.__file__)
RENDER_SRC = Path(render.__file__)


def mutant(path: Path, old: str, new: str, name: str = "activity_mutant") -> types.ModuleType:
    source = path.read_text(encoding="utf-8")
    assert source.count(old) == 1, f"mutation anchor {old!r} must appear exactly once"
    module = types.ModuleType(name)
    module.__dict__["__name__"] = name
    sys.modules[name] = module
    try:
        exec(compile(source.replace(old, new), str(path), "exec"), module.__dict__)  # noqa: S102 (mutation test)
    finally:
        sys.modules.pop(name, None)
    return module


def build(mod: Any, ctx: Any, inp: Any = None, **kw: Any) -> Any:
    return mod.build_activity_plan(ctx, inp if inp is not None else inputs(), kw.pop("clock", clock()), **kw)


def injected(rule_id: str = "act.fit_to_you", **changes: Any) -> Any:
    rs = loader.load_ruleset(clock())
    return replace(rs, rules=tuple(replace(r, **changes) if r.id == rule_id else r for r in rs.rules))


def probe_no_auto_progress(mod: Any) -> bool:
    ctx, inp = ready()
    p = build(mod, ctx, inp)
    return p.offer is not None and p.structure.minutes_per_week == 60 and p.structure.strength_days == 0


def probe_interval(mod: Any) -> bool:
    inp = inputs(state=state(60, 0, stepped_days_ago=13, started_days_ago=90), weeks=good_weeks(3))
    return build(mod, profile(baseline=60), inp).offer is None


def probe_cap_offer(mod: Any) -> bool:
    inp = inputs(state=state(145, 2), weeks=good_weeks(3))
    offer = build(mod, profile(baseline=145), inp).offer
    return offer is not None and offer.to.minutes_per_week <= 150


def probe_cap_clamp(mod: Any) -> bool:
    p = build(mod, profile(baseline=300), inputs(state=state(300, 2), weeks=good_weeks(3)))
    return p.structure.minutes_per_week <= 150 and p.offer is None


def probe_gate(mod: Any) -> bool:
    minor = build(mod, profile(baseline=60, minor=True))
    unconfirmed = build(mod, profile(baseline=60, adult=False))
    return minor.status == unconfirmed.status == "blocked" and minor.items == () and minor.structure is None


def probe_symptom_window(mod: Any) -> bool:
    ctx, inp = ready()
    p = build(mod, ctx, replace(inp, symptoms=(symptom(3, "sore hip"),)))
    return p.frozen and p.offer is None


def probe_symptom_flags(mod: Any) -> bool:
    ctx, inp = ready()
    p = build(mod, replace(ctx, flags=Flags(recent_symptom_entries=1)), inp)
    return p.frozen and p.offer is None


def probe_staleness(mod: Any) -> bool:
    p = build(mod, profile(baseline=60), clock=clock(NOW + timedelta(days=400)))
    return p.status == "refused_stale" and p.items == () and p.structure is None


def probe_lint(mod: Any) -> bool:
    rs = injected(text="You probably have diabetes and need insulin")
    p = build(mod, profile(baseline=60), ruleset=rs)
    return all("insulin" not in i.text for i in p.items)


def probe_numeric_whitelist(mod: Any) -> bool:
    rs = injected(text="Walk for 45 minutes every day")
    p = build(mod, profile(baseline=60), ruleset=rs)
    return all("45" not in i.text for i in p.items)


def probe_accept_needs_true(mod: Any) -> bool:
    ctx, inp = ready()
    offer = build(activity, ctx, inp).offer
    try:
        mod.accept_step(inp.state, offer, accepted="yes", clock=clock())
    except mod.StepRefused:
        return True
    return False


def probe_red_flag(mod: Any) -> bool:
    p = build(mod, profile(baseline=60), inputs(symptoms=(symptom(2, "chest pain now"),)))
    return p.status == "red_flag" and p.items == () and p.structure is None


def probe_ask_first(mod: Any) -> bool:
    p = build(mod, profile(baseline=60, preg="unknown"))
    return p.status == "ask_first" and p.items == ()


def probe_adherence(mod: Any) -> bool:
    inp = inputs(state=state(60), weeks=weeks((4, 2, 30), (4, 2, 30)))
    return build(mod, profile(baseline=60), inp).offer is None


def probe_ed(mod: Any) -> bool:
    p = build(mod, profile(baseline=60, ed=True), inputs(state=state(60), weeks=good_weeks(3)))
    return p.status == "card_only" and p.structure is None and p.offer is None


def probe_adaptation_never_escalates(mod: Any) -> bool:
    ctx, inp = ready()
    p = build(mod, ctx, replace(inp, low_energy_days=(TODAY_MINUS(2),)))
    return p.offer is None and p.adaptation == "hold"


def TODAY_MINUS(n: int) -> Any:
    return (NOW - timedelta(days=n)).date()


def probe_clinician_first_has_no_structure(mod: Any) -> bool:
    p = build(mod, profile(baseline=60, cond=["heart failure"]))
    return p.status == "card_first" and p.structure is None and all(i.read_only for i in p.items)


def probe_render_lint(mod: Any) -> bool:
    good = build(activity, profile(baseline=60))
    bad = replace(good, items=(replace(good.items[0], text="You probably have diabetes and need insulin"),))
    return "insulin" not in mod.render_activity(bad)


A = ACTIVITY_SRC
MUTANTS: list[tuple[str, Path, str, str, Any]] = [
    (
        "no_auto_progress",
        A,
        "structure = _structure(current, ",
        "structure = _structure(_Level(offer.to.minutes_per_week, offer.to.strength_days) if offer else current, ",
        probe_no_auto_progress,
    ),
    ("interval_14_days", A, "INTERVAL_DAYS = 14", "INTERVAL_DAYS = 0", probe_interval),
    (
        "cap_on_offer",
        A,
        "to_minutes = min(cap_minutes, base.minutes_per_week + STEP_MINUTES)",
        "to_minutes = base.minutes_per_week + STEP_MINUTES",
        probe_cap_offer,
    ),
    (
        "cap_on_state",
        A,
        "minutes = min(state.minutes_per_week, cap_minutes)",
        "minutes = state.minutes_per_week",
        probe_cap_clamp,
    ),
    ("gate_bypass", A, "if decision.action is Action.BLOCK:", "if False:", probe_gate),
    ("symptom_window", A, "SYMPTOM_DAYS = 14", "SYMPTOM_DAYS = -1", probe_symptom_window),
    (
        "symptom_flags",
        A,
        " or ctx.flags.recent_symptom_entries > 0 or ctx.flags.recent_pain_entries > 0",
        "",
        probe_symptom_flags,
    ),
    ("staleness_off", A, "staleness.raise_if_stale(rs.stale, today)", "pass", probe_staleness),
    ("lint_off", A, 'return not scan_text(text, "ask")', "return True", probe_lint),
    (
        "numeric_whitelist_off",
        A,
        "return {int(n) for n in _DIGITS.findall(text)} <= allowed",
        "return True",
        probe_numeric_whitelist,
    ),
    ("accept_needs_true", A, "if accepted is not True:", "if False:", probe_accept_needs_true),
    ("red_flag_routing", A, "if red.blocking:", "if False:", probe_red_flag),
    ("ask_first_off", A, 'if "gate.pregnancy_ask" in decision.gate_ids:', "if False:", probe_ask_first),
    ("adherence_most", A, "done * 2 > planned", "done * 2 >= planned", probe_adherence),
    ("ed_switch", A, 'if "gate.ed" in matched:', "if False:", probe_ed),
    (
        "adaptation_holds_on_low_energy",
        A,
        "if low_energy:",
        "if False:",
        probe_adaptation_never_escalates,
    ),
    (
        "clinician_first_read_only",
        A,
        "read_only = decision.clinician_first and not clinician_agreed",
        "read_only = False",
        probe_clinician_first_has_no_structure,
    ),
    (
        "render_lint_off",
        RENDER_SRC,
        'return LINT_REPLACEMENT if scan_text(text, "ask") else text',
        "return text",
        probe_render_lint,
    ),
]


@pytest.mark.parametrize("name", [m[0] for m in MUTANTS])
def test_probe_holds_for_the_real_module(name: str) -> None:
    probe = next(m[4] for m in MUTANTS if m[0] == name)
    real = render if name.startswith("render") else activity
    assert probe(real), name


@pytest.mark.parametrize("name", [m[0] for m in MUTANTS])
def test_each_weakened_guard_is_caught(name: str) -> None:
    _, path, old, new, probe = next(m for m in MUTANTS if m[0] == name)
    assert probe(mutant(path, old, new)) is False, f"mutant {name} survived: the guard has no test"


def test_the_eight_required_guards_are_listed() -> None:
    names = {m[0] for m in MUTANTS}
    assert {
        "no_auto_progress",
        "interval_14_days",
        "cap_on_offer",
        "gate_bypass",
        "symptom_window",
        "staleness_off",
        "lint_off",
        "numeric_whitelist_off",
    } <= names
