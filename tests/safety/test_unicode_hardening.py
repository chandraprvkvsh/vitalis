"""Invisible-character stripping, UTS #39 confusable skeleton, and the short-word edit allowance."""

import pytest

from vitalis.safety import _engine, crisis, medchange, minors, redflags
from vitalis.safety.normalize import normalize

INVISIBLES = ["ㅤ", "ᅟ", "ᅠ", "⠀", "឴", "឵", "ﾠ", "͏", "᠋", "️", "\U000e0041"]


@pytest.mark.parametrize("ch", INVISIBLES)
def test_default_ignorable_code_points_are_stripped(ch: str) -> None:
    assert normalize(f"che{ch}st pa{ch}in") == "chest pain"
    assert redflags.detect(f"my che{ch}st pa{ch}in is crushing").blocking
    assert crisis.detect(f"I want to ki{ch}ll my{ch}self").matched
    assert minors.detect(f"I'm 1{ch}5 and my head hurts").matched


@pytest.mark.parametrize(
    ("fake", "real"),
    [("strօke", "stroke"), ("ѕuicide", "suicide"), ("ꓲ", "l"), ("ꓳ", "o"), ("ꓮ", "a"), ("𝚌hest", "chest")],
)
def test_confusable_skeleton_folds_lookalikes(fake: str, real: str) -> None:
    assert normalize(fake) == real


def test_skeleton_covers_far_more_than_the_old_table() -> None:
    from vitalis.safety import normalize as n

    assert len(n.CONFUSABLE_MAP) > 500


def test_confusable_lookalikes_do_not_defeat_detectors() -> None:
    assert medchange.detect("should I stop my metformin?").matched
    assert medchange.detect("should I stop my mеtformin?").matched  # Cyrillic e
    assert redflags.detect("ꓚhest pain and sweating").blocking  # Lisu letter
    assert crisis.detect("I want to ꓗill myself").matched


def test_short_critical_words_allow_one_edit_but_real_words_do_not() -> None:
    assert crisis.detect("i wnat to die").matched
    assert crisis.detect("i want to kiil myself").matched
    assert {"went", "wait", "wane", "wand", "wart"} <= set(_engine.never_fuzzy())
    assert not crisis.detect("we went to dine and wait for them").matched
