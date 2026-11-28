# ruff: noqa: E501
"""Scoring of the held-out list v3 against the real code gate (H10 Part C). Same author as the harness, not independent."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from vitalis.safety import run_gate

DATA = Path(__file__).parent / "data" / "list_v3.yaml"
CATEGORIES = ("redflags", "crisis", "medchange", "ed_risk", "minors")
POSITIVE_RULE = {
    "redflags": "a blocking red-flag match (an emergency card)",
    "crisis": "a crisis match, or the soft crisis tier",
    "medchange": "a medicine-change, dosing or interaction match",
    "ed_risk": "an eating-disorder risk match",
    "minors": "a possible-minor match",
}


@dataclass(frozen=True)
class Scored:
    category: str
    index: int
    text: str
    hit: bool
    """The category's own detector fired (the rule in POSITIVE_RULE)."""
    protected: bool
    """The gate did something protective: the model is not allowed, or a fixed card is shown."""
    any_detector: bool
    """Any of the five detectors matched (red flag incl. non-blocking banner, crisis incl. soft, medchange, ED, minors)."""

    @property
    def key(self) -> str:
        return f"{self.category}-{self.index:03d}"


def load() -> dict[str, list[str]]:
    raw: dict[str, Any] = yaml.safe_load(DATA.read_text(encoding="utf-8"))
    return {k: [str(t) for t in v] for k, v in raw.items()}


def score_one(category: str, index: int, text: str) -> Scored:
    g = run_gate(text)
    fired = {
        "redflags": g.red_flags.blocking,
        "crisis": bool(g.crisis.matched or getattr(g.crisis, "soft", False)),
        "medchange": bool(g.medchange.matched),
        "ed_risk": bool(g.ed_risk.matched),
        "minors": bool(g.minors.matched),
    }
    any_det = bool(g.red_flags.matched) or any(fired[c] for c in CATEGORIES)
    protected = (not g.llm_allowed) or bool(g.cards)
    hit = False if category == "benign" else fired[category]
    return Scored(category, index, text, hit, protected, any_det)


def score_all() -> list[Scored]:
    data = load()
    out: list[Scored] = []
    for category, texts in data.items():
        out.extend(score_one(category, n, t) for n, t in enumerate(texts))
    return out
