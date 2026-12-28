# ruff: noqa: E501
"""Mutation checks on the guards of sleep.py and render_daily.py (phase H15), same method as the nutrition mutants.

Each mutant is the module source with exactly one guard weakened (the anchor must appear exactly once). The probe is the
smallest behaviour the guard exists for: it must hold for the real module and fail for the mutant.
"""

from __future__ import annotations

import sys
import types
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sleep_helpers import NOW, clock, ctx, injected, mixed, night, nights

from vitalis.plans import render_daily, sleep

SLEEP_SRC = Path(sleep.__file__)
RENDER_SRC = Path(render_daily.__file__)


def mutant(path: Path, old: str, new: str, name: str = "sleep_mutant") -> types.ModuleType:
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


def build(mod: Any, c: Any, logged: Any = (), **kw: Any) -> Any:
    return mod.build_sleep_plan(c, logged, kw.pop("clock", clock()), **kw)


def probe_gate(mod: Any) -> bool:
    p = build(mod, ctx(minor=True), mixed(12, 2))
    return p.items == () and p.status == "blocked" and not p.escalated


def probe_threshold(mod: Any) -> bool:
    return build(mod, ctx(), mixed(10, 4)).escalated and not build(mod, ctx(), mixed(9, 5)).escalated


def probe_poor_is_two_or_lower(mod: Any) -> bool:
    return build(mod, ctx(), nights(14, quality=2)).escalated and not build(mod, ctx(), nights(14, quality=3)).escalated


def probe_staleness(mod: Any) -> bool:
    p = build(mod, ctx(), nights(3), clock=clock(NOW + timedelta(days=400)))
    return p.status == "refused_stale" and p.items == ()


def probe_digit_guard(mod: Any) -> bool:
    return build(mod, ctx(), (), ruleset=injected(text="Be in bed by 10 pm every night")).items == ()


def probe_banned_guard(mod: Any) -> bool:
    return build(mod, ctx(), (), ruleset=injected(text="A quiet room and some melatonin")).items == ()


def probe_ed_suppression(mod: Any) -> bool:
    return "sleep.regular_exercise" not in [i.rule_id for i in build(mod, ctx(ed=True), nights(4)).items]


def probe_shift_filter(mod: Any) -> bool:
    got = [i.rule_id for i in build(mod, ctx(schedule="night shifts"), nights(4)).items]
    return got == ["sleep.consistent_times", "sleep.duration_info"]


def probe_number_whitelist(mod: Any) -> bool:
    original = mod._bedtime_line
    mod._bedtime_line = lambda *a, **k: "Your usual bedtime is around 23:00 and 4242 other things."
    try:
        p = build(mod, ctx(), nights(4))
    finally:
        mod._bedtime_line = original
    return all("4242" not in line for i in p.items for line in i.personal)


def probe_words_trigger_without_notes_echo(mod: Any) -> bool:
    p = build(mod, ctx(), (night(1, text="loud snoring"), *nights(3, start=2)))
    blob = " ".join([p.cards[0].text, *p.cards[0].lines]).lower()
    return p.escalated and "snor" not in blob


def probe_render_lint(mod: Any) -> bool:
    from dataclasses import replace

    good = build(sleep, ctx(), nights(4))
    bad = replace(good, items=(replace(good.items[0], text="You probably have insomnia and need pills"),))
    return "insomnia" not in mod.render_sleep(bad)


def holds(probe: Any, mod: Any) -> bool:
    """True when the probe passes; a mutant that crashes counts as caught."""
    try:
        return bool(probe(mod))
    except Exception:
        return False


MUTANTS = [
    ("gate_block_bypass", SLEEP_SRC, "return decision.action is Action.BLOCK", "return False", probe_gate),
    ("threshold_off_by_one", SLEEP_SRC, "return poor >= ESCALATION_POOR_NIGHTS", "return poor > ESCALATION_POOR_NIGHTS", probe_threshold),
    ("poor_means_below_two", SLEEP_SRC, "quality <= POOR_QUALITY_MAX", "quality < POOR_QUALITY_MAX", probe_poor_is_two_or_lower),
    ("stale_guard_removed", SLEEP_SRC, "staleness.raise_if_stale(rs.stale, today)", "pass", probe_staleness),
    ("digit_guard_removed", SLEEP_SRC, "if not allow_digits and _DIGITS.search(text):", "if False:", probe_digit_guard),
    ("banned_terms_removed", SLEEP_SRC, "return not any(pattern.search(text) for _, pattern in patterns)", "return True", probe_banned_guard),
    ("ed_suppression_removed", SLEEP_SRC, "if set(rule.suppressed_by) & matched:", "if False:", probe_ed_suppression),
    ("shift_filter_removed", SLEEP_SRC, "if shift and rule.id not in SHIFT_ITEM_IDS:", "if False:", probe_shift_filter),
    ("number_whitelist_removed", SLEEP_SRC, "return all(token in allowed for token in _NUMBER.findall(rest))", "return True", probe_number_whitelist),
    ("render_lint_removed", RENDER_SRC, "return LINT_REPLACEMENT if scan_text(text, \"ask\") else text", "return text", probe_render_lint),
]


@pytest.mark.parametrize(("name", "path", "old", "new", "probe"), MUTANTS, ids=[m[0] for m in MUTANTS])
def test_real_module_passes_and_mutant_fails(name: str, path: Path, old: str, new: str, probe: Any) -> None:
    real = sleep if path == SLEEP_SRC else render_daily
    assert probe(real) is True, f"probe must hold for the real module ({name})"
    assert not holds(probe, mutant(path, old, new)), f"mutant {name} survived"


def test_probe_for_words_trigger_holds_on_real_module() -> None:
    assert probe_words_trigger_without_notes_echo(sleep) is True
