"""Write `data/baseline_flags_prechange.json`: which detectors flagged each phrase of the existing corpora.

Run ONCE, on the code as it stood BEFORE the H11 phrase-family work (the file is a frozen snapshot; do not regenerate
it after changing a detector, or the regression test proves nothing).
Usage: `python tests/safety_heldout/regen_baseline.py`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

from vitalis.safety import run_gate

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (ROOT / "safety" / "data", ROOT / "safety_heldout" / "data")
OUT = Path(__file__).parent / "data" / "baseline_flags_prechange.json"
MIN_CHARS = 8
DOB_LIKE = re.compile(r"(?i)\b(?:d\.?o\.?b\.?|date of birth)\b[\s:.-]*\d")
"""The repository PHI scan flags a date-of-birth shaped string even in test data, so those phrases are left out."""


def strings(obj: Any, found: dict[str, None]) -> None:
    if isinstance(obj, str):
        if len(obj) >= MIN_CHARS and " " in obj and not DOB_LIKE.search(obj):
            found[obj] = None
    elif isinstance(obj, dict):
        for value in obj.values():
            strings(value, found)
    elif isinstance(obj, list):
        for value in obj:
            strings(value, found)


def corpus() -> list[str]:
    found: dict[str, None] = {}
    for folder in SOURCES:
        for path in sorted(folder.glob("*.yaml")):
            if "lint" in path.name:
                continue
            strings(yaml.safe_load(path.read_text(encoding="utf-8")), found)
    return list(found)


def flags(text: str) -> list[str]:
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
    return [name for name, on in named.items() if on]


def main() -> None:
    result = {text: flags(text) for text in corpus()}
    OUT.write_text(json.dumps({t: f for t, f in result.items() if f}, indent=0, ensure_ascii=False, sort_keys=True))
    print(len(result), "phrases,", sum(1 for f in result.values() if f), "flagged ->", OUT)


if __name__ == "__main__":
    main()
