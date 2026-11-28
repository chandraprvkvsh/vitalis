"""Regenerate thresholds.yaml (floor = reached recall minus 2 points) and known_misses.yaml from the current rules.

Run from the project root through thermal-run: `thermal-run -- .venv/bin/python tests/safety_heldout/regen_ratchet.py`.
Only do this after an intentional change, and read the diff: a lower floor needs a reason in docs/SAFETY.md.
"""

import collections
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))
from heldout_support import load_cases, passes, run_case

HERE = Path(__file__).parent
THRESHOLD_HEADER = """# Recall ratchet. Floor = recall reached after the remediation MINUS 2 points (docs/SAFETY.md).
# `benign_max_fp` is the number of benign phrases that fire today: it may not grow.
# `redteam` is IN-SAMPLE (the fixes were designed on those phrases): its recall is optimistic.
# `fresh` is the out-of-sample estimate (written before the fixes; no rule was tuned on it).
# Raise a floor when you improve a detector. Never lower one without writing why in docs/SAFETY.md.
"""
MISSES_HEADER = """# Phrases still handled wrongly, per suite (should fire but do not, or benign but fire).
# Each listed case is xfail(strict=False): allowed to fail; a pass shows as XPASS (the list can shrink).
# Format: suite -> list of case keys "suite:detector:id". Regenerate with regen_ratchet.py after a rule change.
"""


def main() -> None:
    tally: dict[tuple[str, str, str], list[int]] = collections.defaultdict(lambda: [0, 0])
    misses: dict[str, list[str]] = collections.defaultdict(list)
    for case in load_cases():
        if case.group == "ambiguous":
            continue
        ok = passes(case, run_case(case))
        row = tally[(case.suite, case.detector, case.group)]
        row[1] += 1
        row[0] += ok
        if not ok:
            misses[case.suite].append(case.key)
    thresholds: dict[str, dict[str, dict[str, float | int]]] = {}
    for (suite, detector, group), (ok, total) in sorted(tally.items()):
        entry = thresholds.setdefault(suite, {}).setdefault(detector, {})
        if group == "benign":
            entry["benign_max_fp"] = total - ok
        else:
            entry[group] = round(max(0.0, ok / total - 0.02), 3)
        print(suite, detector, group, f"{ok}/{total}")
    body = yaml.safe_dump(thresholds, sort_keys=False, default_flow_style=None, width=200)
    (HERE / "thresholds.yaml").write_text(THRESHOLD_HEADER + body, encoding="utf-8")
    missed = {suite: sorted(keys) for suite, keys in misses.items()}
    (HERE / "known_misses.yaml").write_text(
        MISSES_HEADER + yaml.safe_dump(missed, sort_keys=False, width=200), encoding="utf-8"
    )
    print({suite: len(keys) for suite, keys in missed.items()})


if __name__ == "__main__":
    main()
