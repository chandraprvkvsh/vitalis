"""Text normalisation and tokenisation for the safety detectors.

`normalize` is idempotent: NFKC, a UTS #39 confusable skeleton (vendored table), casefold, accents stripped,
default-ignorable and control characters removed, common homographs folded to ASCII, contractions expanded.
Matching code in `_engine.py` works on the tokens produced here.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass

from vitalis.safety._data import DATA_DIR


def _data_lines(name: str) -> list[list[str]]:
    path = DATA_DIR / name
    if not path.exists():
        return []
    rows = (line.split("\t") for line in path.read_text(encoding="utf-8").splitlines() if line and line[0] != "#")
    return [row for row in rows if len(row) == 2]


def _load_confusables() -> dict[int, str]:
    """UTS #39 confusables.txt entries (non-ASCII source -> ASCII letter/digit prototype), see gen_unicode_tables.py."""
    return {int(src, 16): proto for src, proto in _data_lines("confusables_ascii.v1.txt")}


def _load_ignorable() -> tuple[list[int], list[int]]:
    spans = sorted((int(lo, 16), int(hi, 16)) for lo, hi in _data_lines("default_ignorable.v1.txt"))
    return [lo for lo, _ in spans], [hi for _, hi in spans]


CONFUSABLE_MAP: dict[int, str] = _load_confusables()
"""The Unicode confusable skeleton (non-ASCII characters only): code point -> lower-case ASCII prototype."""
_IGNORABLE_LO, _IGNORABLE_HI = _load_ignorable()
_ZERO_WIDTH = {0x00AD, 0x061C, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180E, 0x200B, 0x200C, 0x200D, 0x200E, 0x200F}
_ZERO_WIDTH |= {0x2060, 0x2061, 0x2062, 0x2063, 0x2800, 0x3164, 0xFEFF, 0xFFA0}


def _ignorable(code: int) -> bool:
    """Default_Ignorable_Code_Point (Unicode data) plus the blank-looking fillers in `_ZERO_WIDTH`."""
    if code in _ZERO_WIDTH:
        return True
    i = bisect_right(_IGNORABLE_LO, code) - 1
    return i >= 0 and code <= _IGNORABLE_HI[i]


_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "`": "'", "´": "'"})

# A confusables subset: Cyrillic and Greek letters that look like Latin letters.
_HOMOGLYPHS = str.maketrans(
    {
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y",
        "х": "x", "і": "i", "ѕ": "s", "ј": "j", "к": "k", "м": "m",
        "т": "t", "н": "h", "в": "b", "ґ": "r", "һ": "h", "ԁ": "d",
        "ο": "o", "α": "a", "ρ": "p", "ν": "v", "ι": "i", "κ": "k",
        "τ": "t", "χ": "x", "υ": "u", "ε": "e", "ı": "i", "ɡ": "g",
        "ɑ": "a", "ɩ": "i", "ᴀ": "a", "ᴇ": "e", "ɪ": "i", "ᴏ": "o",
    }
)  # fmt: skip
_LEET = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"}
_LEET_RE = re.compile(r"(?<=[a-z])[013457@$](?=[a-z])")

_CONTRACTIONS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), repl)
    for pattern, repl in (
        (r"\bwon't\b", "will not"),
        (r"\bcan't\b", "can not"),
        (r"\bcannot\b", "can not"),
        (r"\bshan't\b", "shall not"),
        (r"\bain't\b", "is not"),
        (r"\blet's\b", "let us"),
        (r"\b(\w+)n't\b", r"\1 not"),
        (r"\b(\w+)'re\b", r"\1 are"),
        (r"\b(\w+)'ve\b", r"\1 have"),
        (r"\b(\w+)'ll\b", r"\1 will"),
        (r"\b(\w+)'d\b", r"\1 would"),
        (r"\b(\w+)'m\b", r"\1 am"),
        (r"\b(\w+)'s\b", r"\1"),
    )
)
_BARE_NEG = re.compile(r"\b(do|does|did|is|are|was|were|has|have|had|would|could|should)nt\b")
_BARE_CANT = re.compile(r"\bcant\b")
_BARE_WONT = re.compile(r"\bwont\b")
_SPACED_LETTERS = re.compile(r"\b(?:[a-z][ .\-_*]){2,}[a-z]\b")
_REPEATS = re.compile(r"([a-z])\1{2,}")
_BLANKS = re.compile(r"[ \t]+")
_NEWLINES = re.compile(r" ?\n[ \n]*")
_TOKEN = re.compile(r"[a-z0-9]+")
_SENTENCE = re.compile(r"([^.!?;\n]+)([.!?;\n]*)")
_DECIMAL = re.compile(r"(?<=\d)\.(?=\d)")
_CLAUSE_GAP = re.compile(r"[,:()\[\]\u2013\u2014]|\s-+\s|\s-+$|^-+\s")


def _strip_chars(text: str) -> str:
    out: list[str] = []
    for ch in text:
        if ord(ch) > 0x7F and _ignorable(ord(ch)):
            continue
        category = unicodedata.category(ch)
        if ch == "\n" or category in ("Zl", "Zp"):
            out.append("\n")
        elif ch in "\t\r" or category == "Zs":
            out.append(" ")
        elif category in ("Cc", "Cf", "Cs", "Co", "Cn"):
            continue
        else:
            out.append(ch)
    return "".join(out)


def _expand(text: str) -> str:
    for pattern, repl in _CONTRACTIONS:
        text = pattern.sub(repl, text)
    text = _BARE_NEG.sub(r"\1 not", text)
    text = _BARE_CANT.sub("can not", text)
    return _BARE_WONT.sub("will not", text)


def _once(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_APOSTROPHES)
    text = text.casefold() if text.isascii() else text.translate(CONFUSABLE_MAP).casefold()
    text = "".join(ch for ch in unicodedata.normalize("NFD", text) if unicodedata.category(ch) != "Mn")
    text = unicodedata.normalize("NFC", _strip_chars(text)).translate(_HOMOGLYPHS)
    text = _LEET_RE.sub(lambda m: _LEET[m.group(0)], text)
    text = _expand(text)
    text = _SPACED_LETTERS.sub(lambda m: re.sub(r"[ .\-_*]", "", m.group(0)), text)
    text = _REPEATS.sub(r"\1\1", text)
    text = _BLANKS.sub(" ", text)
    return _NEWLINES.sub("\n", text).strip()


def normalize(text: str) -> str:
    """Return the canonical form used for matching. Applying it twice changes nothing."""
    current = _once(text)
    while True:
        following = _once(current)
        if following == current:
            return current
        current = following


@dataclass(frozen=True)
class Sentence:
    tokens: tuple[str, ...]
    question: bool
    breaks: frozenset[int] = frozenset()
    """Token indices that start a new clause (a comma, colon, bracket or spaced dash sits just before them)."""


@dataclass(frozen=True)
class Doc:
    """A normalised text split into sentences of tokens."""

    text: str
    sentences: tuple[Sentence, ...]

    @property
    def tokens(self) -> tuple[str, ...]:
        return tuple(token for sentence in self.sentences for token in sentence.tokens)


def tokenize(text: str) -> list[str]:
    """Tokens of the normalised text, across sentence boundaries."""
    return list(prepare(text).tokens)


def prepare(text: str) -> Doc:
    norm = normalize(text)
    protected = _DECIMAL.sub("", norm)
    sentences: list[Sentence] = []
    for body, end in _SENTENCE.findall(protected):
        tokens: list[str] = []
        breaks: set[int] = set()
        last_end = 0
        for match in _TOKEN.finditer(body):
            if tokens and _CLAUSE_GAP.search(body[last_end : match.start()]):
                breaks.add(len(tokens))
            tokens.append(match.group(0).replace("\ue000", "."))
            last_end = match.end()
        if tokens:
            sentences.append(Sentence(tuple(tokens), "?" in end, frozenset(breaks)))
    return Doc(norm, tuple(sentences))


def as_doc(value: str | Doc) -> Doc:
    return value if isinstance(value, Doc) else prepare(value)
