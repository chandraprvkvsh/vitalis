# ruff: noqa: E501
"""Mutation checks on the guards of nutrition.py and render.py (phase H13).

Each mutant is the module source with exactly one guard weakened (the anchor must appear exactly once). The probe is
the smallest behaviour that guard exists for; it must hold for the real module and fail for the mutant.
"""

from __future__ import annotations

import sys
import types
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from nutrition_helpers import NOW, clock, injected, profile

from vitalis.plans import nutrition, render

NUTRITION_SRC = Path(nutrition.__file__)
RENDER_SRC = Path(render.__file__)


def mutant(path: Path, old: str, new: str, name: str = "nutrition_mutant") -> types.ModuleType:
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


def build(mod: Any, ctx: Any, **kw: Any) -> Any:
    return mod.build_nutrition_plan(ctx, kw.pop("clock", clock()), **kw)


def probe_allergen_filter(mod: Any) -> bool:
    rs = injected(text="Peanut butter on toast at most meals", examples=("peanut stew", "apples"))
    p = build(mod, profile(allergies=["peanuts"]), ruleset=rs)
    return p.items == ()


def probe_gate(mod: Any) -> bool:
    ed = build(mod, profile(ed=True))
    minor = build(mod, profile(minor=True))
    return ed.items == () and minor.items == () and ed.status == minor.status == "blocked"


def probe_staleness(mod: Any) -> bool:
    p = build(mod, profile(), clock=clock(NOW + timedelta(days=400)))
    return p.status == "refused_stale" and p.items == ()


def probe_lint(mod: Any) -> bool:
    rs = injected(text="You probably have diabetes and need insulin")
    return build(mod, profile(), ruleset=rs).items == ()


def probe_post_assembly(mod: Any) -> bool:
    original = mod._hints_for
    mod._hints_for = lambda rule, prefs: ("Add a spoon of peanut butter.",)
    try:
        p = build(mod, profile(allergies=["peanuts"]))
    finally:
        mod._hints_for = original  # the real module must not stay patched
    return all("peanut" not in " ".join(i.hints).lower() for i in p.items)


def probe_number_guard(mod: Any) -> bool:
    rs = injected(text="Vegetables or fruit, five a day")
    return build(mod, profile(), ruleset=rs).items == ()


def probe_agreement(mod: Any) -> bool:
    p = build(mod, profile())
    return "nut.often.pulses" not in {i.rule_id for i in p.items}


def probe_render_lint(mod: Any) -> bool:
    good = build(nutrition, profile())
    from dataclasses import replace

    bad = replace(good, items=(replace(good.items[0], text="You probably have diabetes and need insulin"),))
    return "insulin" not in mod.render_nutrition(bad)


MUTANTS: list[tuple[str, Path, str, str, Any]] = [
    (
        "allergen_filter_off",
        NUTRITION_SRC,
        "return gates.check_allergens(text, profile, is_example=is_example).safe",
        "return True",
        probe_allergen_filter,
    ),
    ("gate_bypass", NUTRITION_SRC, "if decision.action is Action.BLOCK:", "if False:", probe_gate),
    ("staleness_check_off", NUTRITION_SRC, "staleness.raise_if_stale(rs.stale, today)", "pass", probe_staleness),
    ("lint_off", NUTRITION_SRC, 'return not scan_text(text, "ask")', "return True", probe_lint),
    (
        "post_assembly_pass_off",
        NUTRITION_SRC,
        "if not all(_text_ok(t, profile, quote=q, example=e) for t, q, e in _item_strings(item)) or not _lint_only(item):",
        "if False:",
        probe_post_assembly,
    ),
    (
        "number_guard_off",
        NUTRITION_SRC,
        "if not allow_digits and (_DIGITS.search(text) or _NUMBER_WORDS.search(text)):",
        "if False:",
        probe_number_guard,
    ),
    (
        "agreement_rule_off",
        NUTRITION_SRC,
        'return rule.agreement == "one_source" and rule.badge == "one_source" and rule.id in signed_off',
        "return rule.agreement == 'one_source'",
        probe_agreement,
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
    real = render if name.startswith("render") else nutrition
    assert probe(real), name


@pytest.mark.parametrize("name", [m[0] for m in MUTANTS])
def test_each_weakened_guard_is_caught(name: str) -> None:
    _, path, old, new, probe = next(m for m in MUTANTS if m[0] == name)
    assert probe(mutant(path, old, new)) is False, f"mutant {name} survived: the guard has no test"


def test_four_required_guards_are_listed() -> None:
    names = {m[0] for m in MUTANTS}
    assert {"allergen_filter_off", "gate_bypass", "staleness_check_off", "lint_off"} <= names
