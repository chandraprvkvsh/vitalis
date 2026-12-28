"""Trace validators: everything the model returns must be traceable to what the user wrote (or to the code's facts).

All checks are pure functions over text. Tokens are lowercase letter runs and digit runs, so case, spacing and
punctuation never matter for quote matching. Adapted from Momentum `llm/trace.py` (see REUSE.md): the
time, title and goal helpers were dropped; decimal-aware number checks, verbatim checks and a term-trace
heuristic were added.
"""

from __future__ import annotations

import re
import unicodedata

__all__ = [
    "COMMON_WORDS",
    "NUMBER_WORDS",
    "collapse_ws",
    "content_words",
    "find_span",
    "normalize",
    "numbers_in",
    "quote_in_capture",
    "term_trace_problems",
    "tokens",
    "unsupported_numbers",
    "verbatim_in",
]

_APOS = "'" + chr(0x2019) + chr(0x2018) + "`"
_TOKEN = re.compile(r"\d+|[^\W\d_]+(?:[" + _APOS + r"][^\W\d_]+)*")
_APOSTROPHES = re.compile("[" + _APOS + "]")


def _norm_token(raw: str) -> str:
    return _APOSTROPHES.sub("", unicodedata.normalize("NFKC", raw).casefold())


def tokens(text: str) -> list[str]:
    return [_norm_token(m.group(0)) for m in _TOKEN.finditer(text)]


def normalize(text: str) -> str:
    return " ".join(tokens(text))


def collapse_ws(text: str) -> str:
    return " ".join(text.split())


def _find_sublist(haystack: list[str], needle: list[str]) -> int:
    if not needle or len(needle) > len(haystack):
        return -1
    first = needle[0]
    for i in range(len(haystack) - len(needle) + 1):
        if haystack[i] == first and haystack[i : i + len(needle)] == needle:
            return i
    return -1


def quote_in_capture(quote: str, capture: str) -> bool:
    """True when the normalised quote is a contiguous run of the normalised capture (token boundaries respected)."""
    needle = tokens(quote)
    return bool(needle) and _find_sublist(tokens(capture), needle) >= 0


def find_span(quote: str, capture: str) -> tuple[int, int] | None:
    """Character span in the original capture of the first place the quote matches, or None."""
    needle = tokens(quote)
    if not needle:
        return None
    exact = quote.strip()
    at_exact = capture.find(exact) if exact else -1
    if at_exact >= 0 and tokens(exact) == needle:
        return at_exact, at_exact + len(exact)  # keeps trailing punctuation such as % or ) in the quote
    matches = list(_TOKEN.finditer(capture))
    words = [_norm_token(m.group(0)) for m in matches]
    at = _find_sublist(words, needle)
    if at < 0:
        return None
    return matches[at].start(), matches[at + len(needle) - 1].end()


def verbatim_in(value: str, quote: str, *, casefold: bool = True) -> bool:
    """`value` is a contiguous run of `quote` once runs of whitespace are collapsed (case optional)."""
    needle, haystack = collapse_ws(value).strip(" .,;:!?"), collapse_ws(quote)
    if not needle:
        return False
    if casefold:
        needle, haystack = needle.casefold(), haystack.casefold()
    return needle in haystack


# --------------------------------------------------------------------------- numbers

_UNITS = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
    "twenty",
]
NUMBER_WORDS: dict[str, int] = {w: i for i, w in enumerate(_UNITS)}
NUMBER_WORDS.update({"thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90})
_NUM = re.compile(r"\d+(?:[.,]\d+)*")
_WORD = re.compile(r"[a-z]+")


def _norm_number(raw: str) -> str:
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+", raw):
        return raw.replace(",", "")
    raw = raw.replace(",", ".")
    if "." in raw:
        whole, _, frac = raw.partition(".")
        whole = whole.lstrip("0") or "0"
        return f"{whole}.{frac}" if frac.strip("0") else whole
    return str(int(raw))


def numbers_in(text: str) -> set[str]:
    """Digit numbers (decimal aware, thousands commas removed) and number words, as normalised strings."""
    found = {_norm_number(m.group(0)) for m in _NUM.finditer(text)}
    found |= {str(NUMBER_WORDS[w]) for w in _WORD.findall(text.lower()) if w in NUMBER_WORDS}
    return found


def _foreign_numerals(text: str) -> set[str]:
    """Characters that carry a numeric value but are not ASCII digits: fractions, superscripts, circled, Roman and CJK
    numerals. (`½`, `²`, `①`, `Ⅴ`, `五`.) Any of them is a number the allowed text must already contain."""  # noqa: RUF002
    return {c for c in text if not c.isascii() and unicodedata.numeric(c, None) is not None}


def unsupported_numbers(text: str, allowed_text: str) -> list[str]:
    """Numbers (digits, number words, or any character with a numeric value) in `text` that `allowed_text` lacks."""
    allowed = numbers_in(allowed_text)
    found = {n for n in numbers_in(text) if n not in allowed}
    found |= _foreign_numerals(text) - _foreign_numerals(allowed_text)
    return sorted(found)


# --------------------------------------------------------------------------- term trace (heuristic)

COMMON_WORDS: frozenset[str] = frozenset(
    """
    about above across after again against also although always among another around because been before being
    between both bring brought called came come could days does done during each either else enough even every
    first from give given goes going have having here into just keep kept last later less like logged logging
    made make many might more most much must never next nights note notes only other over own part past people
    please really recent same should since some something still such take taken than that their them then there
    these they thing things think this those three through time times under until upon used using very want
    well were what when where which while will with within without would your yours
    week weeks weekly month months year years today yesterday tomorrow morning evening afternoon night daily
    entries entry recorded record records listed list shows show showed shown noted wrote written said says
    ask asks asked question questions answer answers visit visits appointment appointments clinician clinicians
    doctor nurse pharmacist about what how why whether talk talked discuss discussed mention mentioned bring
    seems seem appeared appear started starts began begin ended ends later earlier often usually sometimes
    january february march april june july august september october november december
    monday tuesday wednesday thursday friday saturday sunday
    average median range between total count counts number numbers times once twice
    sleep slept symptom symptoms entries medication medications walk walked walking activity activities
    source sources information general adults adult studies study evidence research reported report
    reports according official health service
    stood stand stands notice noticed anything worth pattern patterns change changes changed felt feel feeling
    wonder helpful useful clinic third behind facts fact adding talk sign cause causes explain explains help helps
    options tests testing monitor track tracking relevant connected related happen happens happening episodes
    episode wondering steps step check follow worried could
    """.split()  # noqa: SIM905
)
_STEM_SUFFIXES = ("ing", "ed", "es", "s")


def _stem(word: str) -> str:
    for suffix in _STEM_SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    return word[:-1] if word.endswith("e") and len(word) > 3 else word


def content_words(text: str, *, min_len: int = 4) -> list[str]:
    """Alphabetic words of at least `min_len` letters, lower-cased."""
    return [t for t in tokens(text) if t.isalpha() and len(t) >= min_len]


_COMMON_STEMS = frozenset(_stem(w) for w in COMMON_WORDS)


def term_trace_problems(text: str, allowed_text: str, *, min_len: int = 4) -> list[str]:
    """Content words of `text` that appear neither in `allowed_text` nor in the small common vocabulary.

    A heuristic, not a proof: it stops the model from introducing new conditions, drugs or foods. A false positive
    only drops model text (a fixed template or fail-closed screen follows), so it fails safe.
    """
    allowed = {_stem(w) for w in tokens(allowed_text) if w.isalpha()}
    out: list[str] = []
    for word in content_words(text, min_len=min_len):
        stem = _stem(word)
        if stem in allowed or stem in _COMMON_STEMS or word in COMMON_WORDS:
            continue
        if word not in out:
            out.append(word)
    return out
