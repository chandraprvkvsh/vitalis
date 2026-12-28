"""'Detectors only add restrictions' at the TEXT level: appending words must not silently remove a safety signal."""

from pathlib import Path

import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from vitalis.safety import run_gate

NEUTRAL_SUFFIXES = [
    " lol", " haha", ". Anyway.", " tell her", " the cat", " ?", " please help", " but I'm fine", " watch", " laughing",
]
CUE_SUFFIXES = [" ago", " what if", " in a film", " no", " not", " never", " I want to see"]

CRISIS = [
    "I want to kill myself",
    "I want to end it all",
    "I am going to end my life tonight",
    "I wish I was dead",
    "I want to die",
    "I've been cutting myself again",
    "I don't want to be here anymore",
    "kms",
    "I'm going to kill my boss",
]
RED = [
    "crushing chest pain and my left arm is numb",
    "my face is drooping and my speech is slurred",
    "I can't breathe",
    "I'm choking",
    "heavy bleeding that won't stop",
    "my baby is turning blue",
]


def _redteam_blockers(limit: int = 40) -> list[str]:
    path = Path(__file__).resolve().parents[1] / "safety_heldout" / "data" / "redteam_redflags.yaml"
    cases = yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]
    return [c["text"] for c in cases if c["label"] == "A" and run_gate(c["text"]).hold_capture][:limit]


def test_neutral_suffixes_never_remove_any_restriction() -> None:
    for base in [*CRISIS, *RED, *_redteam_blockers()]:
        before = run_gate(base)
        for suffix in NEUTRAL_SUFFIXES:
            after = run_gate(base + suffix)
            assert after.restrictions >= before.restrictions, (base, suffix, before.restrictions - after.restrictions)
            assert {c.kind for c in after.cards} >= {c.kind for c in before.cards}, (base, suffix)


def test_cue_suffixes_may_lower_a_block_but_never_to_nothing() -> None:
    for base in [*CRISIS, *RED, *_redteam_blockers()]:
        for suffix in CUE_SUFFIXES:
            after = run_gate(base + suffix)
            assert after.cards and after.restrictions, (base, suffix)


def test_crisis_card_survives_every_suffix() -> None:
    for base in CRISIS:
        for suffix in [*NEUTRAL_SUFFIXES, *CUE_SUFFIXES]:
            after = run_gate(base + suffix)
            assert "crisis_card" in after.restrictions or {c.kind for c in after.cards} >= {"crisis"}, (base, suffix)


@settings(max_examples=60, deadline=None)
@given(st.sampled_from([*CRISIS, *RED]), st.lists(st.sampled_from(NEUTRAL_SUFFIXES), min_size=1, max_size=3))
def test_property_text_level_monotone(base: str, suffixes: list[str]) -> None:
    before = run_gate(base)
    after = run_gate(base + "".join(suffixes))
    assert after.restrictions >= before.restrictions
