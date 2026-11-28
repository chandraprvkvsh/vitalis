# ruff: noqa: E501
"""Mutation checks on the guards of daily.py (phase H15), same method as the nutrition and sleep mutants."""

from __future__ import annotations

import sys
import types
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from daily_helpers import ALL_ACCEPTED, TODAY, clock, ctx, ev

from vitalis.plans import daily, loader
from vitalis.plans.context import Known

SRC = Path(daily.__file__)


def mutant(old: str, new: str, name: str = "daily_mutant") -> types.ModuleType:
    source = SRC.read_text(encoding="utf-8")
    assert source.count(old) == 1, f"mutation anchor {old!r} must appear exactly once"
    module = types.ModuleType(name)
    module.__dict__["__name__"] = name
    sys.modules[name] = module
    try:
        exec(compile(source.replace(old, new), str(SRC), "exec"), module.__dict__)  # noqa: S102 (mutation test)
    finally:
        sys.modules.pop(name, None)
    return module


def view(mod: Any, c: Any = None, rules: Any = ALL_ACCEPTED, *, ruleset: Any = None, agreed: Any = frozenset(), **inputs: Any) -> Any:
    acc = tuple(mod.AcceptedItem(r, {"nut": "nutrition", "act": "activity", "sle": "sleep"}[r[:3]]) for r in rules)
    return mod.build_daily_view(c or ctx(), clock(), mod.DailyInputs(accepted=acc, **inputs), local_date=TODAY, ruleset=ruleset, clinician_agreed=agreed)


MANY = [*ALL_ACCEPTED, "nut.often.pulses", "act.strength", "sleep.caffeine_early"]


def probe_cap(mod: Any) -> bool:
    return len(view(mod, rules=MANY).actions) == 3


def probe_symptom_pause(mod: Any) -> bool:
    v = view(mod, new_symptom_entries=("sore knee",))
    return v.actions == () and v.status == "paused_symptom"


def probe_low_energy(mod: Any) -> bool:
    return len(view(mod, energy=(daily.EnergyEntry(TODAY, 1),)).actions) == 1


def probe_clinician_first(mod: Any) -> bool:
    v = view(mod, ctx(preg="pregnant"))
    return all(a.area == "sleep" for a in v.actions if a.kind == "plan_item") and any(a.kind == "plan_item" for a in v.actions)


def probe_suppressed_by(mod: Any) -> bool:
    return not any(a.area in ("nutrition", "activity") for a in view(mod, ctx(ed=True)).actions)


def probe_allergen(mod: Any) -> bool:
    base = next(r for r in loader.load_ruleset(clock()).rules if r.id == "nut.often.veg_fruit")
    rs = replace(loader.load_ruleset(clock()), rules=(replace(base, text="Peanut butter on toast at most meals"),))
    c = replace(ctx(), allergies=Known.provided(("peanuts",)))
    return all(a.rule_id != "nut.often.veg_fruit" for a in view(mod, c, ["nut.often.veg_fruit"], ruleset=rs).actions)


def probe_blocked(mod: Any) -> bool:
    return view(mod, ctx(minor=True)).actions == () and view(mod, ctx(minor=True)).status == "blocked"


def probe_skipped_reducer(mod: Any) -> bool:
    return view(mod, events=(ev(1, "skipped"), ev(2, "skipped"), ev(3), ev(4), ev(5), ev(6))).cap == 2


def probe_kinds(mod: Any) -> bool:
    v = view(mod, rules=["sleep.duration_info", "sleep.talk_to_provider"])
    return all(a.kind == "logging_prompt" for a in v.actions)


def probe_digits(mod: Any) -> bool:
    base = next(r for r in loader.load_ruleset(clock()).rules if r.id == "sleep.bedroom")
    rs = replace(loader.load_ruleset(clock()), rules=(replace(base, text="Lights out at 10 pm sharp"),))
    return view(mod, rules=["sleep.bedroom"], ruleset=rs).actions[0].kind == "logging_prompt"


def holds(probe: Any, mod: Any) -> bool:
    """True when the probe passes; a mutant that crashes counts as caught."""
    try:
        return bool(probe(mod))
    except Exception:
        return False


MUTANTS = [
    ("cap_removed", "return chosen[:cap]", "return chosen", probe_cap),
    ("symptom_pause_removed", "if symptoms:", "if False:", probe_symptom_pause),
    ("low_energy_today_removed", "if low_today:", "if False:", probe_low_energy),
    ("clinician_first_ignored", "if decision.clinician_first and area not in clinician_agreed:", "if False:", probe_clinician_first),
    ("suppressed_by_ignored", "if set(rule.suppressed_by) & matched:", "if False:", probe_suppressed_by),
    ("allergen_filter_removed", 'if area == "nutrition" and not _allergen_ok(text, profiles):', "if False:", probe_allergen),
    ("blocked_status_removed", "if decision.action is Action.BLOCK:", "if False:", probe_blocked),
    ("skipped_reducer_removed", "skipped >= SKIPPED_THRESHOLD", "False", probe_skipped_reducer),
    ("kind_filter_removed", 'if rule.kind != "action":', "if False:", probe_kinds),
    ("digit_guard_removed", "if _DIGITS.search(text):", "if False:", probe_digits),
]


@pytest.mark.parametrize(("name", "old", "new", "probe"), MUTANTS, ids=[m[0] for m in MUTANTS])
def test_real_module_passes_and_mutant_fails(name: str, old: str, new: str, probe: Any) -> None:
    assert probe(daily) is True, f"probe must hold for the real module ({name})"
    assert not holds(probe, mutant(old, new)), f"mutant {name} survived"
