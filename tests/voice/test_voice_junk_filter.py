"""Silence hallucinations are dropped before the person sees them."""

from __future__ import annotations

from voicehelpers import seg

from vitalis.voice.junk_filter import accept_segments, has_repetition_loop, is_stock_phrase
from vitalis.voice.types import Segment


def test_stock_phrases_and_loops_are_junk() -> None:
    assert is_stock_phrase("Thanks for watching!")
    assert has_repetition_loop("no no no no no no")
    assert not is_stock_phrase("my knee hurts")


def test_good_segments_survive_and_junk_goes() -> None:
    kept = accept_segments(
        [seg("my knee hurts"), seg("thank you for watching"), Segment(0, 1, "x", -2.0, 0.9, 1.0), seg("   ")]
    )
    assert [s.text for s in kept] == ["my knee hurts"]


def test_high_compression_is_junk() -> None:
    assert accept_segments([Segment(0, 1, "la la", -0.2, 0.0, 3.0)]) == []


def test_third_identical_segment_in_a_row_is_dropped() -> None:
    kept = accept_segments([seg("headache"), seg("headache"), seg("headache")])
    assert len(kept) == 2
