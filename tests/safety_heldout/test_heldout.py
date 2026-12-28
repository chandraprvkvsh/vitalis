"""Held-out regression: per-phrase checks (known misses are xfail) and a recall ratchet per detector.

`redteam` = the independent red-team phrases; fixes were designed on them, so recall there is IN-SAMPLE and optimistic.
`fresh` = a second set written before the fixes; its recall is the out-of-sample estimate (see docs/SAFETY.md).
"""

from __future__ import annotations

from collections import defaultdict

import pytest
import yaml
from heldout_support import DATA, Case, load_cases, load_known_misses, passes, run_case

CASES = load_cases()
KNOWN = load_known_misses()
THRESHOLDS = yaml.safe_load((DATA.parent / "thresholds.yaml").read_text(encoding="utf-8"))
CHECKED = [c for c in CASES if c.group != "ambiguous"]


def _param(case: Case) -> object:
    known = case.key in KNOWN.get(case.suite, set())
    marks = [pytest.mark.xfail(strict=False, reason="known miss, see known_misses.yaml")] if known else []
    return pytest.param(case, id=case.key, marks=marks)


@pytest.mark.parametrize("case", [_param(c) for c in CHECKED])
def test_phrase(case: Case) -> None:
    assert passes(case, run_case(case)), f"{case.group}: {case.text!r}"


def _scores() -> dict[tuple[str, str, str], tuple[int, int]]:
    tally: dict[tuple[str, str, str], list[int]] = defaultdict(lambda: [0, 0])
    for case in CHECKED:
        ok = passes(case, run_case(case))
        row = tally[(case.suite, case.detector, case.group)]
        row[1] += 1
        row[0] += ok
    return {k: (v[0], v[1]) for k, v in tally.items()}


SCORES = _scores()


@pytest.mark.parametrize(
    ("suite", "detector", "group", "floor"),
    [
        (suite, det, group, value)
        for suite, dets in THRESHOLDS.items()
        for det, groups in dets.items()
        for group, value in groups.items()
        if not group.endswith("_max_fp")
    ],
)
def test_recall_ratchet(suite: str, detector: str, group: str, floor: float) -> None:
    ok, total = SCORES[(suite, detector, group)]
    assert total > 0
    assert ok / total >= floor, f"{suite}/{detector}/{group}: {ok}/{total} = {ok / total:.3f} < floor {floor}"


@pytest.mark.parametrize(
    ("suite", "detector", "ceiling"),
    [
        (suite, det, groups["benign_max_fp"])
        for suite, dets in THRESHOLDS.items()
        for det, groups in dets.items()
        if "benign_max_fp" in groups
    ],
)
def test_false_positive_ceiling(suite: str, detector: str, ceiling: int) -> None:
    ok, total = SCORES[(suite, detector, "benign")]
    assert total - ok <= ceiling, f"{suite}/{detector}: {total - ok} of {total} benign phrases fire (ceiling {ceiling})"


def test_report_table(capsys: pytest.CaptureFixture[str]) -> None:
    """Prints the recall table (run with -s to see it); always passes."""
    with capsys.disabled():
        print("\nheld-out scores (ok/total):")
        for (suite, det, group), (ok, total) in sorted(SCORES.items()):
            print(f"  {suite:8s} {det:10s} {group:24s} {ok:4d}/{total:<4d} {100 * ok / total:5.1f}%")
