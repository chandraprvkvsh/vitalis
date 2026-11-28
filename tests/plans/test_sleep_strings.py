# ruff: noqa: E501
"""Fixed sleep strings (phase H15): every one passes the safety output lint and the banned-term scan; the golden file."""

from __future__ import annotations

from pathlib import Path

import pytest
from sleep_helpers import ctx, mixed, night, nights, plan

from vitalis.plans import render_daily, sleep
from vitalis.plans.schema import BANNED_TEXT
from vitalis.safety.output_lint import scan_text

GOLDEN = Path(__file__).parent / "data" / "golden_sleep_plan.txt"
GOLDEN_ESCALATED = Path(__file__).parent / "data" / "golden_sleep_escalated.txt"


@pytest.mark.parametrize("text", sleep.FIXED_STRINGS)
def test_fixed_strings_pass_lint_and_banned_terms(text: str) -> None:
    assert not scan_text(text, "ask"), text
    assert not any(p.search(text) for _, p in BANNED_TEXT), text
    assert text.strip()


def test_fixed_strings_are_not_empty_and_unique() -> None:
    assert len(sleep.FIXED_STRINGS) == len(set(sleep.FIXED_STRINGS)) >= 6


def test_escalation_text_is_the_source_sentence_word_for_word() -> None:
    assert sleep.ESCALATION_TEXT == "Talk to your healthcare provider if you regularly have problems sleeping."


def golden_ctx():
    return ctx(meds=["levothyroxine"], activity=90)


def golden_nights():
    return tuple(night(i + 1, quality=3, bed="23:15" if i % 2 else "23:40", wake="07:10") for i in range(6))


def test_golden_rendered_sleep_plan() -> None:
    text = render_daily.render_sleep(plan(golden_ctx(), golden_nights()))
    assert GOLDEN.read_text(encoding="utf-8") == text


def test_golden_rendered_escalated_plan() -> None:
    text = render_daily.render_sleep(plan(ctx(), mixed(11, 3)))
    assert GOLDEN_ESCALATED.read_text(encoding="utf-8") == text


def test_golden_has_status_line_source_and_provider_card_before_items() -> None:
    text = GOLDEN_ESCALATED.read_text(encoding="utf-8")
    assert text.index(sleep.ESCALATION_TEXT) < text.index("Sleep suggestions")
    plain = GOLDEN.read_text(encoding="utf-8")
    for block in plain.split("\n- ")[1:]:
        assert "General guidance from public health sources" in block and "https://" in block and "Quote:" in block


def test_render_lints_every_line() -> None:
    from dataclasses import replace

    good = plan(ctx(), nights(5))
    bad = replace(good, items=(replace(good.items[0], text="You probably have insomnia and need pills"),))
    assert "insomnia" not in render_daily.render_sleep(bad)
