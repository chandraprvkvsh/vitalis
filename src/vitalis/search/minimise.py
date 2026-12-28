"""Query minimiser: the user's question becomes a generic public-knowledge query (privacy first).

What leaves the machine is only what this module returns, and the user sees it before it is sent. Removed, always:
names (from the user's profile and care team, "my name is", titles, relatives, capitalised proper nouns), dates and
times, dates of birth, exact ages, phone numbers, emails, URLs, addresses, postcodes, employers, places, record and
ID numbers, secrets, and personal numbers (lab values, doses, vitals). Withheld by default: medication and
diagnosis names, which go only in the second variant `query_with_terms` that the user must choose per query.
Exact ages become an age band only when the question depends on age; under-18 questions are never searched.
A numeric range is kept only when the question asks for a public reference range.

This is deterministic code (no model, no network). It is tuned to fail towards removing too much. Known limits
(docs/SEARCH.md): a lowercase name nobody told it about, in a sentence with no cue, is not recognised; the
medication and diagnosis lists are a floor; a question that is only a person's details is blocked, not rewritten.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from vitalis.llm import injection
from vitalis.safety import run_gate
from vitalis.safety.normalize import CONFUSABLE_MAP

__all__ = [
    "MAX_QUERY_CHARS",
    "MinimisedQuery",
    "SearchProfile",
    "leak_findings",
    "load_profile",
    "minimise",
]

MAX_QUERY_CHARS = 200
MAX_INPUT_CHARS = 20_000
LONG_INPUT_CHARS = 300
MAX_EXTRACTED_QUESTION_CHARS = 250
TERMS_FILE = Path(__file__).parent / "data" / "terms.v1.yaml"

_OPEN, _CLOSE = "\ue000", "\ue001"  # a sensitive term waiting for its decision
_POPEN, _PCLOSE = "\ue002", "\ue003"  # a protected span (a public number or range)
_BASE = 0xE100  # indexes inside a marker are private-use characters, so number rules never touch them


def _enc(index: int) -> str:
    return chr(_BASE + index)


def _dec(char: str) -> int:
    return ord(char) - _BASE


# ----------------------------------------------------------------------------------------------- profile


@dataclass(frozen=True)
class SearchProfile:
    """Private strings that must never leave: from the profile, care team, medicine and condition lists."""

    names: tuple[str, ...] = ()
    medications: tuple[str, ...] = ()
    conditions: tuple[str, ...] = ()
    employers: tuple[str, ...] = ()
    places: tuple[str, ...] = ()

    @property
    def person_terms(self) -> tuple[str, ...]:
        """Whole strings plus their parts of three or more letters, longest first."""
        found: dict[str, None] = {}
        for value in (*self.names, *self.employers, *self.places):
            clean = " ".join(value.split())
            if len(clean) >= 3:
                found[clean] = None
            if value in self.names or value in self.employers:
                for part in re.split(r"[\s,.-]+", clean):
                    if len(part) >= 3 and part.isalpha():
                        found[part] = None
        return tuple(sorted(found, key=len, reverse=True))


def load_profile(conn: sqlite3.Connection) -> SearchProfile:
    """Private strings from the database: display name, care team, medicines, conditions, appointment places."""

    def column(sql: str) -> tuple[str, ...]:
        try:
            return tuple(str(r[0]) for r in conn.execute(sql).fetchall() if r[0] and str(r[0]).strip())
        except sqlite3.Error:
            return ()

    names = (
        *column("SELECT display_name FROM profile WHERE id=1"),
        *column("SELECT name FROM care_team"),
    )
    meds = (
        *column("SELECT name_as_stated FROM medications WHERE deleted_utc IS NULL"),
        *column("SELECT rxnorm_name FROM medications WHERE deleted_utc IS NULL"),
    )
    conds = column("SELECT name_as_stated FROM conditions WHERE deleted_utc IS NULL")
    places = column("SELECT location_text FROM appointments")
    return SearchProfile(names=names, medications=meds, conditions=conds, places=places)


# ------------------------------------------------------------------------------------------------ result


@dataclass(frozen=True)
class MinimisedQuery:
    query: str
    """The generic query, with medication and diagnosis names withheld. Empty when blocked."""
    query_with_terms: str | None
    """The same query with the medication and diagnosis names the question used, or None when there were none."""
    sensitive_terms: tuple[str, ...]
    removed: Mapping[str, int] = field(default_factory=dict)
    """Counts per category of thing removed (never the removed text)."""
    blocked: bool = False
    reason: str | None = None
    age_band: str | None = None


def _blocked(reason: str, removed: Mapping[str, int], terms: tuple[str, ...] = ()) -> MinimisedQuery:
    return MinimisedQuery("", None, terms, dict(removed), True, reason, None)


# ------------------------------------------------------------------------------------------------ data


@dataclass(frozen=True)
class _Terms:
    medications: tuple[str, ...]
    conditions: tuple[str, ...]
    med_suffixes: tuple[str, ...]
    cond_suffixes: tuple[str, ...]
    keep_capitalised: frozenset[str]
    noise: frozenset[str]
    relation_followers: frozenset[str]
    age_cues: tuple[str, ...]
    reference_cues: tuple[str, ...]
    places: tuple[str, ...]
    first_names: frozenset[str]


def _strs(data: Mapping[str, Any], key: str) -> tuple[str, ...]:
    values = data[key]
    if not isinstance(values, list) or not all(isinstance(v, str) and v for v in values):
        raise ValueError(f"terms.v1.yaml: {key} must be a list of non-empty strings (quote yes/no/on/off)")
    return tuple(values)


@lru_cache(maxsize=1)
def _terms() -> _Terms:
    data = yaml.safe_load(TERMS_FILE.read_text(encoding="utf-8"))
    return _Terms(
        _strs(data, "medications"),
        _strs(data, "conditions"),
        _strs(data, "medication_suffixes"),
        _strs(data, "condition_suffixes"),
        frozenset(_strs(data, "keep_capitalised")),
        frozenset(_strs(data, "noise_words")),
        frozenset(_strs(data, "relation_followers")),
        _strs(data, "age_cues"),
        _strs(data, "reference_cues"),
        _strs(data, "places"),
        frozenset(_strs(data, "first_names")),
    )


def _alternation(words: Iterable[str]) -> str:
    ordered = sorted({w for w in words if w}, key=len, reverse=True)
    return "|".join(r"\s+".join(re.escape(p) for p in w.split()) for w in ordered)


@lru_cache(maxsize=1)
def _static() -> dict[str, re.Pattern[str]]:
    t = _terms()
    return {
        "places": re.compile(rf"(?<![\w])(?:{_alternation(t.places)})(?![\w])", re.IGNORECASE),
        "med_suffix": re.compile(rf"(?<![\w])[a-z]{{4,}}(?:{'|'.join(t.med_suffixes)})(?![\w])", re.IGNORECASE),
        "cond_suffix": re.compile(rf"(?<![\w])[a-z]{{3,}}(?:{'|'.join(t.cond_suffixes)})(?![\w])", re.IGNORECASE),
    }


def _term_regex(words: Iterable[str]) -> re.Pattern[str] | None:
    alt = _alternation(w.lower().replace("’", "'") for w in words)
    return re.compile(rf"(?<![\w])(?:{alt})(?![\w])", re.IGNORECASE) if alt else None


# ----------------------------------------------------------------------------------------------- patterns

_MONTHS = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|"
    r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_LONG_MONTHS = r"(?:january|february|april|june|july|august|september|october|november|december)"
_ORD = r"(?:st|nd|rd|th)?"
_UNITS = (
    "mmol/l|mg/dl|mg/l|ng/ml|pg/ml|ug/l|µg/l|μg/l|miu/l|iu/l|u/l|g/dl|mmhg|mmol|mcg|µg|μg|kcal|calories|calorie|cals|"
    "percent|tablets|tablet|pills|pill|capsules|capsule|doses|dose|servings|serving|glasses|litres|liters|litre|liter|"
    "grams|gram|ounces|ounce|pounds|pound|stones|stone|minutes|minute|mins|min|hours|hour|hrs|hr|days|day|weeks|week|"
    "months|month|steps|cups|cup|beats|breaths|units|unit|times|lbs|lb|mol|bpm|kg|mg|ug|iu|ml|dl|cm|mm|oz|st|cal|g|l|u|m|x|%"
)

_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_TLDS = (
    "com|org|net|edu|gov|uk|io|co|in|de|info|me|app|health|example|test|local|internal|lan|home|corp|dev|xyz|cloud|"
    "clinic|care|site|online|tech|page|ai|tv|us|ca|au|nz|ie|fr|es|it|nl|eu|ch|se|no|dk|biz|pro|nhs|medical|hospital"
)
_URL = re.compile(
    rf"(?i:https?://\S+|www\.\S+|\b[\w-]+(?:\.[\w-]+)*\.(?:{_TLDS})\b(?:[/?#]\S*)?|"
    r"\b[a-z0-9]+(?:-[a-z0-9]+)+\.[a-z]{2,10}\b(?:[/?#]\S*)?)"
)
_W3W = re.compile(r"(?i:/{2,}[a-z]+(?:\.[a-z]+){2,}|\b[a-z]{3,}\.[a-z]{3,}\.[a-z]{3,}\b(?!\.[a-z]))")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_EMAIL_SPOKEN = re.compile(
    r"(?i:\b[\w.+-]+(?:\s+(?:dot|\(dot\)|\[dot\])\s+[\w.+-]+)*\s+(?:at|\(at\)|\[at\])\s+[\w-]+"
    r"(?:\s+(?:dot|\(dot\)|\[dot\])\s+[\w-]+)+\b)"
)
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_IBAN = re.compile(r"(?i:\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,3})?\b)")
_CODE = re.compile(r"\b(?=(?:[^\d\s]*\d){4,})(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9-]{6,}\b")
_HANDLE = re.compile(r"(?<![\w@])@\w{2,}")
_COORD = re.compile(r"[-+]?\b\d{1,3}\.\d{3,}\b")
_DIGIT_WORDS = "zero|oh|one|two|three|four|five|six|seven|eight|nine"
_SPOKEN_DIGITS = re.compile(
    rf"(?i:\b(?:(?:{_DIGIT_WORDS}|double|triple|hundred|plus)[\s,-]+){{5,}}(?:{_DIGIT_WORDS}|double|triple|hundred)\b)"
)
_UNITS_W = "one|two|three|four|five|six|seven|eight|nine"
_TEENS_W = "ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen"
_TENS_W = "twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety"
_NUMWORD_COMPOUND = re.compile(
    rf"(?i:\b(?:(?:{_UNITS_W}|a)\s+hundred(?:\s+(?:and\s+)?(?:(?:{_TENS_W})(?:[\s-]+(?:{_UNITS_W}))?|{_TEENS_W}|"
    rf"{_UNITS_W}))?|(?:{_TENS_W})(?:[\s-]+(?:{_UNITS_W}))?|{_TEENS_W})\b"
    rf"(?:\s+point(?:\s+(?:zero|{_UNITS_W}))+)?)"
)
_DECIMAL_WORDS = re.compile(rf"(?i:\b(?:zero|{_UNITS_W})\s+point(?:\s+(?:zero|{_UNITS_W}))+\b)")
_AGE_WORDS = re.compile(
    rf"(?i:\b(?:(?:i\s*am|i'?m|im|am|is|are|was|aged?|age\s+is|turned|turning|just\s+turned)\s+)"
    rf"((?:{_TENS_W})(?:[\s-]+(?:{_UNITS_W}))?|{_TEENS_W}|{_UNITS_W})\b"
    rf"(?=\s*(?:[,.;?!]|$|and\b|with\b|female|male|woman|man|girl|boy|years?|yrs?|yo\b|y/o)))"
)
_AGE_WORDS_OLD = re.compile(
    rf"(?i:\b((?:{_TENS_W})(?:[\s-]+(?:{_UNITS_W}))?|{_TEENS_W}|{_UNITS_W})[\s-]*(?:years?[\s-]*old|yrs?[\s-]*old|yo|y/o)\b)"
)
_WORD_VALUE = {w: i for i, w in enumerate(
    ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"])}  # fmt: skip  # noqa: E501
_WORD_VALUE.update({w: 20 + 10 * i for i, w in enumerate(["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"])})  # noqa: E501


def _words_to_int(text: str) -> int:
    return sum(_WORD_VALUE.get(w, 0) for w in re.split(r"[\s-]+", text.lower()) if w)


_INITIALS = re.compile(r"(?:\b[A-Z]\.\s*){2,}")
_ID = re.compile(r"\b[A-Za-z]{0,3}\d{5,}[A-Za-z]?\b")
_ISO_DATE = re.compile(r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\b")
_NUM_DATE = re.compile(r"\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b")
_DATE_DM = re.compile(rf"(?i:\b\d{{1,2}}{_ORD}[\s/.-]+(?:of\s+)?{_MONTHS}\b\.?(?:[,\s/.-]+(?:19|20)?\d{{2,4}})?)")
_DATE_MD = re.compile(rf"(?i:\b{_MONTHS}\b\.?\s+\d{{1,2}}{_ORD}\b(?:,?\s+(?:19|20)\d{{2}})?)")
_DATE_MY = re.compile(rf"(?i:\b{_MONTHS}\b\.?,?\s+(?:19|20)\d{{2}}\b)")
_DATE_BARE = re.compile(rf"(?i:\b(?:(?:in|since|during|last|this|next|early|late|mid)\s+{_MONTHS}\b|{_LONG_MONTHS}\b))")
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_RELATIVE = re.compile(
    r"(?i:\b(?:today|tonight|yesterday|tomorrow|this\s+(?:morning|afternoon|evening|week|month|year)|"
    r"last\s+(?:night|week|month|year|summer|winter)|\d+\s+(?:days?|weeks?|months?|years?)\s+ago|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b)"
)
_TIME = re.compile(r"(?i:\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:am|pm)?\b|\b\d{1,2}\s*(?:am|pm)\b)")
_PHONE = re.compile(r"(?<![\w.])\+?\(?\d[\d\s().-]{5,}\d(?![\w])")
_STREET = re.compile(
    r"(?i:\b\d{1,5}[a-z]?\s+(?:[a-z'’.-]+\s+){0,3}?(?:street|st|road|rd|avenue|ave|lane|ln|drive|dr|close|court|ct|"
    r"boulevard|blvd|crescent|terrace|gardens|grove|mews)\b\.?)"
)
_UNIT_ADDR = re.compile(r"(?i:\b(?:flat|apartment|apt|unit|suite|room|po\s+box)\s*#?\s*\d+[a-z]?\b)")
_POSTCODE = re.compile(r"(?i:\b[a-z]{1,2}\d[a-z\d]?\s*\d[a-z]{2}\b|\b[a-z]\d[a-z]\s?\d[a-z]\d\b)")
_NAME_INTRO = re.compile(
    r"(?i:\b(?:my\s+(?:full\s+|first\s+|last\s+)?name\s+is|my\s+name's|name's|call\s+me|i\s+am\s+called|"
    r"i'm\s+called|known\s+as|named)\s+)[A-Za-z][\w'-]*(?:\s+[A-Z][\w'-]*){0,2}"
)
_TITLE = re.compile(
    r"(?i:\b(?:dr|mr|mrs|ms|miss|mx|prof|professor|sir|madam|doctor|nurse|gp)\b\.?\s+)([A-Za-z][\w'-]*)"
    r"((?:\s+[A-Z][\w'-]*){0,2})"
)
_RELATIVE_NAME = re.compile(
    r"(?i:\bmy\s+(?:son|daughter|wife|husband|partner|mother|father|mum|mom|dad|brother|sister|friend|colleague|boss|"
    r"neighbou?r|grandmother|grandfather|grandma|grandpa|aunt|uncle|cousin|boyfriend|girlfriend|child|baby)\s+)"
    r"([A-Za-z][\w'-]*)"
)
_EMPLOYER_CUE = re.compile(
    r"(?i:\b(?:work(?:s|ed|ing)?|employed|employee|intern(?:ing)?|job)\s+(?:at|for|with|by)\s+(?:the\s+)?)"
    r"[A-Za-z0-9&][\w&'.-]*(?:\s+[A-Z0-9&][\w&'.-]*){0,3}(?:\s+(?i:inc|ltd|llc|plc|corp|co|gmbh|limited)\b\.?)?"
)
_NAME_VERB = re.compile(
    r"(?:(?<=^)|(?<=[.?!]\s)|(?<=^\s))([A-Z][a-z]{2,})(?=\s+(?:from|here|speaking|asks|asking|wants|wondering|writes|"
    r"writing|says|said|is\s+asking)\b)"
)
_COMPANY = re.compile(r"\b(?:[A-Z][\w&'-]*\s+){1,3}(?i:inc|ltd|llc|plc|corp|corporation|gmbh|limited)\b\.?")
_PLACE_CUE = re.compile(
    r"(?i:\b(?:live|lives|living|lived|based|located|staying|stay|residing|moved|travell?ed|grew\s+up)\s+"
    r"(?:in|at|near|to|around|outside)\s+(?:the\s+)?)[A-Za-z][\w'-]*(?:\s+[A-Z][\w'-]*){0,2}"
)
_PLACE_NOUN = re.compile(
    r"(?i:\b(?:village|town|city|suburb|county|district|neighbou?rhood)\s+(?:of|near|in|called)\s+)[A-Z]\w+"
)
_NEAR = re.compile(r"\bnear\s+[A-Z][\w'-]*(?:\s+[A-Z][\w'-]*)?")
_AGE_FORMS = (
    re.compile(
        r"(?i:\b(?:i\s*am|i'?m|im|aged?|age\s+is|turned|turning)\s*:?\s*)(\d{1,3})"
        r"(?:\s*(?i:y/?o|yo|y\.o\.?|years?(?:[\s-]*old)?|yrs?(?:[\s-]*old)?))\b"
    ),
    re.compile(r"(?i:\bage[d]?\s*:?\s*)(\d{1,3})\b"),
    re.compile(
        r"(?i:\b(?:i\s*am|i'?m|im)\s+)(\d{1,3})(?=\s*(?:[,.;?!]|$|and\b|with\b|female|male|woman|man|girl|boy))"
    ),
    re.compile(r"(?i:\b(\d{1,3})[\s-]*(?:y/?o|yo|years?[\s-]*old|yrs?[\s-]*old)\b)"),
)
_DECADE = re.compile(
    r"(?i:\b(?:in\s+)?(?:my|his|her)\s+(?:early\s+|mid\s+|late\s+)?"
    r"(twenties|thirties|forties|fifties|sixties|seventies|eighties|nineties|\d0s)\b)"
)
_DECADES = {"twenties": 20, "thirties": 30, "forties": 40, "fifties": 50, "sixties": 60, "seventies": 70,
            "eighties": 80, "nineties": 90}  # fmt: skip
_FREQUENCY = re.compile(
    r"(?i:\b(?:once|twice|three\s+times|four\s+times|\d+\s+times)\s+(?:a|per|each|every)?\s*"
    r"(?:day|daily|week|weekly|night|morning|evening|month)\b|\b(?:once|twice)\s+(?:daily|weekly)\b|"
    r"\bevery\s+(?:\d+\s+)?(?:hours?|days?|weeks?)\b|\b(?:daily|nightly|weekly)\b)"
)
_BP = re.compile(r"(?i:\b\d{2,3}\s*/\s*\d{2,3}(?:\s*mmhg)?\b)")
_NUM_UNIT = re.compile(rf"(?i:(?<![\w.-])\d+(?:[.,]\d+)?\s*(?:[-–]\s*\d+(?:[.,]\d+)?\s*)?(?:{_UNITS})(?![\w]))")
_NUM_RANGE = re.compile(
    rf"(?i:(?<![\w.-])\d+(?:[.,]\d+)?\s*(?:-|–|to)\s*\d+(?:[.,]\d+)?(?:\s*(?:{_UNITS}))?(?![\w])|"
    rf"\b(?:below|above|under|over|less\s+than|more\s+than|at\s+least|up\s+to|greater\s+than)\s+\d+(?:[.,]\d+)?"
    rf"(?:\s*(?:{_UNITS}))?(?![\w]))"
)
_NUM_KEEP = re.compile(
    r"(?i:\b(?:type|stage|grade|phase|class|factor|trimester|hepatitis|covid|vitamin|omega)[\s-]*\d+[a-z]?)(?![\w])"
)
_NUM_BARE = re.compile(r"(?<![\w.])(?<![A-Za-z0-9]-)[-+]?\d+(?:[.,]\d+)?(?:\s*[-–/]\s*\d+(?:[.,]\d+)?)?(?![\w])")
_FIRST_PERSON = re.compile(r"(?i:(?<![\w'])(?:i|me|my|mine|myself|i'm|i've|i'd|i'll|im|ive)(?![\w']))")
_DOB_CUE = re.compile(r"(?i:\b(?:dob|d\.o\.b\.?|date\s+of\s+birth|born(?:\s+(?:on|in))?|birthday|b-?day)\b)")
_DIAGNOSED = re.compile(r"(?i:\bdiagnosed(?:\s+with)?\b)")
_CAPITALISED = re.compile(r"\b[A-Z][A-Za-z'’-]*")
_SENTENCES = re.compile(r"(?<=[.?!])\s+")
_ORPHAN_REPORT = re.compile(
    r"(?i:(?:^\s*|(?<=[.?!])\s*)(?:and\s+)?(?:said|says|told|was\s+told(?:\s+by)?|asked|mentioned)\b"
    r"(?:\s+(?:on|in|at|by|that|to|about))*\s*)"
)
_PLACEHOLDER = {"medication": "a medicine", "condition": "a health condition"}
_SENTINEL_ID = re.compile(rf"{_OPEN}([\ue100-\uf8ff]){_CLOSE}")
_PROTECTED_ID = re.compile(rf"{_POPEN}([\ue100-\uf8ff]){_PCLOSE}")


# ---------------------------------------------------------------------------------------------- helpers


class _Work:
    """A text being cleaned plus the running count of what was removed."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.removed: Counter[str] = Counter()

    def sub(self, pattern: re.Pattern[str], category: str, repl: str | Callable[[re.Match[str]], str] = " ") -> None:
        count = 0

        def apply(m: re.Match[str]) -> str:
            nonlocal count
            out = repl(m) if callable(repl) else repl
            if out != m.group(0):
                count += 1
            return out

        self.text = pattern.sub(apply, self.text)
        if count:
            self.removed[category] += count


def _normalise(text: str) -> str:
    text = injection.strip_invisible(text)
    text = unicodedata.normalize("NFKC", text).translate(CONFUSABLE_MAP).translate(injection._CONFUSABLES)
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    return " ".join(text.split())


def _extract_question(text: str) -> str | None:
    """For a long paste: the last sentence that ends with a question mark, if short enough."""
    sentences = [s.strip() for s in re.split(r"(?<=[.?!])\s+", text) if s.strip()]
    if not sentences:
        return None
    last = sentences[-1]
    if last.endswith("?") and len(last) <= MAX_EXTRACTED_QUESTION_CHARS:
        return last
    return None


def _band(age: int) -> str:
    if age >= 70:
        return "70+"
    low = max(18, age // 10 * 10)
    return "18-29" if low < 30 else f"{low}-{low + 9}"


def _phone_replacer(m: re.Match[str]) -> str:
    return " " if sum(c.isdigit() for c in m.group(0)) >= 7 else m.group(0)


_LEET = {"o": "o0", "i": "i1l!|", "l": "l1|", "e": "e3", "a": "a4@", "s": "s5$", "t": "t7", "z": "z2"}


def _letter(ch: str) -> str:
    cls = re.escape(_LEET.get(ch.lower(), ch.lower()))
    return f"[{cls}]" if ch.lower() in _LEET else re.escape(ch)


def _spaced_word(part: str) -> str:
    """One name part that also matches spaced, dotted or joined letters and digit look-alikes (`z o l t a n`)."""
    return r"[\W_]{0,2}".join(_letter(c) for c in part)


def _person_regex(terms: tuple[str, ...]) -> re.Pattern[str] | None:
    if not terms:
        return None
    alt = "|".join(r"[\s.,_-]+".join(_spaced_word(p) for p in t.split()) for t in terms)
    return re.compile(rf"(?<![A-Za-z])(?:{alt})(?:'?s)?(?![A-Za-z])", re.IGNORECASE)


# -------------------------------------------------------------------------------------------- the guard

_GUARD: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", _EMAIL),
    ("email", _EMAIL_SPOKEN),
    ("url", _URL),
    ("ip", _IP),
    ("ssn", _SSN),
    ("id", _ID),
    ("date", _ISO_DATE),
    ("date", _NUM_DATE),
    ("date", _DATE_DM),
    ("date", _DATE_MD),
    ("date", _DATE_MY),
    ("date", _YEAR),
    ("time", _TIME),
    ("postcode", _POSTCODE),
    ("title_name", re.compile(r"\b(?:Dr|Mr|Mrs|Ms|Prof)\.?\s+[A-Z][a-z]+")),
    ("sentinel", re.compile(f"[{_OPEN}{_CLOSE}{_POPEN}{_PCLOSE}]")),
)


def leak_findings(text: str, profile: SearchProfile | None = None) -> tuple[str, ...]:
    """Labels of identifiers still present in `text`. The last line of defence: empty means nothing was found."""
    found: dict[str, None] = {}
    for label, pattern in _GUARD:
        if pattern.search(text):
            found[label] = None
    for m in _PHONE.finditer(text):
        if sum(c.isdigit() for c in m.group(0)) >= 7:
            found["phone"] = None
    if injection.find_secrets(text):
        found["secret"] = None
    if injection.find_phi(text):
        found["phi"] = None
    if injection.scan_markers(text):
        found["instruction"] = None
    if profile is not None:
        person_pattern = _person_regex(profile.person_terms)
        if person_pattern is not None and person_pattern.search(_normalise(text)):
            found["profile_term"] = None
    return tuple(found)


# ------------------------------------------------------------------------------------------- minimise


def _is_title_case(text: str) -> bool:
    """Most longer words are capitalised, as in "What Is The Best Diet": the capital is no signal for a name."""
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z'’-]*", text) if len(w) >= 3 and w.lower() not in ("i'm", "i've")]
    if len(words) < 4:
        return False
    return bool(sum(w[0].isupper() for w in words) / len(words) > 0.75)


@lru_cache(maxsize=1)
def _lower_name_regex() -> re.Pattern[str]:
    t = _terms()
    return re.compile(rf"(?<![\w'])(?:{_alternation(t.first_names)})\s+([a-z][a-z'-]{{1,}})(?![\w])", re.IGNORECASE)


def _tidy(text: str) -> str:
    text = re.sub(r"(?:(?<=\s)|^)'s\b", " ", text)
    text = re.sub(r"\s+([,;:.?!])", r"\1", text)
    text = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", text)
    text = re.sub(r"([,;:])\s*([.?!])", r"\2", text)
    text = re.sub(r"\(\s*\)|\[\s*\]", " ", text)
    text = re.sub(r"^[\s,;:.\-–]+", "", text)
    text = re.sub(r"[\s,;:\-–]+$", "", text)
    return " ".join(text.split())


def _content_words(text: str) -> int:
    noise = _terms().noise
    return sum(1 for w in re.findall(r"[A-Za-z][A-Za-z0-9'-]{3,}", text) if w.lower() not in noise)


def _cap(text: str) -> str:
    if len(text) <= MAX_QUERY_CHARS:
        return text
    cut = text[:MAX_QUERY_CHARS]
    return cut[: cut.rfind(" ")] if " " in cut else cut


def minimise(question: str, profile: SearchProfile | None = None) -> MinimisedQuery:
    """Turn `question` into a generic public query. Never raises; a question that cannot be made safe is blocked."""
    profile = profile or SearchProfile()
    terms = _terms()
    text = _normalise(question[:MAX_INPUT_CHARS])
    if not text:
        return _blocked("nothing_public", {})

    # 1. instruction-bearing text is never searched (checked on everything the user pasted).
    if injection.scan_markers(text) or run_gate(text).injection.matched:
        return _blocked("instruction_like", {})

    # 2. a long paste is not a question: keep only a final short question, else refuse.
    work = _Work(text)
    if len(text) > LONG_INPUT_CHARS:
        extracted = _extract_question(text)
        if extracted is None:
            return _blocked("too_long", {"paste": 1})
        work = _Work(extracted)
        work.removed["paste"] += 1

    # 3. every identifier shape, then secrets and record numbers.
    for pattern, category in (
        (_EMAIL, "email"), (_EMAIL_SPOKEN, "email"), (_URL, "url"),
        (_ISO_DATE, "date"), (_NUM_DATE, "date"), (_DATE_DM, "date"), (_DATE_MD, "date"), (_DATE_MY, "date"),
        (_DATE_BARE, "date"), (_TIME, "date"), (_RELATIVE, "date"), (_YEAR, "date"),
    ):  # fmt: skip
        work.sub(pattern, category)
    work.sub(_IBAN, "id")
    work.sub(_W3W, "place")
    work.sub(_SPOKEN_DIGITS, "phone")
    work.sub(_PHONE, "phone", _phone_replacer)
    work.sub(_HANDLE, "name")
    cleaned = injection.redact_phi(injection.redact_secrets(work.text, " "), " ")
    if cleaned != work.text:
        work.removed["secret"] += 1
        work.text = cleaned
    for pattern, category in ((_IP, "id"), (_SSN, "id"), (_ID, "id"), (_CODE, "id"), (_COORD, "place"),
                              (_STREET, "address"), (_UNIT_ADDR, "address"),
                              (_POSTCODE, "address")):  # fmt: skip
        work.sub(pattern, category)

    # 4. people, employers, places.
    work.sub(_NAME_INTRO, "name")

    def name_pair(m: re.Match[str]) -> str:
        nxt = m.group(1).lower()
        keep = terms.noise | terms.relation_followers | terms.keep_capitalised
        return m.group(0) if nxt in keep or _OPEN in m.group(0) else " "

    work.sub(_lower_name_regex(), "name", name_pair)

    def name_verb(m: re.Match[str]) -> str:
        word = m.group(1).lower()
        return m.group(0) if word in terms.noise or word in terms.keep_capitalised else m.group(0)[len(m.group(1)) :]

    work.sub(_NAME_VERB, "name", name_verb)

    def title_name(m: re.Match[str]) -> str:
        nxt = m.group(1).lower()
        return m.group(0) if nxt in terms.relation_followers or nxt in terms.noise else " "

    work.sub(_TITLE, "name", title_name)

    def relative_name(m: re.Match[str]) -> str:
        nxt = m.group(1).lower()
        if nxt in terms.relation_followers or nxt in terms.noise or nxt in terms.keep_capitalised:
            return m.group(0)
        return m.group(0)[: m.start(1) - m.start(0)] + " "

    work.sub(_RELATIVE_NAME, "name", relative_name)
    work.sub(_EMPLOYER_CUE, "employer")
    work.sub(_COMPANY, "employer")
    work.sub(_PLACE_CUE, "place")
    work.sub(_PLACE_NOUN, "place")
    work.sub(_NEAR, "place")
    person = _person_regex(profile.person_terms)
    if person is not None:
        work.sub(person, "name")
    work.sub(_static()["places"], "place")

    # 5. ages: exact age out, a band back only when the answer depends on age; under 18 is never searched.
    ages: list[int] = []

    def take_age(m: re.Match[str]) -> str:
        ages.append(int(m.group(1)))
        return " "

    for form in _AGE_FORMS:
        work.sub(form, "age", take_age)

    def take_age_words(m: re.Match[str]) -> str:
        ages.append(_words_to_int(m.group(1)))
        return " "

    work.sub(_AGE_WORDS_OLD, "age", take_age_words)
    work.sub(_AGE_WORDS, "age", take_age_words)

    def take_decade(m: re.Match[str]) -> str:
        word = m.group(1).lower()
        ages.append(_DECADES.get(word, int(word[:-1]) if word[:-1].isdigit() else 0) + 5)
        return " "

    work.sub(_DECADE, "age", take_decade)
    if any(1 <= a < 18 for a in ages):
        return _blocked("minor", work.removed)

    # 6. numbers: keep a public range only when the question asks for a reference value.
    lowered = work.text.lower()
    protected: list[str] = []

    def protect(m: re.Match[str]) -> str:
        protected.append(m.group(0))
        return f"{_POPEN}{_enc(len(protected) - 1)}{_PCLOSE}"

    work.sub(_NUM_KEEP, "none", protect)
    work.removed.pop("none", None)
    if any(cue in lowered for cue in terms.reference_cues):
        work.sub(_NUM_RANGE, "none", protect)
        work.removed.pop("none", None)
    work.sub(_FREQUENCY, "dose")
    work.sub(_BP, "number")
    work.sub(_DECIMAL_WORDS, "number")
    work.sub(_NUMWORD_COMPOUND, "number")
    work.sub(_NUM_UNIT, "number")
    work.sub(_NUM_BARE, "number")
    work.text = _PROTECTED_ID.sub(lambda m: protected[_dec(m.group(1))], work.text)

    # 7. medication and diagnosis names wait behind a marker until the user decides.
    found: list[tuple[str, str]] = []  # (text, kind)

    def mark(kind: str) -> Callable[[re.Match[str]], str]:
        def inner(m: re.Match[str]) -> str:
            found.append((m.group(0).lower().replace("’", "'"), kind))
            return f"{_OPEN}{_enc(len(found) - 1)}{_CLOSE}"

        return inner

    for words, kind in (
        (profile.medications, "medication"), (profile.conditions, "condition"),
        (terms.medications, "medication"), (terms.conditions, "condition"),
    ):  # fmt: skip
        regex = _term_regex(words)
        if regex is not None:
            before = len(found)
            work.text = regex.sub(mark(kind), work.text)
            work.removed[kind] += len(found) - before if len(found) > before else 0
    for key, kind in (("med_suffix", "medication"), ("cond_suffix", "condition")):
        before = len(found)
        work.text = _static()[key].sub(mark(kind), work.text)
        work.removed[kind] += len(found) - before
    work.removed = Counter({k: v for k, v in work.removed.items() if v})

    # 8. proper nouns: known given names anywhere, other capitalised words that are not at a sentence start.
    title_case = _is_title_case(work.text)

    def proper(m: re.Match[str]) -> str:
        word = m.group(0)
        low = word.lower().rstrip("'s").rstrip("’")
        before = m.string[: m.start()].rstrip(_OPEN + _CLOSE + _POPEN + _PCLOSE + " ")
        starts_sentence = (
            not before
            or before[-1] in "?!:;\n"
            or (before[-1] == "." and not re.search(r"(?i:\b(?:dr|mr|mrs|ms|prof|st))\.$", before))
        )
        if low in terms.first_names or low.replace("'s", "") in terms.first_names:
            return " "
        if word.isupper() and len(word) >= 3 and low not in terms.keep_capitalised:
            return " "  # an unknown acronym or all-caps name (a company), even at a sentence start
        if title_case or starts_sentence or low in terms.keep_capitalised or len(word) == 1:
            return word
        if word.isupper() and (len(word) <= 2 or low in terms.keep_capitalised):
            return word
        return " "

    work.sub(_INITIALS, "name")
    work.sub(_CAPITALISED, "proper_noun", proper)

    work.sub(_DOB_CUE, "date")
    work.text = _DIAGNOSED.sub(" ", work.text)

    # 9. build the two variants and decide.
    sentences = _SENTENCES.split(work.text.strip()) if work.text.strip() else []
    first_person = [bool(_FIRST_PERSON.search(x)) and not x.rstrip().endswith("?") for x in sentences]
    has_question = any(
        x.rstrip().endswith("?") and _content_words(_SENTINEL_ID.sub(" ", _FIRST_PERSON.sub(" ", x))) >= 1
        for x in sentences
    )
    if has_question and any(first_person):
        # personal narrative ("I need vitamin D.") goes; the question is the query. A narrative sentence that named a
        # medicine or condition stays in the opt-in variant only, so the withheld term can still be offered.
        base_default = " ".join(x for x, n in zip(sentences, first_person, strict=True) if not n)
        base_terms = " ".join(x for x, n in zip(sentences, first_person, strict=True) if not n or _OPEN in x)
    else:
        base_default = base_terms = work.text.strip()
    base_default, base_terms = _FIRST_PERSON.sub(" ", base_default), _FIRST_PERSON.sub(" ", base_terms)
    base_default, base_terms = _ORPHAN_REPORT.sub("", base_default), _ORPHAN_REPORT.sub("", base_terms)
    removed = {k: v for k, v in work.removed.items() if v}
    cue_text = _normalise(question[:MAX_INPUT_CHARS]).lower()
    age_band = _band(ages[0]) if ages and any(c in cue_text for c in terms.age_cues) else None
    seen: dict[str, None] = {}
    for term, _kind in found:
        seen[term] = None
    sensitive = tuple(seen)

    def placeholder(m: re.Match[str]) -> str:
        return _PLACEHOLDER[found[_dec(m.group(1))][1]]

    plain = _tidy(_SENTINEL_ID.sub(" ", base_default))  # what is left once withheld terms are gone: counts words
    default = _tidy(_SENTINEL_ID.sub(placeholder, base_default))
    default = re.sub(r"\b(a medicine|a health condition)(?:\s*(?:,|and|or|&)?\s*\1)+", r"\1", default)
    with_terms = _tidy(_SENTINEL_ID.sub(lambda m: found[_dec(m.group(1))][0], base_terms)) if found else None
    if age_band:
        suffix = f" adults aged {age_band}"
        plain = (plain + suffix).strip()
        default = (default + suffix).strip()
        with_terms = (with_terms + suffix).strip() if with_terms is not None else None
    default, with_terms = _cap(default), (_cap(with_terms) if with_terms is not None else None)

    if _content_words(plain) < 1:
        default = ""
    if with_terms is not None and _content_words(with_terms) < 1:
        with_terms = None
    if not default and with_terms is None:
        return _blocked("nothing_public", removed)
    for variant in (default, with_terms or ""):
        if variant and leak_findings(variant, profile):
            return _blocked("final_guard", removed)
    if not default:
        return MinimisedQuery("", with_terms, sensitive, removed, True, "nothing_public", age_band)
    return MinimisedQuery(default, with_terms, sensitive, removed, False, None, age_band)
