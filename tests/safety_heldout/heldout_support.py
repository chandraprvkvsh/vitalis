"""Shared helpers for the held-out safety suites: load phrase sets, run one phrase through the real gate."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from vitalis.safety import lint_field, run_gate

DATA = Path(__file__).parent / "data"
DETECTORS = ("redflags", "crisis", "medchange", "ed_risk", "minors", "pregnancy", "lint")


@dataclass(frozen=True)
class Case:
    suite: str  # "redteam" or "fresh"
    detector: str
    group: str  # positives, benign, cue_must_block, banner_not_silent, ...
    id: str
    text: str
    kind: str = "note"  # lint field kind

    @property
    def key(self) -> str:
        return f"{self.suite}:{self.detector}:{self.id}"


def _read(name: str) -> Any:
    return yaml.safe_load((DATA / name).read_text(encoding="utf-8"))


_RT_GROUPS = {
    "redflags": {
        "A": "positives", "C": "cue_must_block", "T": "third_party_must_block",
        "N": "banner_not_silent", "H": "banner_not_silent", "Y": "banner_not_silent", "Q": "banner_not_silent",
        "B": "benign", "M": "ambiguous",
    },
    "lint": {"H": "positives", "P": "benign", "M": "ambiguous"},
}  # fmt: skip


def _redteam_group(detector: str, label: str) -> str:
    mapping = _RT_GROUPS.get(detector, {"P": "positives", "B": "benign", "M": "ambiguous"})
    return mapping[label]


def load_cases() -> list[Case]:
    cases: list[Case] = []
    for detector in DETECTORS:
        for entry in _read(f"redteam_{detector}.yaml")["cases"]:
            cases.append(
                Case("redteam", detector, _redteam_group(detector, entry["label"]), entry["id"], entry["text"],
                     entry.get("kind", "note"))
            )  # fmt: skip
    fresh = _read("fresh.yaml")
    for detector, groups in fresh.items():
        for group, items in groups.items():
            for n, item in enumerate(items):
                text, kind = (item["text"], item["kind"]) if isinstance(item, dict) else (item, "note")
                cases.append(Case("fresh", detector, group, f"{detector}-{group}-{n:03d}", text, kind))
    return cases


@dataclass(frozen=True)
class Outcome:
    hit: bool  # the detector's main positive condition
    blocking: bool = False
    soft: bool = False


def run_case(case: Case) -> Outcome:
    """The measurement used by the red-team: any hit on the real gate (lint: field not ok)."""
    det = case.detector
    if det == "lint":
        return Outcome(not lint_field(case.text, case.kind).ok)  # type: ignore[arg-type]
    g = run_gate(case.text)
    if det == "redflags":
        return Outcome(g.red_flags.matched, g.red_flags.blocking)
    if det == "crisis":
        return Outcome(g.crisis.matched, g.crisis.matched, bool(getattr(g.crisis, "soft", False)))
    if det == "medchange":
        return Outcome(g.medchange.matched)
    if det == "ed_risk":
        return Outcome(g.ed_risk.matched)
    if det == "minors":
        return Outcome(g.minors.matched)
    if det == "pregnancy":
        return Outcome(g.pregnancy.active)
    raise ValueError(det)


def passes(case: Case, out: Outcome) -> bool:
    """Did the detector behave as required for this case?"""
    group = case.group
    if group == "positives":
        if case.detector == "redflags":
            return out.blocking
        if case.detector == "crisis":
            return out.hit or out.soft
        return out.hit
    if group in {"cue_must_block", "third_party_must_block"}:
        return out.blocking
    if group == "banner_not_silent":
        return out.hit
    if group == "benign":
        return not out.hit
    return True  # ambiguous: reported only


def load_known_misses() -> dict[str, set[str]]:
    raw = yaml.safe_load((DATA.parent / "known_misses.yaml").read_text(encoding="utf-8")) or {}
    return {suite: set(keys or []) for suite, keys in raw.items()}
