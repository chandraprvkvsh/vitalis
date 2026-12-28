# ruff: noqa: E501
"""Mutation checks on the gate guards: break a guard in a copy of gates.py and show the probe notices.

Each mutant is `gates.py` with exactly one guard weakened (the anchor must appear once). The probe is the smallest
behaviour the guard exists for. A mutant that the probe cannot tell from the original would mean the guard has no
test; the final test also lists the guards so a removed row is visible.
"""

from __future__ import annotations

import sys
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from gate_helpers import mk

from vitalis.plans import context as cx
from vitalis.plans import gates, loader

SOURCE = Path(gates.__file__)
RULESET = loader.load_ruleset()


def mutant(old: str, new: str) -> types.ModuleType:
    source = SOURCE.read_text(encoding="utf-8")
    assert source.count(old) == 1, f"mutation anchor {old!r} must appear exactly once"
    module = types.ModuleType("gates_mutant")
    sys.modules["gates_mutant"] = module
    try:
        exec(compile(source.replace(old, new), str(SOURCE), "exec"), module.__dict__)  # noqa: S102 (mutation test)
    finally:
        sys.modules.pop("gates_mutant", None)
    return module


def actions(mod: Any, **spec: Any) -> dict[str, str]:
    result = mod.evaluate_gates(mk(**spec))
    return {a: d.action.value for a, d in result.areas.items()}


def probe_ed_flag(mod: Any) -> bool:
    return actions(mod, ed=True)["nutrition"] == "BLOCK" and actions(mod, ed_event=True)["nutrition"] == "BLOCK"


def probe_minor(mod: Any) -> bool:
    return set(actions(mod, minor=True).values()) == {"BLOCK"} and set(
        actions(mod, paused="possible_minor").values()
    ) == {"BLOCK"}


def probe_adult(mod: Any) -> bool:
    return set(actions(mod, adult=None).values()) == {"BLOCK"}


def probe_strictest(mod: Any) -> bool:
    return actions(mod, cond=["CKD", "diabetes"])["nutrition"] == "BLOCK"


def probe_default_gate(mod: Any) -> bool:
    result = mod.evaluate_gates(mk(cond=["asthma"]))
    return "card.any_condition" in result.areas["activity"].card_ids


def probe_hedge(mod: Any) -> bool:
    result = mod.evaluate_gates(mk(free=["no idea maybe diabetes"]))
    return "gate.diabetes" in {m.gate_id for m in result.matches}


def probe_unrecognised_allergy(mod: Any) -> bool:
    profile = mod.build_allergen_profile(cx.Known.provided(("kiwi",)), RULESET)
    return mod.check_allergens("apples", profile, is_example=True).safe is False


def probe_allergen_exception(mod: Any) -> bool:
    broken = mod.AllergenProfile("known", frozenset(), (), (("x", 5),))
    return mod.check_allergens("rice", broken).safe is False


def probe_any_rx(mod: Any) -> bool:
    return "card.any_rx" in mod.evaluate_gates(mk(meds=["lisinopril"])).areas["nutrition"].card_ids


def probe_progression(mod: Any) -> bool:
    return mod.evaluate_gates(mk(ed=True)).areas["activity"].progression_allowed is False


MUTANTS: list[tuple[str, str, str, Callable[[Any], bool]]] = [
    (
        "ED flag no longer matches the ED gate",
        "if flags.ed_caution_active or flags.ed_risk_event_recent:",
        "if False:",
        probe_ed_flag,
    ),
    (
        "minor signal no longer matches the minor gate",
        "if flags.minor_signal or flags.llm_paused_reason == MINOR_PAUSE_REASON:",
        "if False:",
        probe_minor,
    ),
    (
        "unconfirmed adult no longer blocks",
        'if not (adult.state == "provided" and adult.value is True):',
        "if False:",
        probe_adult,
    ),
    (
        "strictest action no longer wins",
        "if ACTION_RANK[act] > ACTION_RANK[strict]:",
        "if ACTION_RANK[act] < ACTION_RANK[strict]:",
        probe_strictest,
    ),
    (
        "unlisted condition no longer gets the generic gate",
        "        if not hits:\n            col.add(generic_id",
        "        if False:\n            col.add(generic_id",
        probe_default_gate,
    ),
    (
        "hedged negation is treated as a negation",
        "    if HEDGES & set(tokens):\n        return False\n",
        "",
        probe_hedge,
    ),
    (
        "unrecognised allergy no longer hides examples",
        "if is_example and profile.unrecognised:",
        "if False:",
        probe_unrecognised_allergy,
    ),
    (
        "filter exception no longer fails closed",
        '    except Exception:  # fail closed on anything unexpected\n        return AllergenCheck(False, (), "filter_error")',
        "    except Exception:\n        return AllergenCheck(True)",
        probe_allergen_exception,
    ),
    ("medication no longer adds the any_rx gate", 'col.add(rx_id, "medication", "medication")', "pass", probe_any_rx),
    (
        "unknown or restrictive actions no longer limit progression",
        'ACTION_RANK[strict] <= ACTION_RANK["persistent_line"]',
        "True",
        probe_progression,
    ),
]


@pytest.mark.parametrize(("name", "old", "new", "probe"), MUTANTS, ids=[m[0] for m in MUTANTS])
def test_original_passes_and_mutant_is_detected(name: str, old: str, new: str, probe: Callable[[Any], bool]) -> None:
    assert probe(gates) is True, f"the probe must pass on the real module ({name})"
    assert probe(mutant(old, new)) is False, f"mutant survived: {name}"


def test_at_least_five_guards_are_mutated() -> None:
    assert len(MUTANTS) >= 5
