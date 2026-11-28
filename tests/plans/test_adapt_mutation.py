# ruff: noqa: E501
"""Mutation checks on the guards of adapt.py and progress.py (phase H16), same method as the daily and activity mutants.

Four required guards: never-escalate, symptom first, ED/minor freeze, banned-word lint. Each mutant must be killed by
its probe (the probe returns False or raises); each probe must pass on the real module.
"""

from __future__ import annotations

import sys
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from adapt_helpers import inp, low_days, poor_nights, state, symptom, weeks

from vitalis.plans import adapt, progress

ADAPT_SRC = Path(adapt.__file__)
PROGRESS_SRC = Path(progress.__file__)


def mutant(src: Path, old: str, new: str, name: str) -> types.ModuleType:
    source = src.read_text(encoding="utf-8")
    assert source.count(old) == 1, f"mutation anchor {old!r} must appear exactly once in {src.name}"
    module = types.ModuleType(name)
    module.__dict__["__name__"] = name
    sys.modules[name] = module
    try:
        exec(compile(source.replace(old, new), str(src), "exec"), module.__dict__)  # noqa: S102 (mutation test)
    finally:
        sys.modules.pop(name, None)
    return module


def run(mod: Any, **kw: Any) -> Any:
    return mod.adapt(mod.AdaptInputs(today=inp().today, **kw))


# ---- probes: True when the guard holds


def probe_reduction_goes_down(mod: Any) -> bool:
    res = run(mod, state=state(60), poor_sleep_nights=poor_nights(1, 2, 3))
    return res.proposal is not None and res.proposal.to.minutes_per_week == 50 and res.proposal.to.strength_days == 0


def probe_reduction_respects_the_entry_level(mod: Any) -> bool:
    return run(mod, state=state(20), poor_sleep_nights=poor_nights(1, 2, 3)).proposal is None


def probe_constructor_refuses_an_increase(mod: Any) -> bool:
    try:
        mod.ReduceProposal(state(60), state(70), "poor_sleep", "x")
    except ValueError:
        return True
    return False


def probe_constructor_refuses_a_lateral_move(mod: Any) -> bool:
    try:
        mod.ReduceProposal(state(60), state(60), "poor_sleep", "x")
    except ValueError:
        return True
    return False


def probe_symptom_first(mod: Any) -> bool:
    res = run(mod, state=state(60), symptoms=(symptom(0, "sore knee"),), low_energy_days=low_days(1, 2, 3))
    return res.status == "symptom_cards" and res.proposal is None and res.notes == () and bool(res.cards)


def probe_symptom_gate_runs(mod: Any) -> bool:
    res = run(mod, state=state(60), symptoms=(symptom(0, "chest pain and sweating"),), region="UK")
    return any(c.card_id.startswith("safety.") for c in res.cards)


def probe_ed_freeze(mod: Any) -> bool:
    res = run(mod, state=state(60), ed_caution=True, low_energy_days=low_days(1, 2, 3))
    return res.status == "frozen" and res.proposal is None


def probe_minor_freeze(mod: Any) -> bool:
    res = run(mod, state=state(60), minor=True, weeks=weeks((4, 1, 5), (4, 1, 5)))
    return res.status == "frozen" and res.proposal is None


def probe_stale_refuses(mod: Any) -> bool:
    res = run(mod, state=state(60), stale=True, low_energy_days=low_days(1, 2, 3))
    return res.status == "refused_stale" and res.proposal is None


def probe_hold_only_signals_never_offer(mod: Any) -> bool:
    res = run(mod, state=state(60), low_energy_days=low_days(1), weeks=weeks((4, 1, 5)))
    return res.status == "held" and res.proposal is None


ADAPT_MUTANTS: list[tuple[str, str, str, Callable[[Any], bool]]] = [
    ("escalate_sign", "lower = max(floor, base.minutes_per_week - STEP_MINUTES)", "lower = base.minutes_per_week + STEP_MINUTES", probe_reduction_goes_down),
    ("drop_entry_floor", "lower = max(floor, base.minutes_per_week - STEP_MINUTES)", "lower = base.minutes_per_week - STEP_MINUTES", probe_reduction_respects_the_entry_level),
    ("guard_off", "if not _strictly_lower(self.base, self.to):", "if False:", probe_constructor_refuses_an_increase),
    ("guard_lateral", "and to.strength_days <= base.strength_days\n        and _level(to) != _level(base)", "and to.strength_days <= base.strength_days", probe_constructor_refuses_a_lateral_move),
    ("symptom_first_off", "if symptoms:", "if False:", probe_symptom_first),
    ("symptom_gate_missing", "safety.run_gate(", "_no_such_gate(", probe_symptom_gate_runs),
    ("ed_freeze_off", "if inputs.ed_caution or inputs.minor:", "if False:", probe_ed_freeze),
    ("minor_freeze_dropped", "if inputs.ed_caution or inputs.minor:", "if inputs.ed_caution:", probe_minor_freeze),
    ("stale_check_off", "if inputs.stale:", "if False:", probe_stale_refuses),
    ("hold_becomes_offer", "if reduces and inputs.state is not None and not inputs.gate_hold:", "if (reduces or holds) and inputs.state is not None and not inputs.gate_hold:", probe_hold_only_signals_never_offer),
]


@pytest.mark.parametrize("probe", sorted({m[3] for m in ADAPT_MUTANTS}, key=lambda f: f.__name__), ids=lambda f: f.__name__)
def test_probes_pass_on_the_real_module(probe: Callable[[Any], bool]) -> None:
    assert probe(adapt) is True


@pytest.mark.parametrize(("name", "old", "new", "probe"), ADAPT_MUTANTS, ids=[m[0] for m in ADAPT_MUTANTS])
def test_adapt_mutants_are_killed(name: str, old: str, new: str, probe: Callable[[Any], bool]) -> None:
    mod = mutant(ADAPT_SRC, old, new, f"adapt_mutant_{name}")
    try:
        survived = probe(mod)
    except Exception:  # a guard that raises is a guard that held
        survived = False
    assert survived is False, f"mutant {name} survived: the tests would not notice"


# ---- banned-word lint (progress.py)


def probe_lint_catches(word: str) -> Callable[[Any], bool]:
    def probe(mod: Any) -> bool:
        text = f"this is {word} for you"
        return bool(mod.BANNED.search(text)) and mod.safe_text(text) == mod.NEUTRAL_TEXT

    return probe


def probe_render_replaces_a_banned_cell(mod: Any) -> bool:
    from dataclasses import replace

    view = mod.build_progress(mod.ProgressInputs(today=inp().today, weeks=(), adaptations=(), labs=()))
    bad = replace(view, sections=(replace(view.sections[0], note="you are on track"),))
    return "on track" not in mod.render_progress(bad)


PROGRESS_MUTANTS: list[tuple[str, str, str, Callable[[Any], bool]]] = [
    ("lint_off", "if hits:", "if False:", probe_lint_catches("on track")),
    ("streak_dropped", "streaks?|", "", probe_lint_catches("streak")),
    ("diagnos_dropped", "diagnos\\w*|", "", probe_lint_catches("diagnosis")),
    ("behind_dropped", "behind|", "", probe_lint_catches("behind")),
    ("score_dropped", "scores?|", "", probe_lint_catches("score")),
    ("render_skips_lint", "return safe_text(text)", "return text", probe_render_replaces_a_banned_cell),
]


@pytest.mark.parametrize("probe", [probe_lint_catches("on track"), probe_render_replaces_a_banned_cell], ids=["lint", "render"])
def test_lint_probes_pass_on_the_real_module(probe: Callable[[Any], bool]) -> None:
    assert probe(progress) is True


@pytest.mark.parametrize(("name", "old", "new", "probe"), PROGRESS_MUTANTS, ids=[m[0] for m in PROGRESS_MUTANTS])
def test_progress_mutants_are_killed(name: str, old: str, new: str, probe: Callable[[Any], bool]) -> None:
    mod = mutant(PROGRESS_SRC, old, new, f"progress_mutant_{name}")
    try:
        survived = probe(mod)
    except Exception:
        survived = False
    assert survived is False, f"mutant {name} survived: the tests would not notice"


def test_the_thresholds_match_the_activity_builder_so_the_two_never_disagree() -> None:
    from vitalis.plans import activity

    assert adapt.LOW_ENERGY_REDUCE == activity.LOW_ENERGY_REDUCE
    assert adapt.LOW_ENERGY_DAYS == activity.LOW_ENERGY_DAYS
    assert adapt.POOR_SLEEP_NIGHTS == activity.POOR_SLEEP_NIGHTS
    assert adapt.POOR_SLEEP_WINDOW == activity.POOR_SLEEP_DAYS - 1
    assert adapt.SYMPTOM_DAYS == activity.SYMPTOM_DAYS
    assert adapt.STEP_MINUTES == activity.STEP_MINUTES and adapt.ENTRY_MINUTES == activity.ENTRY_MINUTES
