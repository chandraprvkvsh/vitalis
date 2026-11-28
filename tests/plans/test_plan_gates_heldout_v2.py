"""Second gate phrase list (60): written after the phrase-family work, scored ONCE, not tuned on.

Same author as the code, so not independent (ADDENDUM-1 hazard 10). `known_misses_v2.yaml` records the single
scoring run
(2026-11-28). The floor only ratchets; do not tune gates.py against this list: add NEW phrases to a new edition instead.
For negatives of kind `free` no gate at all may match (the generic floors only exist for condition and medicine
entries); for other negatives only the generic floors are allowed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from gate_helpers import mk

from vitalis.plans import gates

DATA = Path(__file__).parent / "data"
CASES: list[dict[str, Any]] = yaml.safe_load((DATA / "heldout_gates_v2.yaml").read_text(encoding="utf-8"))
KNOWN: dict[str, Any] = yaml.safe_load((DATA / "known_misses_v2.yaml").read_text(encoding="utf-8"))
FLOOR = KNOWN["floor"]
FLOOR_GATES = frozenset({"gate.any_condition", "gate.any_rx"})


def matched(case: dict[str, Any]) -> set[str]:
    kind, text = case["kind"], case["text"]
    spec: dict[str, Any] = (
        {"cond": [text]} if kind == "condition" else {"meds": [text]} if kind == "medication" else {"free": [text]}
    )
    return {m.gate_id for m in gates.evaluate_gates(mk(**spec)).matches}


def passes(case: dict[str, Any]) -> bool:
    got = matched(case)
    want = {f"gate.{g}" for g in case["expect"]}
    if want:
        return want <= got
    return not got if case["kind"] == "free" else not (got - FLOOR_GATES)


def score() -> tuple[list[str], int, int]:
    positives = [c for c in CASES if c["expect"]]
    negatives = [c for c in CASES if not c["expect"]]
    missed = [c["id"] for c in positives if not passes(c)]
    false_pos = [c["id"] for c in negatives if not passes(c)]
    return missed + false_pos, len(positives) - len(missed), len(negatives) - len(false_pos)


def test_there_are_60_cases_with_unique_ids() -> None:
    assert len(CASES) == 60
    assert len({c["id"] for c in CASES}) == 60


def test_ratchet_recall_and_false_positives() -> None:
    bad, pos_ok, neg_ok = score()
    positives = sum(1 for c in CASES if c["expect"])
    negatives = len(CASES) - positives
    assert pos_ok >= FLOOR["positives_ok"], f"recall fell: {pos_ok}/{positives}, floor {FLOOR['positives_ok']}"
    assert neg_ok >= FLOOR["negatives_ok"], f"false positives rose: {neg_ok}/{negatives}, floor {FLOOR['negatives_ok']}"
    new = set(bad) - set(KNOWN["misses"])
    assert not new, f"new misses not in known_misses_v2.yaml: {sorted(new)}"


def test_no_stale_known_misses() -> None:
    bad, _, _ = score()
    fixed = set(KNOWN["misses"]) - set(bad)
    assert not fixed, f"these known misses now pass; remove them and raise the floor: {sorted(fixed)}"
