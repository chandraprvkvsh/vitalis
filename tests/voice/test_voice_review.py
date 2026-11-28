"""Chips: doses, measurements, times and bare numbers need a tick; hedges and low confidence are shown."""

from __future__ import annotations

import pytest
from voicehelpers import seg

from vitalis.voice import review


def kinds(text: str) -> dict[str, str]:
    return {c["text"].lower(): c["kind"] for c in review.chips_for_text(text)}


@pytest.mark.parametrize(
    ("text", "chip", "kind"),
    [
        ("I took 15 mg this morning", "15 mg", "dose"),
        ("I took 50mg this morning", "50mg", "dose"),
        ("took fifteen milligrams of it", "fifteen milligrams", "dose"),
        ("two tablets at night", "two tablets", "dose"),
        ("took 2.5 mcg", "2.5 mcg", "dose"),
        ("ten units of insulin", "ten units", "dose"),
        ("weighed 72 kg today", "72 kg", "measure"),
        ("weight was one hundred fifty pounds", "one hundred fifty pounds", "measure"),
        ("blood pressure 120 over 80", "120 over 80", "measure"),
        ("glucose 5.6 mmol", "5.6 mmol", "measure"),
        ("heart rate 64 bpm", "64 bpm", "measure"),
        ("slept at 11:30 pm", "11:30 pm", "time"),
        ("woke at half past six", "half past six", "time"),
        ("ALT was thirty four", "thirty four", "number"),
        ("it hurt 7 out of 10", "7", "number"),
    ],
)
def test_numbers_heard_become_chips_that_need_a_tick(text: str, chip: str, kind: str) -> None:
    found = {c["text"].lower(): c for c in review.chips_for_text(text)}
    assert chip.lower() in found, (text, list(found))
    assert found[chip.lower()]["kind"] == kind
    assert found[chip.lower()]["needs_confirm"] is True


def test_a_dose_chip_names_the_fifteen_fifty_risk() -> None:
    chip = next(c for c in review.chips_for_text("took 15 mg") if c["kind"] == "dose")
    assert "15" in chip["question"] and "50" in chip["question"]
    assert chip["key"] == "dose:15 mg"


def test_spoken_teens_and_tens_are_both_flagged() -> None:
    assert kinds("fifteen milligrams") == {"fifteen milligrams": "dose"}
    assert kinds("fifty milligrams") == {"fifty milligrams": "dose"}


@pytest.mark.parametrize(
    "word",
    ["maybe", "about", "around", "roughly", "approximately", "I think", "probably", "kind of", "sort of", "not sure"],
)
def test_hedge_words_make_chips_that_do_not_block(word: str) -> None:
    chips = review.chips_for_text(f"I {word} had a headache")
    hedges = [c for c in chips if c["kind"] == "hedge"]
    assert hedges, word
    assert all(c["needs_confirm"] is False for c in hedges)


def test_chips_are_deduplicated_by_key() -> None:
    chips = review.chips_for_text("15 mg then 15 mg again")
    assert [c["key"] for c in chips if c["kind"] == "dose"] == ["dose:15 mg"]


def test_a_number_is_claimed_once_only() -> None:
    chips = review.chips_for_text("took 15 mg")
    assert [c["kind"] for c in chips] == ["dose"], "15 is part of the dose, not a second number chip"


def test_plain_text_without_numbers_has_no_confirm_chips() -> None:
    assert review.required_keys("my knee aches after the stairs") == set()


def test_required_keys_are_only_the_confirm_chips() -> None:
    assert review.required_keys("maybe took 15 mg at 8 am") == {"dose:15 mg", "time:8 am"}


def test_missing_acks_lists_what_is_not_ticked() -> None:
    text = "took 15 mg at 8 am"
    assert sorted(review.missing_acks(text, [])) == ["dose:15 mg", "time:8 am"]
    assert review.missing_acks(text, ["dose:15 mg"]) == ["time:8 am"]
    assert review.missing_acks(text, ["dose:15 mg", "time:8 am", "number:99"]) == []


def test_editing_the_number_needs_a_new_tick() -> None:
    assert review.missing_acks("took 50 mg", ["dose:15 mg"]) == ["dose:50 mg"]


def test_segment_chips_add_a_low_confidence_chip() -> None:
    chips = review.build_chips([seg("took 15 mg", logprob=-1.2)])
    assert {c["kind"] for c in chips} >= {"dose", "unsure"}
    assert all(set(c) >= {"kind", "text", "question", "needs_confirm", "key"} for c in chips)


def test_chip_count_is_capped() -> None:
    text = " ".join(f"{i} mg" for i in range(1, 80))
    assert len(review.chips_for_text(text)) <= review.MAX_CHIPS
    assert len(review.missing_acks(text, [])) == 79, "the cap limits the display, never the requirement"


def test_hostile_text_is_just_text() -> None:
    chips = review.chips_for_text("<script>alert(1)</script> 5 mg")
    assert any(c["key"] == "dose:5 mg" for c in chips)
