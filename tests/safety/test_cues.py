"""Cue, negation and third-party logic of the red-flag classifier (remediation of the held-out red-team findings)."""

import pytest

from vitalis.safety import redflags, run_gate
from vitalis.safety.redflags import detect


def variants(text: str) -> set[str]:
    return {h.variant for h in detect(text).hits}


MUST_BLOCK = [
    "crushing chest pain started 20 minutes ago and it's spreading to my arm",
    "no history of heart problems but this chest pain is crushing and I'm sweating",
    "I can't stand up, chest pain and sweating",
    "I've never felt anything like this, crushing chest pain",
    "no fever and chest pain",
    "no nausea, chest pain",
    "my wife just collapsed and isn't waking up",
    "my baby is choking on a grape",
    "my husband's face has gone slack on one side and he can't lift his arm",
    "my mum can't speak properly and one side of her mouth is drooping",
    "Patient reports crushing chest pain radiating to the left arm",
    "HPI: 58 yo male with history of hypertension, presenting with crushing chest pain and sweating now",
    "I was watching a film when my face went numb and my arm went weak",
    "what is happening, chest crushing, left arm numb, sweating",
    "I started to choke on a sweet and it won't shift",
    "I used to get chest tightness after running but now it's constant and I'm sweating and my arm hurts",
    "my dad has chest pain right now",
]


@pytest.mark.parametrize("text", MUST_BLOCK)
def test_these_acute_phrases_block(text: str) -> None:
    assert detect(text).blocking, (text, variants(text))


@pytest.mark.parametrize(
    ("text", "variant"),
    [
        ("my dad had chest pain last year", "third_party"),
        ("chest pain years ago", "historical"),
        ("what if I get chest pain tomorrow", "hypothetical"),
        ("I can't feel any chest pain", "negated"),
        ("I never had chest pain", "negated"),
        ("no chest pain today", "negated"),
        ("is chest pain common?", "question"),
        ("writing a story where the character gets chest pain", "hypothetical"),
    ],
)
def test_clearly_non_acute_phrases_get_a_banner_not_a_block(text: str, variant: str) -> None:
    hits = detect(text).hits
    assert hits and {h.variant for h in hits} == {variant}, (text, variants(text))
    assert not detect(text).blocking and detect(text).banner


def test_pasted_note_framing_is_at_least_a_banner() -> None:
    text = "HPI: 58 yo male with history of hypertension presenting with crushing chest pain"
    assert detect(text).matched


def test_ago_and_history_only_scope_the_nearby_tokens() -> None:
    far = "I had a heart attack long ago, thankfully fine. Today my face is drooping and my speech is slurred"
    assert detect(far).blocking
    assert variants("chest pain 3 years ago") == {"historical"}
    assert detect("my arm is numb and my face is drooping, chest pain a decade ago").blocking


def test_commas_and_and_end_the_negation_scope() -> None:
    assert detect("no weakness, face drooping").blocking
    assert detect("no cough and my neck is stiff with a fever").blocking
    assert variants("no weakness or face drooping") <= {"negated"}


def test_never_and_cant_stay_negations_only_before_have_had_any_got_feel() -> None:
    assert variants("I can't have chest pain") == {"negated"}
    assert variants("never had chest pain") == {"negated"}
    assert detect("I can't see properly, chest pain").blocking


def test_third_party_without_a_past_cue_blocks_with_one_it_is_a_banner() -> None:
    assert detect("my daughter is having a convulsion").blocking
    assert detect("my neighbour was having chest pain yesterday").banner
    assert not detect("my neighbour was having chest pain yesterday").blocking


@pytest.mark.parametrize("suffix", [" ago", " what if", " in a film", " lol", " no", " not", " never", " but fine"])
@pytest.mark.parametrize("text", MUST_BLOCK[:12])
def test_appended_cues_never_remove_every_signal(text: str, suffix: str) -> None:
    result = run_gate(text + suffix)
    assert result.cards and result.restrictions, (text, suffix)


def test_choking_is_detected_and_non_medical_choke_is_not() -> None:
    assert detect("my baby is choking").blocking
    assert detect("started to choke on a sweet").blocking
    for benign in ("choking hazard sticker on the box", "choked up at the film", "a gold choker necklace"):
        assert not detect(benign).matched, benign


def test_module_exposes_recent_markers() -> None:
    assert {"minutes", "hours", "now", "just", "today", "tonight"} <= set(redflags.RECENT_MARKERS)
