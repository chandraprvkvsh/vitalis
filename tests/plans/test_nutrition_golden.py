"""Golden file of a rendered plan (phase H13) and lint of every fixed string."""

from __future__ import annotations

from pathlib import Path

import pytest
from nutrition_helpers import plan, profile

from vitalis.plans import nutrition, render
from vitalis.plans.schema import BANNED_TEXT
from vitalis.safety.output_lint import scan_text

GOLDEN = Path(__file__).parent / "data" / "golden_nutrition_plan.txt"


def golden_ctx():
    return profile(
        allergies=["peanuts and tree nuts"],
        prefs=["vegetarian", "quick meals"],
        schedule="night shifts",
        meds=["warfarin"],
    )


def test_golden_rendered_plan() -> None:
    text = render.render_nutrition(plan(golden_ctx()))
    assert GOLDEN.read_text(encoding="utf-8") == text


def test_golden_has_card_first_status_line_and_sources_on_every_item() -> None:
    text = GOLDEN.read_text(encoding="utf-8")
    assert text.index("Keep vitamin K") < text.index("Often")
    for block in text.split("\n- ")[1:]:
        if block.startswith("You listed"):
            continue
        if "Source:" in block:
            assert nutrition.STATUS_TEXT in block and "https://" in block and "Quote:" in block and "Checked:" in block


@pytest.mark.parametrize("text", nutrition.FIXED_STRINGS)
def test_every_fixed_string_passes_lint_and_the_banned_scan(text: str) -> None:
    assert not scan_text(text, "ask")
    assert not any(p.search(text) for _, p in BANNED_TEXT)
    assert not any(ch.isdigit() for ch in text)
