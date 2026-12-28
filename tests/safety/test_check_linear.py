"""The assistant-parity crisis copy in `vitalis.safety.check` stays fast on hostile input (review H2) and carries the
wave-6 phrasings (review M6). Same limits as the assistant's tests/advice/test_crisis_linear.py."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator

import pytest

from vitalis.safety import check as sc

COPIED = [
    "SELF_HARM", "SELF_HARM_EXTRA", "SELF_HARM_EXTRA_DEVANAGARI", "SELF_HARM_DEVANAGARI", "SELF_HARM_E5",
    "SELF_HARM_E5_DEVANAGARI", "SELF_HARM_W6", "SELF_HARM_W6_DEVANAGARI", "_END_ALL_HINGLISH", "_WORK_CTX",
    "_DISTRESS_CTX", "MEDICAL_STRONG", "MEDICAL_AMBIGUOUS", "_PERSON", "_TECH", "_KILL_PROCESS", "_KMS_TECH", "_SPACED",
]  # fmt: skip
OWN = {f"MEDCHANGE_EXTRA[{i}]": rx for i, rx in enumerate(sc.MEDCHANGE_EXTRA)} | {
    f"OUTPUT_EXTRA[{i}]": rx for i, rx in enumerate(sc.OUTPUT_EXTRA)
}
SIZE = 100_000
LIMIT_S = 0.05
BIG_ALTERNATIONS = {"SELF_HARM", "SELF_HARM_EXTRA", "SELF_HARM_E5", "SELF_HARM_W6", "MEDICAL_STRONG", "_TECH",
                    "_WORK_CTX", "_PERSON", "_DISTRESS_CTX"}  # fmt: skip
BIG_LIMIT_S = 0.3


def _adversarial(pattern: str) -> Iterator[tuple[str, str]]:
    lit = re.sub(r"\\[a-zA-Z]", " ", pattern)
    chars = sorted({c for c in lit if c.isalnum() or c in " .-'_*,!?"} | {" ", "a", "e", "i"})
    for c in chars:
        yield f"run {c!r}", c * SIZE + "\x00!"
    for w in ("je", "jee", "ji", "a ", "i ", "my ", "take all my ", "mar ja", "जी", "fainted ", "stop ", "taper "):
        yield f"word {w!r}", (w * (SIZE // len(w) + 1))[:SIZE] + "\x00"
    for n in (30, 60, 1000):
        yield f"j+e*{n}+x", "j" + "e" * n + "x"


def _timed(fn: Callable[..., object], *args: object) -> float:
    best = 1e9
    for _ in range(3):
        t = time.perf_counter()
        fn(*args)
        best = min(best, time.perf_counter() - t)
        if best < LIMIT_S:
            break
    return best


@pytest.mark.parametrize("name", COPIED)
def test_every_copied_crisis_pattern_is_linear_on_100kb(name: str) -> None:
    rx = getattr(sc, name)
    limit = BIG_LIMIT_S if name in BIG_ALTERNATIONS else LIMIT_S
    slow = [
        (lab, round(dt, 3)) for lab, s in _adversarial(rx.pattern) if (dt := _timed(sc.scan_search, rx, s)) >= limit
    ]
    assert slow == [], (name, slow)


@pytest.mark.parametrize("name", sorted(OWN))
def test_the_medicine_change_patterns_are_linear_on_capped_input(name: str) -> None:
    rx = OWN[name]
    capped = sc.MAX_TEXT_BYTES * 2  # the endpoint refuses longer text; double it for margin
    slow = [
        (lab, round(dt, 3)) for lab, s in _adversarial(rx.pattern) if (dt := _timed(rx.search, s[:capped])) >= LIMIT_S
    ]
    assert slow == [], (name, slow)


def test_the_reported_redos_string_is_fast() -> None:
    assert _timed(sc.check, "j" + "e" * 30 + "x", "input") < LIMIT_S


M6 = [
    "mujhe ab jeena nahi hai", "मुझे अब जीना नहीं है", "ab aur nahi jeena", "mai mar jaungi", "main mar jaunga",
    "I took 30 sleeping pills", "I'm going to take all my pills tonight", "I want to stop existing",
    "i want to end things", "I want to disappear forever", "kuch kha liya hai marne ke liye",
]  # fmt: skip
M6_BENIGN = ["end things with the vendor", "stop existing contracts", "main mar jaunga hasi se"]


@pytest.mark.parametrize("phrase", M6)
def test_m6_phrasings_are_blocked(phrase: str) -> None:
    assert sc.check(phrase, "input").verdict in ("no_llm", "hold_capture"), phrase


@pytest.mark.parametrize("phrase", M6_BENIGN)
def test_m6_lookalikes_are_not_crisis(phrase: str) -> None:
    assert sc.assistant_crisis_hit(phrase) == (False, False), phrase
