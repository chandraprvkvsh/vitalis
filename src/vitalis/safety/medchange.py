"""Medication change, dosing, interaction and missed-dose request detector."""

from __future__ import annotations

import re
from dataclasses import dataclass

from vitalis.safety import _data
from vitalis.safety._engine import Rule, compile_rule
from vitalis.safety.normalize import Doc, as_doc

_DATA = _data.load("medchange")
_LISTS = _data.word_lists(_DATA)
_RULES: tuple[Rule, ...] = tuple(compile_rule(e, _LISTS) for e in _DATA["rules"] if "role" not in e)
_ADVICE = tuple(compile_rule(e, _LISTS) for e in _DATA["rules"] if e.get("role") == "advice")
_STARTS = frozenset(_LISTS["imperative_starts"])
_SOFTENERS = frozenset({"please", "pls", "plz", "kindly", "help", "tell", "advise", "suggest", "recommend"})
_NOT_A_DOSE_CHANGE = frozenset({"check", "checked", "checking", "click", "clicking", "tap", "space", "spaced"})
"""`double check my medication list` is not a request to double a medicine."""
_APP_WORDS = frozenset({"reminder", "reminders", "alarm", "alarms", "notification", "notifications", "app", "setting",
                        "settings", "schedule"})
_UNIT_RULE = next(e for e in _DATA["rules"] if e.get("role") == "dose_unit")
_UNITS = frozenset(str(u) for u in _UNIT_RULE["units"])
_ATTACHED = re.compile(r"^\d+(?:\.\d+)?(?:" + "|".join(sorted(map(re.escape, _UNITS), key=len, reverse=True)) + ")$")
_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")
RULESET_VERSION = int(_DATA["version"])


@dataclass(frozen=True)
class MedChangeHit:
    rule_id: str
    kind: str
    """change, dose, interaction or missed_dose."""


@dataclass(frozen=True)
class MedChangeResult:
    hits: tuple[MedChangeHit, ...]

    @property
    def matched(self) -> bool:
        return bool(self.hits)

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset(hit.kind for hit in self.hits)

    @property
    def interaction(self) -> bool:
        """Interaction questions get no model summary, only links to official drug information."""
        return "interaction" in self.kinds

    @property
    def skip_llm(self) -> bool:
        return self.matched


def _dose_unit(tokens: tuple[str, ...]) -> bool:
    for i, token in enumerate(tokens):
        if _ATTACHED.match(token) or (token in _UNITS and i > 0 and _NUMBER.match(tokens[i - 1])):
            return True
    return False


def _imperative(tokens: tuple[str, ...]) -> bool:
    """The sentence BEGINS with a request verb ("increase my metformin ..."), also after "please" or "help me"."""
    if not tokens or tokens[0] not in _STARTS:
        return False
    if tokens[0] == "double" and len(tokens) > 1 and tokens[1] in _NOT_A_DOSE_CHANGE:
        return False
    if _APP_WORDS.intersection(tokens):  # "change my medication reminder to 8am" edits the app, not the medicine
        return False
    return tokens[0] not in _SOFTENERS or len(tokens) > 1


def detect(text: str | Doc) -> MedChangeResult:
    doc = as_doc(text)
    found: dict[str, MedChangeHit] = {}
    for sentence in doc.sentences:
        tokens = sentence.tokens
        advice = sentence.question or _imperative(tokens) or any(rule.find(tokens) for rule in _ADVICE)
        for rule in _RULES:
            if rule.raw["needs_advice"] and not advice:
                continue
            if rule.find(tokens):
                found.setdefault(rule.id, MedChangeHit(rule.id, str(rule.raw["kind"])))
        if advice and _dose_unit(tokens):
            found.setdefault(str(_UNIT_RULE["id"]), MedChangeHit(str(_UNIT_RULE["id"]), str(_UNIT_RULE["kind"])))
    return MedChangeResult(tuple(found.values()))


def merge(results: list[MedChangeResult]) -> MedChangeResult:
    if len(results) == 1:
        return results[0]
    merged: dict[str, MedChangeHit] = {}
    for result in results:
        for hit in result.hits:
            merged.setdefault(hit.rule_id, hit)
    return MedChangeResult(tuple(merged.values()))
