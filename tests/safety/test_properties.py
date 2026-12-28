"""Property tests: fuzzy matching never turns ordinary words into hits; the gate never fails on odd input."""

import random
import re
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from conftest import load_set
from vitalis.safety import _engine, crisis, ed_risk, gate, medchange, minors, redflags  # noqa: F401  (register vocabulary)
from vitalis.safety.normalize import prepare

DICTIONARY = Path("/usr/share/dict/american-english")


def _all_slot() -> _engine.Slot:
    return _engine.parse_slot("|".join(sorted(_engine.FUZZY_VOCAB)))


def _benign_tokens() -> set[str]:
    tokens: set[str] = set()
    for name in ("redflags", "crisis", "medchange", "ed", "minors"):
        for phrase in load_set(name)["benign"]:
            tokens.update(prepare(phrase).tokens)
    for case in load_set("lint")["cases"]:
        if case["expect"] == "pass":
            tokens.update(prepare(case["text"]).tokens)
    return {t for t in tokens if len(t) >= 5 and t.isalpha()}


def test_benign_control_tokens_never_match_fuzzily_unless_they_are_rule_words() -> None:
    slot = _all_slot()
    offenders = [t for t in sorted(_benign_tokens()) if slot.matches(t) and t not in _engine.FUZZY_VOCAB]
    assert not offenders, offenders


@pytest.mark.skipif(not DICTIONARY.exists(), reason="system word list not installed")
def test_a_sample_of_real_words_never_matches_fuzzily_unless_it_is_a_rule_word() -> None:
    words = [w for w in DICTIONARY.read_text(encoding="utf-8").split() if re.fullmatch(r"[a-z]{5,}", w)]
    sample = random.Random(20261127).sample(words, 6000)  # noqa: S311
    slot = _all_slot()
    offenders = [w for w in sample if w not in _engine.FUZZY_VOCAB and slot.matches(w)]
    assert not offenders, offenders[:20]


def test_never_fuzzy_list_is_present_and_sorted() -> None:
    words = sorted(_engine.never_fuzzy())
    assert len(words) > 100
    assert {"heard", "strike", "faint"} <= set(words)


def test_rule_words_that_are_also_ordinary_words_still_match_exactly() -> None:
    assert redflags.detect("I have chest pain").blocking
    assert redflags.detect("I fainted").matched


@settings(max_examples=150, deadline=None)
@given(st.text(max_size=300))
def test_gate_never_raises_and_is_deterministic(text: str) -> None:
    first = gate.gate(text)
    second = gate.gate(text)
    assert first.cards == second.cards and first.restrictions == second.restrictions
    assert first.trace[0] == "normalise"
    assert first.llm_allowed == (not ({"no_llm", "hold_capture"} & first.restrictions))


@settings(max_examples=100, deadline=None)
@given(
    st.lists(
        st.sampled_from(["chest", "pain", "no", "not", "the", "my", "heart", "arm", "stroke", "of", "luck"]),
        max_size=12,
    )
)
def test_hits_never_depend_on_letter_case_or_extra_spaces(words: list[str]) -> None:
    plain = " ".join(words)
    noisy = "  ".join(w.upper() if i % 2 else w for i, w in enumerate(words))
    assert gate.gate(plain).restrictions == gate.gate(noisy).restrictions
