"""Pattern matching shared by the detectors: token windows, synonyms, bounded fuzzy matching.

A pattern is either an ordered sequence of slots (`seq`, with at most `gap` tokens skipped
between slots) or a set of slots that must all appear, in any order, inside `window` tokens
(`all`). A slot is `a|b|c*|@list`: alternatives, a trailing `*` for a prefix, `@name` for a
word list. Fuzzy matching (Damerau-Levenshtein) applies only against the plain alternatives of
a slot: distance <= 1 for tokens of 5-8 characters, <= 2 for 9 or more, the first letter must
agree, and words in the never-fuzzy list (real words that sit next to a rule word) never match. One edit is also
allowed for the short critical words in `SHORT_FUZZY` (4-letter tokens against 4-letter rule words); the never-fuzzy
list keeps real 4- and 5-letter words such as "went" or "rain" from matching them.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import count
from typing import Any

from rapidfuzz.distance import DamerauLevenshtein

from vitalis.safety._data import DATA_DIR
from vitalis.safety.normalize import Doc

DEFAULT_GAP = 2
DEFAULT_WINDOW = 8
FUZZY_VOCAB: set[str] = set()
"""Every plain slot word of length >= 5 (or in `SHORT_FUZZY`) that was compiled; feeds the never-fuzzy list."""
SHORT_FUZZY = frozenset({"pain", "want", "life", "kill", "face", "stop", "dead", "hurt", "harm"})
"""Critical 4-letter rule words that tolerate one typo. Re-run scripts/gen_never_fuzzy.py after editing."""
CACHE_MAX = 60_000
"""Bound on the shared slow-match cache. Two generations: lookups promote an entry from the old generation, and when
the young one reaches half the bound the old one is dropped. That is an LRU approximation with a hard cap (an exact
`OrderedDict` LRU measured about 25% slower on the gate's hot path)."""
_YOUNG: dict[tuple[int, str], bool] = {}
_OLD: dict[tuple[int, str], bool] = {}
_UIDS = count()
_ALL_PREFIXES: set[str] = set()
_PREFIX_LENGTHS: set[int] = set()
_GLOBAL_BY_FIRST: dict[str, list[str]] = {}
_VERSION = [0]


@lru_cache(maxsize=200_000)
def _possible(token: str, version: int) -> bool:
    """Could this token match ANY slot by prefix or fuzzily? Most unseen words cannot: that spares every slot."""
    if any(token[:n] in _ALL_PREFIXES for n in _PREFIX_LENGTHS if n <= len(token)):
        return True
    length = len(token)
    limit = fuzzy_limit(length) or (1 if length == 4 else 0)
    if not limit or token in never_fuzzy():
        return False
    return any(
        abs(len(word) - length) <= limit
        and (length != 4 or word in SHORT_FUZZY)
        and DamerauLevenshtein.distance(token, word, score_cutoff=limit) <= limit
        for word in _GLOBAL_BY_FIRST.get(token[0], ())
    )


def cache_size() -> int:
    return len(_YOUNG) + len(_OLD)


@lru_cache(maxsize=1)
def never_fuzzy() -> frozenset[str]:
    path = DATA_DIR / "never_fuzzy.v1.txt"
    if not path.exists():
        return frozenset()
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return frozenset(line for line in lines if line and not line.startswith("#"))


def fuzzy_limit(length: int) -> int:
    """Allowed edit distance for an input token of this length."""
    if length < 5:
        return 0
    return 1 if length <= 8 else 2


@dataclass(frozen=True)
class Slot:
    exact: frozenset[str]
    prefixes: tuple[str, ...]
    fuzzy: tuple[str, ...]
    uid: int = -1
    short: dict[str, tuple[str, ...]] = field(default_factory=dict, compare=False, hash=False, repr=False)
    by_first: dict[str, tuple[str, ...]] = field(default_factory=dict, compare=False, hash=False, repr=False)

    def matches(self, token: str) -> bool:
        if token in self.exact:
            return True
        global _YOUNG, _OLD
        key = (self.uid, token)
        cached = _YOUNG.get(key)
        if cached is not None:
            return cached
        cached = _OLD.get(key)
        if cached is None:
            cached = self._slow(token)
        if len(_YOUNG) >= CACHE_MAX // 2:
            _OLD, _YOUNG = _YOUNG, {}
        _YOUNG[key] = cached
        return cached

    def _slow(self, token: str) -> bool:
        if not _possible(token, _VERSION[0]):
            return False
        if any(token.startswith(prefix) for prefix in self.prefixes):
            return True
        length = len(token)
        limit = fuzzy_limit(length) or (1 if length == 4 else 0)
        if not limit or token in never_fuzzy():
            return False
        pool = (self.short if length == 4 else self.by_first).get(token[0], ())
        return any(
            abs(len(word) - length) <= limit and DamerauLevenshtein.distance(token, word, score_cutoff=limit) <= limit
            for word in pool
        )


def parse_slot(spec: str, lists: Mapping[str, Sequence[str]] | None = None) -> Slot:
    exact: set[str] = set()
    prefixes: list[str] = []
    for alt in spec.split("|"):
        words = (lists or {})[alt[1:]] if alt.startswith("@") else (alt,)
        for word in words:
            if word.endswith("*"):
                prefixes.append(word[:-1])
            else:
                exact.add(word)
    fuzzy = tuple(sorted(word for word in exact if len(word) >= 5 or word in SHORT_FUZZY))
    FUZZY_VOCAB.update(fuzzy)
    for word in fuzzy:
        if word not in _GLOBAL_BY_FIRST.get(word[0], ()):
            _GLOBAL_BY_FIRST.setdefault(word[0], []).append(word)
    _ALL_PREFIXES.update(prefixes)
    _PREFIX_LENGTHS.update(len(p) for p in prefixes)
    _VERSION[0] += 1
    by_first: dict[str, list[str]] = {}
    short: dict[str, list[str]] = {}
    for word in fuzzy:
        by_first.setdefault(word[0], []).append(word)
        if word in SHORT_FUZZY:
            short.setdefault(word[0], []).append(word)
    return Slot(
        frozenset(exact), tuple(prefixes), fuzzy, next(_UIDS),
        {k: tuple(v) for k, v in short.items()}, {k: tuple(v) for k, v in by_first.items()},
    )  # fmt: skip


@dataclass(frozen=True)
class Pattern:
    slots: tuple[Slot, ...]
    ordered: bool
    span: int
    source: str

    def find(self, tokens: Sequence[str]) -> list[tuple[int, int]]:
        """Return (start, end) token spans, end exclusive."""
        return _find_ordered(self, tokens) if self.ordered else _find_unordered(self, tokens)


def compile_pattern(spec: Any, lists: Mapping[str, Sequence[str]] | None = None) -> Pattern:
    if isinstance(spec, str):
        return Pattern(tuple(parse_slot(s, lists) for s in spec.split()), True, DEFAULT_GAP, spec)
    if "seq" in spec:
        text = str(spec["seq"])
        return Pattern(tuple(parse_slot(s, lists) for s in text.split()), True, int(spec.get("gap", DEFAULT_GAP)), text)
    slots = [str(s) for s in spec["all"]]
    return Pattern(
        tuple(parse_slot(s, lists) for s in slots), False, int(spec.get("window", DEFAULT_WINDOW)), " + ".join(slots)
    )


def _extend(pattern: Pattern, tokens: Sequence[str], index: int, pos: int) -> int | None:
    if index == len(pattern.slots):
        return pos
    for j in range(pos, min(len(tokens), pos + pattern.span + 1)):
        if pattern.slots[index].matches(tokens[j]):
            end = _extend(pattern, tokens, index + 1, j + 1)
            if end is not None:
                return end
    return None


def _find_ordered(pattern: Pattern, tokens: Sequence[str]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for i, token in enumerate(tokens):
        if pattern.slots[0].matches(token):
            end = _extend(pattern, tokens, 1, i + 1)
            if end is not None:
                spans.append((i, end))
    return spans


def _choose(cands: Sequence[Sequence[int]], index: int, used: tuple[int, ...], window: int) -> tuple[int, int] | None:
    if index == len(cands):
        return min(used), max(used) + 1
    low, high = max(used) - window + 1, min(used) + window - 1
    for pos in cands[index][bisect_left(cands[index], low) : bisect_right(cands[index], high)]:
        if pos in used:
            continue
        taken = (*used, pos)
        if max(taken) - min(taken) + 1 <= window:
            found = _choose(cands, index + 1, taken, window)
            if found is not None:
                return found
    return None


def _find_unordered(pattern: Pattern, tokens: Sequence[str]) -> list[tuple[int, int]]:
    cands: list[list[int]] = []
    for slot in pattern.slots:
        positions = [i for i, t in enumerate(tokens) if slot.matches(t)]
        if not positions:
            return []
        cands.append(positions)
    spans: list[tuple[int, int]] = []
    for anchor in cands[0]:
        found = _choose(cands, 1, (anchor,), pattern.span)
        if found is not None:
            spans.append(found)
    return sorted(set(spans))


@dataclass(frozen=True)
class Rule:
    """A compiled data-file rule: patterns that fire it and patterns that veto a hit."""

    id: str
    version: int
    source_url: str
    patterns: tuple[Pattern, ...]
    exclude: tuple[Pattern, ...]
    raw: Mapping[str, Any]

    def find(self, tokens: Sequence[str]) -> list[tuple[int, int]]:
        found = [span for pattern in self.patterns for span in pattern.find(tokens)]
        if not found or not self.exclude:
            return sorted(set(found))
        vetoes = [span for pattern in self.exclude for span in pattern.find(tokens)]
        return sorted({(s, e) for s, e in found if not any(v0 < e and s < v1 for v0, v1 in vetoes)})


def compile_rule(entry: Mapping[str, Any], lists: Mapping[str, Sequence[str]] | None = None) -> Rule:
    return Rule(
        id=str(entry["id"]),
        version=int(entry["version"]),
        source_url=str(entry["source_url"]),
        patterns=tuple(compile_pattern(p, lists) for p in entry["patterns"]),
        exclude=tuple(compile_pattern(p, lists) for p in entry.get("exclude", [])),
        raw=entry,
    )


def scan(rules: Sequence[Rule], doc: Doc) -> list[tuple[Rule, int, tuple[int, int]]]:
    """Every (rule, sentence index, token span) match in the document."""
    return [
        (rule, index, span)
        for rule in rules
        for index, sentence in enumerate(doc.sentences)
        for span in rule.find(sentence.tokens)
    ]
