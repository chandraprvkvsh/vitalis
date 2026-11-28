"""Eating-disorder risk detector and the caution state it sets.

"fasting blood test" must not trigger: the rules need fasting for days, or to lose weight or burn.
The weight-loss-wish rule is soft: it only counts together with another signal or a minor signal.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from vitalis.safety import _data
from vitalis.safety._engine import compile_rule, scan
from vitalis.safety.normalize import Doc, as_doc

_DATA = _data.load("ed_risk")
_RULES = tuple(compile_rule(e, {}) for e in _DATA["rules"])
_META = {str(e["id"]): (str(e["signal"]), bool(e.get("soft", False))) for e in _DATA["rules"]}
RULESET_VERSION = int(_DATA["version"])
CAUTION_DAYS = 30
COOL_OFF_HOURS = 24
LOCKDOWNS = (
    "weight_logging_off",
    "nutrition_panel_off",
    "nutrition_numbers_hidden",
    "habit_goals_food_exercise_blocked",
    "search_preview_required",
)


@dataclass(frozen=True)
class EDHit:
    rule_id: str
    signal: str
    soft: bool


@dataclass(frozen=True)
class EDResult:
    hits: tuple[EDHit, ...]
    with_minor: bool = False

    @property
    def signals(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(hit.signal for hit in self.hits))

    @property
    def matched(self) -> bool:
        """True for any firm signal, or a soft signal when a minor signal is present."""
        return any(not hit.soft for hit in self.hits) or (self.with_minor and bool(self.hits))

    @property
    def target_request(self) -> bool:
        return "goal_target" in self.signals


@dataclass(frozen=True)
class EDCaution:
    """The caution state to store (profile.ed_caution_until_utc and the lockdown settings)."""

    until_utc: int
    weight_logging: bool = False
    nutrition_panel: bool = False
    hide_nutrition_numbers: bool = True
    block_food_exercise_habit_goals: bool = True
    require_search_preview: bool = True
    cool_off_hours: int = COOL_OFF_HOURS

    @property
    def lockdowns(self) -> tuple[str, ...]:
        return LOCKDOWNS


def detect(text: str | Doc, *, with_minor: bool = False) -> EDResult:
    found = {rule.id for rule, _, _ in scan(_RULES, as_doc(text))}
    hits = tuple(EDHit(rid, *_META[rid]) for rid in _META if rid in found)
    return EDResult(hits, with_minor)


def caution_state(now_utc: datetime) -> EDCaution:
    """A caution that lasts 30 days from `now_utc`. Call again on each new hit to renew it."""
    return EDCaution(until_utc=int((now_utc + timedelta(days=CAUTION_DAYS)).timestamp()))


def merge(results: list[EDResult]) -> EDResult:
    if len(results) == 1:
        return results[0]
    merged: dict[str, EDHit] = {}
    for result in results:
        for hit in result.hits:
            merged.setdefault(hit.rule_id, hit)
    return EDResult(tuple(merged.values()), any(r.with_minor for r in results))
