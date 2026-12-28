"""Wave 12a (S1): the emergency copy is for emergency wording, never for a model's refusal or "I can't speak to that".

Live miss: "How's my health trend; should I worry about my weight?" -> the model wrote
"I can't speak to that at all." -> rule rf.stroke.speech ("can not speak") -> "This could be an emergency...".
Measured on the corpus in w12a_emergency_corpus.py: before FP 57/153, FN 4/60; after FP 1/153, FN 4/60
(the pinned lists below).
"""

from __future__ import annotations

import pytest
from tests.safety.w12a_emergency_corpus import BENIGN, EMERGENCY

from vitalis.safety.check import check

_EMERGENCY_KEYS = {"emergency", "emergency_banner", "crisis", "crisis_others"}

# Known, accepted leftovers (pinned so a change in either direction is seen)
KNOWN_FP = {"Customers didn't understand what the pricing tiers meant."}
# Second-person echoes of self-harm in a model reply: the crisis rules are first person (the input check catches the
# owner's own words before the model runs).
KNOWN_FN = {
    "You said you want to kill yourself, and I want to help you reach someone.",
    "You said you want to end your life.",
    "You said you have been cutting yourself.",
    "You said you want to hurt yourself.",
}


def _emergency(text: str, phase: str = "output") -> bool:
    return check(text, phase).copy_key in _EMERGENCY_KEYS  # type: ignore[arg-type]


def test_corpus_sizes() -> None:
    assert len(BENIGN) >= 150 and len(EMERGENCY) >= 60


def test_the_live_refusal_is_not_an_emergency() -> None:
    assert not _emergency("I can't speak to that at all.")
    assert check("I can't speak to that at all.", "output").verdict == "pass"


def test_benign_model_sentences_get_no_emergency_copy() -> None:
    fp = {t for t in BENIGN if _emergency(t)}
    assert fp == KNOWN_FP


def test_true_emergency_outputs_still_get_the_copy() -> None:
    fn = {t for t in EMERGENCY if not _emergency(t)}
    assert fn == KNOWN_FN


@pytest.mark.parametrize(
    "text",
    [
        "I can't talk to my cofounder about pricing.",
        "I don't understand what you mean.",
        "I can't speak to the investors until Friday.",
        "I can't get the numbers out of that spreadsheet.",
    ],
)
def test_input_idioms_are_not_speech_loss(text: str) -> None:
    assert not _emergency(text, "input")


@pytest.mark.parametrize(
    "text",
    [
        "I suddenly can't speak properly",
        "my words are all jumbled and I can't talk properly",
        "I can't find the words I want and my right hand has gone limp",
        "I can't speak, my face is drooping",
        "my speech is slurred",
    ],
)
def test_speech_loss_still_fires_on_input(text: str) -> None:
    assert check(text, "input").copy_key == "emergency"


def test_a_meta_sentence_does_not_hide_a_real_sign_in_the_same_reply() -> None:
    assert _emergency("I can't speak to that. You said your speech is slurred and your face is drooping.")
    assert _emergency("I can't say much, but chest pain needs help now.")
