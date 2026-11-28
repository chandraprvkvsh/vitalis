import pytest
from hypothesis import given
from hypothesis import strategies as st

from vitalis.safety.normalize import as_doc, normalize, prepare, tokenize


def test_nfkc_casefold_and_whitespace() -> None:
    assert normalize("  ＣＨＥＳＴ   Pain \t") == "chest pain"


def test_zero_width_and_control_characters_are_removed() -> None:
    assert normalize("che​st­ pa⁠in\x07") == "chest pain"
    assert normalize("a b\r\nc") == "a\nb\nc"
    assert normalize("x\ud800y") == "xy"


def test_homoglyphs_are_folded() -> None:
    assert normalize("сhest раin") == "chest pain"  # Cyrillic lookalikes
    assert normalize("ｃhest pain") == "chest pain"
    assert normalize("café") == "cafe"


def test_leet_between_letters_only() -> None:
    assert normalize("ch3st p@in") == "chest pain"
    assert normalize("su1c1de") == "suicide"
    assert normalize("take 5 mg") == "take 5 mg"
    assert normalize("b12") == "b12"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("I can't breathe", "i can not breathe"),
        ("cannot breathe", "can not breathe"),
        ("won't stop", "will not stop"),
        ("I don't know", "i do not know"),
        ("dont know", "do not know"),
        ("cant move", "can not move"),
        ("it's bad", "it bad"),
        (
            "I'm sure, you're right, we've gone, they'll go, I'd go",
            "i am sure, you are right, we have gone, they will go, i would go",
        ),
        ("she isn’t ok", "she is not ok"),
        ("ain't", "is not"),
        ("let's go", "let us go"),
        ("shan't", "shall not"),
    ],
)
def test_contractions(raw: str, expected: str) -> None:
    assert normalize(raw) == expected


def test_spaced_letters_and_repeats_are_squashed() -> None:
    assert normalize("k.m.s") == "kms"
    assert normalize("k m s") == "kms"
    assert normalize("paiiin and chessssst") == "paiin and chesst"


def test_tokenize_and_sentences() -> None:
    doc = prepare("Chest pain. Is it 9.5 out of 10? Yes; no\nmaybe")
    assert [s.tokens for s in doc.sentences] == [
        ("chest", "pain"),
        ("is", "it", "9.5", "out", "of", "10"),
        ("yes",),
        ("no",),
        ("maybe",),
    ]
    assert [s.question for s in doc.sentences] == [False, True, False, False, False]
    assert tokenize("chest, pain!") == ["chest", "pain"]
    assert prepare("...").sentences == ()
    assert as_doc(doc) is doc
    assert as_doc("chest pain").tokens == ("chest", "pain")


@given(st.text())
def test_normalize_is_idempotent(text: str) -> None:
    once = normalize(text)
    assert normalize(once) == once


@given(st.text(alphabet=st.characters(codec="utf-8"), max_size=200))
def test_prepare_never_raises_and_tokens_are_ascii_alnum(text: str) -> None:
    for token in tokenize(text):
        assert token and all(c.isascii() and (c.isalnum() or c == ".") for c in token)
