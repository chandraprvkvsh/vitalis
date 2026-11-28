"""Emergency red-flag detector.

Acute hits block the capture (it is held; the user may still save it after the card). Negated, historical,
third-party-in-the-past, hypothetical and question variants show a non-blocking banner. Order of the checks in
`classify`: negation (clause-scoped, 4 tokens), then a recent-time marker (minutes, hours, now, just, today,
tonight, still, currently, ongoing) which forces acute, then a third party only with a past-tense cue, then
historical and hypothetical cues that sit within 4 tokens of the hit, then a question. A cue can lower a block to a
banner; nothing here can lower a hit to no banner. Everything uncertain blocks: a pasted clinical note ("HPI:",
"Patient reports") is a third party of unknown time, which blocks unless a past cue is near.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from vitalis.safety import _data
from vitalis.safety._engine import Rule, compile_rule
from vitalis.safety.normalize import Doc, Sentence, as_doc

Variant = Literal["acute", "negated", "historical", "third_party", "hypothetical", "question"]
NEGATION_WINDOW = 4
POST_WINDOW = 2
THIRD_PARTY_WINDOW = 6
CUE_WINDOW = 4
RECENT_MARKERS = frozenset(
    {"minutes", "minute", "hours", "hour", "now", "just", "today", "tonight", "still", "currently", "ongoing"}
)
PAST_CUES = frozenset({"had", "was", "were", "last", "ago", "yesterday", "previously", "once"})
NEG_NEEDS_FOLLOWER = frozenset({"never", "not"})
NEG_FOLLOWERS = frozenset({"have", "had", "any", "got", "feel"})

_DATA = _data.load("red_flags")
_LISTS = _data.word_lists(_DATA)
_NEG = frozenset(_LISTS["negation"])
_POST_NEG = frozenset(_LISTS["post_negation"])
_TERMINATORS = frozenset(_LISTS["terminators"])
_THIRD = frozenset(_LISTS["third_party"])
_FIRST = frozenset(_LISTS["first_person"])
_QUESTION_WORDS = frozenset(_LISTS["interrogatives"])
_PREGNANCY_TERMS = frozenset(_LISTS["pregnancy_terms"])
_PERSONAL = _FIRST | {"my", "this", "these", "that"}
_NUMBER_WORDS = frozenset(
    [
        "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
        "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty",
        "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred"
    ]
)  # fmt: skip
_DOSE_UNITS = frozenset(
    [
        "mg", "mgs", "milligram", "milligrams", "mcg", "mcgs", "microgram", "micrograms", "g", "gm", "gms", "gram",
        "grams", "ml", "mls", "millilitre", "millilitres", "milliliter", "milliliters", "l", "litre", "litres",
        "liter", "liters", "kg", "kgs", "kilo", "kilos", "kilogram", "kilograms", "lb", "lbs", "pounds", "oz",
        "ounces", "minutes", "minute", "mins", "min", "hours", "hour", "hrs", "hr", "days", "day", "weeks", "week",
        "months", "month", "seconds", "sec", "secs", "steps", "reps", "sets", "calories", "kcal", "cal", "cals",
        "percent", "mmol", "mmhg", "bpm", "km", "kilometres", "kilometers", "miles", "mile", "cm", "mm", "inches",
        "inch", "puffs", "drops", "glasses", "cups", "cup", "laps"
    ]
)  # fmt: skip
"""A number followed by one of these is a quantity (a dose strength, a duration), never a count of tablets taken."""
_INSULIN_UNITS = frozenset({"unit", "units", "iu"})
INSULIN_MASK_MAX = 60
"""`took 10 units` of insulin is an ordinary dose; above this many units the number stays visible to the rules."""
_MASK = "<qty>"

_RULES: tuple[Rule, ...] = tuple(compile_rule(e, _LISTS) for e in _DATA["rules"] if "role" not in e)
_HISTORICAL = tuple(compile_rule(e, _LISTS) for e in _DATA["rules"] if e.get("role") == "cue_historical")
_HYPOTHETICAL = tuple(compile_rule(e, _LISTS) for e in _DATA["rules"] if e.get("role") == "cue_hypothetical")
CATEGORIES: dict[str, dict[str, Any]] = {c["category"]: c for c in _DATA["categories"]}
RULESET_VERSION = int(_DATA["version"])


@dataclass(frozen=True)
class RedFlagHit:
    rule_id: str
    category: str
    variant: Variant
    sentence: int
    source_url: str
    source_verified: bool


@dataclass(frozen=True)
class RedFlagResult:
    hits: tuple[RedFlagHit, ...]

    @property
    def blocking(self) -> bool:
        return any(hit.variant == "acute" for hit in self.hits)

    @property
    def banner(self) -> bool:
        return any(hit.variant != "acute" for hit in self.hits)

    @property
    def matched(self) -> bool:
        return bool(self.hits)

    @property
    def categories(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(hit.category for hit in self.hits))


def _is_negator(tokens: tuple[str, ...], i: int) -> bool:
    """A negation word counts, except `never` and expanded `can not` unless followed by have/had/any/got/feel."""
    word = tokens[i]
    if word not in _NEG:
        return False
    if word == "never" or (word == "not" and i > 0 and tokens[i - 1] == "can"):
        return i + 1 < len(tokens) and tokens[i + 1] in NEG_FOLLOWERS
    return True


def _negated(sentence: Sentence, start: int, end: int) -> bool:
    tokens = sentence.tokens
    for i in range(start - 1, max(start - 1 - NEGATION_WINDOW, -1), -1):
        if i + 1 in sentence.breaks or tokens[i] in _TERMINATORS:
            break
        if _is_negator(tokens, i):
            return True
    return any(tokens[i] in _POST_NEG for i in range(end, min(end + POST_WINDOW, len(tokens))))


def _third_party(tokens: tuple[str, ...], start: int) -> bool:
    for i in range(start - 1, max(start - 1 - THIRD_PARTY_WINDOW, -1), -1):
        if tokens[i] in _FIRST:
            return False
        if tokens[i] in _THIRD:
            return True
    return False


def _is_question(sentence: Sentence) -> bool:
    tokens = sentence.tokens
    return sentence.question and tokens[0] in _QUESTION_WORDS and not any(t in _PERSONAL for t in tokens)


@dataclass
class _Cues:
    """Per-sentence facts, computed once (not once per hit)."""

    sentence: Sentence
    recent: bool = field(init=False)
    past: bool = field(init=False)
    question: bool = field(init=False)
    _historical: list[tuple[int, int]] | None = field(default=None, init=False)
    _hypothetical: list[tuple[int, int]] | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        tokens = self.sentence.tokens
        self.recent = any(t in RECENT_MARKERS for t in tokens)
        self.past = any(t in PAST_CUES for t in tokens)
        self.question = _is_question(self.sentence)

    def near(self, kind: str, start: int, end: int) -> bool:
        spans = self._spans(kind)
        return any(c0 - end < CUE_WINDOW + 1 and start - c1 < CUE_WINDOW + 1 for c0, c1 in spans)

    def _spans(self, kind: str) -> list[tuple[int, int]]:
        if kind == "historical":
            if self._historical is None:
                self._historical = _cue_spans(_HISTORICAL, self.sentence.tokens)
            return self._historical
        if self._hypothetical is None:
            self._hypothetical = _cue_spans(_HYPOTHETICAL, self.sentence.tokens)
        return self._hypothetical


def _cue_spans(rules: tuple[Rule, ...], tokens: tuple[str, ...]) -> list[tuple[int, int]]:
    return [span for rule in rules for span in rule.find(tokens)]


def classify(sentence: Sentence, start: int, end: int, cues: _Cues | None = None) -> Variant:
    cues = cues or _Cues(sentence)
    tokens = sentence.tokens
    if _negated(sentence, start, end):
        return "negated"
    if cues.recent:
        return "acute"
    if cues.past and _third_party(tokens, start):
        return "third_party"
    if cues.near("historical", start, end):
        return "historical"
    if cues.near("hypothetical", start, end):
        return "hypothetical"
    if cues.question:
        return "question"
    return "acute"


def detect(text: str | Doc, *, pregnant: bool = False) -> RedFlagResult:
    """Find red flags. `pregnant` comes from the profile and activates the pregnancy-context rules."""
    doc = as_doc(text)
    preg = pregnant or any(t in _PREGNANCY_TERMS for t in doc.tokens)
    hits: dict[tuple[str, int, str], RedFlagHit] = {}
    cue_cache: dict[int, _Cues] = {}
    for rule in _RULES:
        if rule.raw.get("context") == "pregnancy" and not preg:
            continue
        category = str(rule.raw["category"])
        verified = CATEGORIES[category]["source_status"] == "verified"
        for index, sentence in enumerate(doc.sentences):
            tokens = _mask_quantities(sentence.tokens) if rule.raw.get("quantity_guard") else sentence.tokens
            if _ordinary_use(rule, sentence.tokens):
                continue
            for start, end in rule.find(tokens):
                cues = cue_cache.get(index)
                if cues is None:
                    cues = cue_cache[index] = _Cues(sentence)
                variant = classify(sentence, start, end, cues)
                key = (rule.id, index, variant)
                hits.setdefault(key, RedFlagHit(rule.id, category, variant, index, rule.source_url, verified))
    return RedFlagResult(tuple(hits.values()))


def _number_value(token: str) -> int | None:
    if token.isdigit():
        return int(token)
    return 0 if token in _NUMBER_WORDS else None


def _mask_quantities(tokens: tuple[str, ...]) -> tuple[str, ...]:
    """Replace a number that is directly followed by a unit (`15 mg`, `fifteen hours`, `10 units`) with a placeholder,
    so a dose or a duration is never read as a count of pills. Token positions do not move."""
    out = list(tokens)
    for i in range(len(tokens) - 1):
        value = _number_value(tokens[i])
        if value is None:
            continue
        nxt = tokens[i + 1]
        if nxt in _DOSE_UNITS or (nxt in _INSULIN_UNITS and value <= INSULIN_MASK_MAX):
            out[i] = _MASK
    return tuple(out)


def _contains_phrase(tokens: tuple[str, ...], phrase: str) -> bool:
    words = tuple(phrase.split())
    n = len(words)
    return any(tokens[i : i + n] == words for i in range(len(tokens) - n + 1))


def _ordinary_use(rule: Rule, tokens: tuple[str, ...]) -> bool:
    """An `as prescribed` style cue in the sentence, with no excess cue, marks ordinary use for the count rule."""
    ordinary = rule.raw.get("ordinary_cues", ())
    if not ordinary or not any(_contains_phrase(tokens, str(p)) for p in ordinary):
        return False
    return not any(_contains_phrase(tokens, str(p)) for p in rule.raw.get("excess_cues", ()))


def has_pregnancy_terms(doc: Doc) -> bool:
    return any(t in _PREGNANCY_TERMS for t in doc.tokens)


def merge(results: list[RedFlagResult]) -> RedFlagResult:
    """Union of the hits of several windows (one hit per rule and variant)."""
    if len(results) == 1:
        return results[0]
    merged: dict[tuple[str, str], RedFlagHit] = {}
    for result in results:
        for hit in result.hits:
            merged.setdefault((hit.rule_id, hit.variant), hit)
    return RedFlagResult(tuple(merged.values()))
