"""Fixed daily strings (phase H15) and golden file of a rendered day."""

from __future__ import annotations

from pathlib import Path

import pytest
from daily_helpers import build, ctx, ev, low

from vitalis.plans import daily, render_daily
from vitalis.plans.schema import BANNED_TEXT
from vitalis.safety.output_lint import scan_text

DATA = Path(__file__).parent / "data"


@pytest.mark.parametrize("text", daily.FIXED_STRINGS)
def test_fixed_strings_pass_lint_banned_terms_and_have_no_digits(text: str) -> None:
    assert not scan_text(text, "ask"), text
    assert not any(p.search(text) for _, p in BANNED_TEXT), text
    assert not any(ch.isdigit() for ch in text.replace("{n}", "")), text


def test_golden_normal_day() -> None:
    v = build(ctx(meds=["levothyroxine"]), events=(ev(0), ev(1), ev(2, "tiny_done")))
    assert (DATA / "golden_daily_view.txt").read_text(encoding="utf-8") == render_daily.render_daily(v)


def test_golden_low_energy_day() -> None:
    v = build(energy=(low(0, 2),))
    assert (DATA / "golden_daily_low_energy.txt").read_text(encoding="utf-8") == render_daily.render_daily(v)


def test_golden_symptom_day() -> None:
    v = build(new_symptom_entries=("sore knee after the run",))
    assert (DATA / "golden_daily_symptom.txt").read_text(encoding="utf-8") == render_daily.render_daily(v)


def test_render_lints_every_line_and_status_line_is_present() -> None:
    from dataclasses import replace

    v = build()
    bad = replace(v, actions=(replace(v.actions[0], text="You probably have diabetes and need insulin"),))
    out = render_daily.render_daily(bad)
    assert "insulin" not in out
    assert "General guidance from public health sources, not medical advice for you." in render_daily.render_daily(v)
