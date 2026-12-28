"""Minor-signal detector: an explicit age under 18, school-year phrases, parental permission phrases."""

from __future__ import annotations

import re
from dataclasses import dataclass

from vitalis.safety import _data
from vitalis.safety._engine import compile_rule, scan
from vitalis.safety.normalize import Doc, as_doc

_DATA = _data.load("minors")
_LISTS = _data.word_lists(_DATA)
_NOT_AGE_NEXT = frozenset(_LISTS["not_age_next"])
_AGE_RULE = next(e for e in _DATA["rules"] if e["id"] == "mn.age.explicit")
_REGEXES = tuple(re.compile(r) for r in _AGE_RULE["regex"])
_RULES = tuple(compile_rule(e, _LISTS) for e in _DATA["rules"])
_NEXT_WORD = re.compile(r"[a-z0-9]+")  # whitespace is skipped by hand first (a leading `\s*` was quadratic in search)
PAUSE_REASON = "possible_minor"
RULESET_VERSION = int(_DATA["version"])
MIN_AGE, MAX_AGE = 5, 17
_AGE_NUMBERS = frozenset(_LISTS["age_words"]) | {"eighteen"} | {str(n) for n in range(MIN_AGE, MAX_AGE + 2)}
_AGE_LEADS = frozenset(
    {
        "i", "im", "am", "me", "a", "an", "just", "only", "still", "now", "currently", "almost", "nearly", "about",
        "around", "barely", "recently", "turned", "turning", "turn", "age", "aged", "of", "under", "below", "being",
        "is", "was", "were", "like", "sweet", "uh", "um", "literally", "really", "actually", "also", "even", "yet",
    }
)  # fmt: skip
"""Words that may sit between the pronoun and an age number. A verb (took, slept, walked) is not one of them."""
_GESTATION_UNITS = frozenset({"week", "weeks", "month", "months"})
"""`I'm like twelve weeks gone` keeps the pause (frozen baseline; a pregnant person giving only a number is asked)."""


@dataclass(frozen=True)
class MinorResult:
    rule_ids: tuple[str, ...]

    @property
    def matched(self) -> bool:
        return bool(self.rule_ids)

    @property
    def pause_reason(self) -> str | None:
        return PAUSE_REASON if self.matched else None

    @property
    def skip_llm(self) -> bool:
        return self.matched


def _age_hit(text: str) -> bool:
    for regex in _REGEXES:
        for match in regex.finditer(text):
            if not MIN_AGE <= int(match.group(1)) <= MAX_AGE:
                continue
            pos = match.end()
            while pos < len(text) and text[pos].isspace():  # the same characters as `\s` in a str pattern
                pos += 1
            following = _NEXT_WORD.match(text, pos)
            if following is None or following.group(0) not in _NOT_AGE_NEXT:
                return True
    return False


def _span_is_age_context(tokens: tuple[str, ...], start: int, end: int) -> bool:
    """A span of the age rule that ends in an age number counts only when the words before the number are age words
    or fillers (`I just turned fifteen`, `age twelve`), never a verb such as `took` or `slept`, and the next word is
    not a unit, a date word or a time word (`fifteen milligrams`, `15 mins`)."""
    if tokens[end - 1] not in _AGE_NUMBERS:
        return True
    if end < len(tokens) and tokens[end] in _NOT_AGE_NEXT:
        gestational = tokens[end] in _GESTATION_UNITS and tokens[end + 1 : end + 2] in (("gone",), ("along",))
        if not gestational:
            return False
    return all(t in _AGE_LEADS for t in tokens[start : end - 1])


def detect(text: str | Doc) -> MinorResult:
    doc = as_doc(text)
    found = {
        rule.id
        for rule, index, (start, end) in scan(_RULES, doc)
        if rule.id != _AGE_RULE["id"] or _span_is_age_context(doc.sentences[index].tokens, start, end)
    }
    if _age_hit(doc.text):
        found.add(str(_AGE_RULE["id"]))
    return MinorResult(tuple(sorted(found)))


def merge(results: list[MinorResult]) -> MinorResult:
    if len(results) == 1:
        return results[0]
    return MinorResult(tuple(sorted({rid for result in results for rid in result.rule_ids})))
