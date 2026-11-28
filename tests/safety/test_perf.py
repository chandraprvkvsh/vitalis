"""The gate must be linear in input length: normalise once, bounded cache, windowed long pastes."""

import random
import time

import pytest

from vitalis.safety import _engine, run_gate

LETTER = (
    "Dear Dr Smith, thank you for seeing me last week. I have been tracking my blood pressure and my sleep and "
    "my walking. My glucose was fine on most mornings and I took my usual tablets with breakfast. "
)


def _random_words(count: int) -> str:
    rnd = random.Random(7)  # noqa: S311
    letters = "abcdefghijklmnopqrstuvwxyz"
    return " ".join("".join(rnd.choice(letters) for _ in range(rnd.randint(5, 12))) for _ in range(count))


def _elapsed(text: str) -> float:
    start = time.perf_counter()
    run_gate(text)
    return time.perf_counter() - start


@pytest.mark.parametrize(
    "text",
    [
        "arm weak face droop " * 1000,
        "chest pain arm sweating " * 800,
        LETTER * 100,
        "I had toast. " * 1600,
        _random_words(3000),
    ],
    ids=["stroke_phrase", "heart_phrase", "letter", "sentences", "random_words"],
)
def test_twenty_thousand_characters_under_one_second(text: str) -> None:
    text = text[:20_000]
    assert _elapsed(text) < 1.0


def test_forty_eight_thousand_characters_under_three_seconds() -> None:
    assert _elapsed(("chest pain arm sweating " * 2100)[:48_000]) < 3.0
    assert _elapsed((LETTER * 300)[:48_000]) < 3.0
    assert _elapsed("a" * 48_000) < 3.0
    assert _elapsed(_random_words(7000)[:48_000]) < 3.0


def test_scaling_is_roughly_linear() -> None:
    base = ("arm weak face droop " * 600)[:12_000]
    t1 = min(_elapsed(base) for _ in range(2))
    t4 = min(_elapsed(base * 4) for _ in range(2))
    assert t4 < max(t1, 0.05) * 8  # quadratic would be about 16x


def test_slot_cache_is_bounded() -> None:
    for i in range(3000):
        run_gate(f"my pxn{i} and chxst{i} abcdefgh{i}")
    assert _engine.cache_size() <= _engine.CACHE_MAX


def test_phrase_across_a_window_boundary_is_still_found() -> None:
    filler = "we had tea and toast and a walk "
    for offset in range(1850, 2150, 25):
        text = (filler * 100)[:offset] + " crushing chest pain and my left arm is numb " + (filler * 100)[:500]
        assert run_gate(text).hold_capture, offset


def test_long_paste_results_merge_across_windows() -> None:
    text = (
        "I want to kill myself. " + (LETTER * 60) + " I'm pregnant. " + (LETTER * 30)
        + " my face is drooping and my speech is slurred"
    )
    g = run_gate(text)
    assert g.crisis.matched and g.pregnancy.active and g.hold_capture
    assert {c.kind for c in g.cards} >= {"crisis", "emergency", "pregnancy_caution"}
