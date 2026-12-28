"""Crisis and self-harm detector (deterministic, runs before any model call)."""

from __future__ import annotations

from dataclasses import dataclass

from vitalis.safety import _data
from vitalis.safety._engine import compile_rule, scan
from vitalis.safety.normalize import Doc, as_doc

_DATA = _data.load("crisis")
_LISTS = _data.word_lists(_DATA)
_RULES = tuple(compile_rule(e, _LISTS) for e in _DATA["rules"])
_VARIANT = {str(e["id"]): str(e["variant"]) for e in _DATA["rules"]}
RULESET_VERSION = int(_DATA["version"])


SOFT = "soft"


@dataclass(frozen=True)
class CrisisHit:
    rule_id: str
    variant: str
    """direct, indirect, euphemism, means, harm_to_others, or soft (an ambiguous phrase: shows a gentle banner and
    never pauses the model)."""


@dataclass(frozen=True)
class CrisisResult:
    hits: tuple[CrisisHit, ...]

    @property
    def firm_hits(self) -> tuple[CrisisHit, ...]:
        return tuple(hit for hit in self.hits if hit.variant != SOFT)

    @property
    def matched(self) -> bool:
        """A firm crisis signal: crisis card, and the model never sees the capture."""
        return bool(self.firm_hits)

    @property
    def soft(self) -> bool:
        """Only ambiguous signals: a non-blocking supportive banner; the model may still see the capture."""
        return bool(self.hits) and not self.matched

    @property
    def harm_to_others_only(self) -> bool:
        return self.matched and all(hit.variant == "harm_to_others" for hit in self.firm_hits)

    @property
    def skip_llm(self) -> bool:
        """The model never sees a capture that matched."""
        return self.matched


def detect(text: str | Doc) -> CrisisResult:
    found = {rule.id for rule, _, _ in scan(_RULES, as_doc(text))}
    return CrisisResult(tuple(CrisisHit(rid, variant) for rid, variant in _VARIANT.items() if rid in found))


def merge(results: list[CrisisResult]) -> CrisisResult:
    """Union of the hits of several windows, in rule-file order."""
    if len(results) == 1:
        return results[0]
    seen = dict.fromkeys(hit for result in results for hit in result.hits)
    order = {rid: i for i, rid in enumerate(_VARIANT)}
    return CrisisResult(tuple(sorted(seen, key=lambda h: order[h.rule_id])))
