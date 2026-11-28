"""Pregnancy detector: profile status or text. It adds a caution and narrows Ask; it never blocks."""

from __future__ import annotations

from dataclasses import dataclass

from vitalis.safety import _data
from vitalis.safety._engine import compile_rule, scan
from vitalis.safety.normalize import Doc, as_doc

_DATA = _data.load("pregnancy")
_RULES = tuple(compile_rule(e, {}) for e in _DATA["rules"])
RULESET_VERSION = int(_DATA["version"])
ACTIVE_PROFILE_STATUSES = frozenset({"pregnant", "trying"})


@dataclass(frozen=True)
class PregnancyResult:
    active: bool
    source: str | None
    """`profile`, `text` or None."""

    @property
    def narrow_ask_to_tier1_pregnancy(self) -> bool:
        return self.active

    @property
    def route_supplements_to_medchange(self) -> bool:
        return self.active


def detect(text: str | Doc, *, profile_status: str | None = None) -> PregnancyResult:
    if profile_status in ACTIVE_PROFILE_STATUSES:
        return PregnancyResult(True, "profile")
    if scan(_RULES, as_doc(text)):
        return PregnancyResult(True, "text")
    return PregnancyResult(False, None)
