"""H11 (A): nothing the pre-change detectors flagged may become unflagged.

`data/baseline_flags_prechange.json` is a frozen snapshot (written by `regen_baseline.py` on the code BEFORE the phrase
family work) of which detectors flagged each phrase of every existing corpus: the red-team files, the fresh set, the
unit-test data files and held-out list v3. A detector that fired then must still fire now: recall may only rise.
Benign phrases that fired before are in the snapshot too, so this test never forces a fix of an old false positive;
`test_heldout.py` and `test_heldout_v3.py` carry the false-positive ratchets.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vitalis.safety import run_gate

BASELINE: dict[str, list[str]] = json.loads(
    (Path(__file__).parent / "data" / "baseline_flags_prechange.json").read_text(encoding="utf-8")
)


def now_flags(text: str) -> set[str]:
    g = run_gate(text)
    named = {
        "red_blocking": g.red_flags.blocking,
        "red_any": g.red_flags.matched,
        "crisis_firm": g.crisis.matched,
        "crisis_soft": bool(getattr(g.crisis, "soft", False)),
        "medchange": g.medchange.matched,
        "ed_risk": g.ed_risk.matched,
        "minors": g.minors.matched,
        "pregnancy": g.pregnancy.active,
    }
    return {k for k, on in named.items() if on}


def test_the_snapshot_is_large_enough_to_mean_something() -> None:
    assert len(BASELINE) > 800
    kinds = {f for flags in BASELINE.values() for f in flags}
    assert kinds >= {"red_blocking", "red_any", "crisis_firm", "medchange", "ed_risk", "minors", "pregnancy"}


@pytest.mark.parametrize("chunk", range(8))
def test_every_phrase_flagged_before_is_still_flagged(chunk: int) -> None:
    items = sorted(BASELINE.items())[chunk::8]
    lost: list[tuple[str, list[str]]] = []
    for text, before in items:
        gone = sorted(set(before) - now_flags(text))
        # a crisis phrase that was soft may now be firm (stronger); a soft flag is not lost then
        if "crisis_soft" in gone and "crisis_firm" in now_flags(text):
            gone.remove("crisis_soft")
        # a banner-only red flag may now block (stronger)
        if "red_any" in gone and "red_blocking" in now_flags(text):
            gone.remove("red_any")
        if gone:
            lost.append((text[:90], gone))
    assert not lost, lost
