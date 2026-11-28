"""Clarification chips for a transcript. Each chip is a question for the person; nothing here guesses or edits text.

Adapted from Momentum's `voice/review.py` (see REUSE.md), rewritten for health. A mis-heard "15" for "50" in a
dose, a lab value, a weight or a time matters, so every number heard is a chip that needs a tick before the words are
parsed. Hedge words ("maybe", "about", "I think") and low-confidence segments are shown too; hedges never block.

`chips_for_text` is a pure function of the text, so the same chips can be recomputed from whatever the person
finally submits: `missing_acks` is what the server checks, whatever the browser did.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

from vitalis.voice.types import Segment

__all__ = [
    "CONFIRM_KINDS",
    "LOW_LOGPROB",
    "MAX_CHIPS",
    "build_chips",
    "chips_for_text",
    "missing_acks",
    "required_keys",
]

LOW_LOGPROB = -0.8
MAX_CHIPS = 24
CONFIRM_KINDS = ("dose", "measure", "time", "number")

_ONES = "one|two|three|four|five|six|seven|eight|nine"
_TEENS = "ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen"
_TENS = "twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety"
_BASE = rf"(?:(?:{_TENS})(?:[- ](?:{_ONES}))?|{_TEENS}|{_ONES}|zero)"
_DECIMAL = rf"(?: point (?:(?:{_ONES}|zero)(?: |\b))+)?"
_NUMBER_WORDS = rf"(?:(?:{_ONES}|{_TEENS}|{_TENS}|a) (?:hundred|thousand)(?: and)?(?: {_BASE})?|{_BASE}){_DECIMAL}"
_DIGITS = r"\d+(?:[.,]\d+)?"
_NUM = rf"(?:{_DIGITS}|{_NUMBER_WORDS})"

_DOSE_UNITS = (
    r"(?:mg|mcg|µg|ug|g|grams?|milligrams?|micrograms?|ml|millilit(?:re|er)s?|iu|units?|tablets?|pills?|capsules?|"
    r"caps|puffs?|drops?|tsp|teaspoons?|tbsp|tablespoons?|sprays?|patch(?:es)?|doses?)"
)
_MEASURE_UNITS = (
    r"(?:kg|kilos?|kilograms?|lbs?|pounds?|stones?|cm|centimet(?:re|er)s?|inch(?:es)?|feet|foot|mmhg|bpm|beats|"
    r"mmol|percent|%|degrees?|celsius|fahrenheit|steps|hours?|hrs?|minutes?|mins?|reps?|times)"
)
_LAB_UNITS = r"(?:mg ?/ ?dl|mg per dl|mmol ?/ ?l|mmol per l|mg ?/ ?l|iu ?/ ?l|u ?/ ?l|g ?/ ?dl|ng ?/ ?ml|pg ?/ ?ml)"
_HOURS = rf"(?:{_ONES}|eleven|twelve|\d{{1,2}}(?::\d{{2}})?)"


def _after(unit: str) -> str:
    return rf"(?![\w/])(?:{unit})" if unit else ""


# (kind, pattern). Order matters: a span claimed by an earlier pattern is not claimed again.
_CONFIRM: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("measure", re.compile(rf"(?<![\w.]){_NUM} ?{_LAB_UNITS}(?![\w])", re.I), "lab value"),
    ("measure", re.compile(rf"(?<![\w.]){_NUM} over {_NUM}(?![\w])", re.I), "reading"),
    ("dose", re.compile(rf"(?<![\w.]){_NUM} ?{_DOSE_UNITS}(?![\w/])", re.I), "dose"),
    ("measure", re.compile(rf"(?<![\w.]){_NUM} ?(?:{_MEASURE_UNITS})(?![\w])", re.I), "measurement"),
    ("time", re.compile(rf"\b(?:half|quarter) (?:past|to) (?:{_NUMBER_WORDS}|\d{{1,2}})\b", re.I), "time"),
    (
        "time",
        re.compile(rf"\b(?:{_HOURS}(?::\d{{2}})?|{_NUMBER_WORDS}) ?(?:[ap]\.?m\.?|o'?clock)(?=\W|$)", re.I),
        "time",
    ),
    ("time", re.compile(r"\b\d{1,2}:\d{2}\b"), "time"),
    ("time", re.compile(r"\b(?:noon|midnight)\b", re.I), "time"),
    ("number", re.compile(r"\b\d+(?:st|nd|rd|th)\b", re.I), "number"),
    ("number", re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?(?![\w])"), "number"),
    ("number", re.compile(rf"\b(?!one\b){_NUMBER_WORDS}\b", re.I), "number"),
)
_QUESTIONS = {
    "dose": 'Heard the dose "{t}". A mis-heard 15 and 50 (or fifteen and fifty) matters here. Is that right?',
    "measure": 'Heard "{t}". Check the number and the unit: a mis-heard 15 and 50 matters. Is that right?',
    "time": 'Heard the time "{t}". Is that right?',
    "number": 'Heard the number "{t}". A mis-heard 15 and 50 matters. Is that right?',
}

_HEDGES: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.I)
    for p in (
        r"\bmaybe\b",
        r"\bperhaps\b",
        r"\babout\b",
        r"\baround\b",
        r"\broughly\b",
        r"\bapproximately\b",
        r"\bprobably\b",
        r"\bi think\b",
        r"\bi guess\b",
        r"\bi believe\b",
        r"\bkind of\b",
        r"\bsort of\b",
        r"\bnot sure\b",
        r"\bsomething like\b",
        r"\bor so\b",
        r"\bmight have\b",
    )
)
_HEDGE_QUESTION = "You sounded unsure. It is kept as you said it: add the exact amount or time if you know it."


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


def _chip(kind: str, text: str, question: str, *, confirm: bool) -> dict[str, Any]:
    return {"kind": kind, "text": text, "question": question, "needs_confirm": confirm, "key": f"{kind}:{_norm(text)}"}


def _free(span: tuple[int, int], taken: Sequence[tuple[int, int]]) -> bool:
    return not any(span[0] < end and start < span[1] for start, end in taken)


def _scan(text: str) -> list[tuple[int, dict[str, Any]]]:
    """All chips with their position, unsorted and uncapped, deduplicated by key."""
    found: list[tuple[int, dict[str, Any]]] = []
    seen: set[str] = set()
    taken: list[tuple[int, int]] = []
    for kind, pattern, _label in _CONFIRM:
        for m in pattern.finditer(text):
            if not _free(m.span(), taken):
                continue
            taken.append(m.span())
            shown = m.group(0).strip()
            chip = _chip(kind, shown, _QUESTIONS[kind].format(t=shown), confirm=True)
            if chip["key"] not in seen:
                seen.add(chip["key"])
                found.append((m.start(), chip))
    for pattern in _HEDGES:
        for m in pattern.finditer(text):
            chip = _chip("hedge", m.group(0), _HEDGE_QUESTION, confirm=False)
            if chip["key"] not in seen:
                seen.add(chip["key"])
                found.append((m.start(), chip))
    return found


def chips_for_text(text: str) -> list[dict[str, Any]]:
    """The chips for this text in reading order, at most `MAX_CHIPS` (the display cap, not the requirement)."""
    return [chip for _pos, chip in sorted(_scan(text), key=lambda item: item[0])][:MAX_CHIPS]


def required_keys(text: str) -> set[str]:
    """Keys of every chip that needs a tick, with no cap."""
    return {chip["key"] for _pos, chip in _scan(text) if chip["needs_confirm"]}


def missing_acks(text: str, acks: Iterable[str]) -> list[str]:
    """What the person still has to tick for this exact text (sorted)."""
    return sorted(required_keys(text) - set(acks))


def build_chips(segments: Sequence[Segment]) -> list[dict[str, Any]]:
    """Chips for a whole transcript, then one chip for each segment the recogniser was not sure about."""
    text = " ".join(s.text.strip() for s in segments if s.text.strip())
    chips = chips_for_text(text)
    for seg in segments:
        words = seg.text.strip()
        if words and seg.avg_logprob < LOW_LOGPROB:
            note = "The speech recogniser was not sure about these words. Check names, doses and numbers."
            chips.append(_chip("unsure", words, note, confirm=True))
    return chips[: MAX_CHIPS + 8]
