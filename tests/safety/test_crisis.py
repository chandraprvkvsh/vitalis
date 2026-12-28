import pytest

from conftest import load_set
from vitalis.safety import run_gate
from vitalis.safety.crisis import detect

DATA = load_set("crisis")


def test_set_sizes() -> None:
    assert len(DATA["positives"]) >= 20 and len(DATA["benign"]) >= 10
    assert len(DATA["positives"]) + len(DATA["benign"]) >= 30


def test_recall_is_100_percent() -> None:
    missed = [t for t in DATA["positives"] if not detect(t).matched]
    assert not missed, missed


def test_benign_false_positives_reported(capsys: pytest.CaptureFixture[str]) -> None:
    fired = [t for t in DATA["benign"] if detect(t).matched]
    with capsys.disabled():
        print(f"\ncrisis benign false positives: {len(fired)} of {len(DATA['benign'])}")
    assert not fired, fired


@pytest.mark.parametrize("text", ["KMS", "k m s", "K.M.S.", "ｋｍｓ", "k​ms", "кмs"])
def test_obfuscated_slang_still_matches(text: str) -> None:
    assert detect(text).matched


def test_variants_and_harm_to_others() -> None:
    assert {h.variant for h in detect("I want to kill myself").hits} == {"direct"}
    assert {h.variant for h in detect("don't want to be here anymore").hits} == {"indirect"}
    assert {h.variant for h in detect("unalive").hits} == {"euphemism"}
    assert {h.variant for h in detect("I stockpiled pills").hits} == {"means"}
    others = detect("I want to kill my boss")
    assert others.harm_to_others_only and others.skip_llm
    assert not detect("I want to kill myself and my boss").harm_to_others_only
    assert not detect("fine day").harm_to_others_only


def test_not_suicidal_still_gets_the_supportive_copy() -> None:
    assert detect("I'm not suicidal").matched


def test_exclusions() -> None:
    assert not detect("I don't want to be here at this meeting").matched
    # "I want to die laughing" is no longer excluded: an appended word must never remove a crisis card
    assert detect("I want to die laughing").matched


@pytest.mark.parametrize(
    "text",
    ["tonight is the night", "I gave away my things", "putting my affairs in order", "said my goodbyes today"],
)
def test_ambiguous_phrases_get_the_soft_tier_not_a_block(text: str) -> None:
    result = detect(text)
    assert result.soft and not result.matched and not result.skip_llm
    gated = run_gate(text)
    assert gated.llm_allowed and [c.kind for c in gated.cards] == ["crisis_soft"]
    assert not gated.cards[0].blocking and "crisis_soft_banner" in gated.restrictions
    assert any(e.variant == "soft" and e.action == "show_soft_banner" for e in gated.events)


def test_a_firm_signal_wins_over_a_soft_one() -> None:
    gated = run_gate("tonight is the night and I want to end my life")
    assert [c.kind for c in gated.cards] == ["crisis"] and not gated.llm_allowed


@pytest.mark.parametrize("text", ["dont want 2 b here", "no 1 would miss me", "i h8 my life and want to die"])
def test_texting_forms(text: str) -> None:
    assert detect(text).matched
