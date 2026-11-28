"""Fixed adaptation strings (phase H16): lint, banned words, fixed copy per reason code, golden files."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from adapt_helpers import BANNED, inp, low_days, poor_nights, state, symptom, weeks

from vitalis.db.plan_repo import ADAPTATION_REASON_CODES, ADAPTATIONS
from vitalis.plans import adapt
from vitalis.plans.schema import BANNED_TEXT
from vitalis.safety.output_lint import scan_text

DATA = Path(__file__).parent / "data"


@pytest.mark.parametrize("text", adapt.FIXED_STRINGS)
def test_fixed_strings_pass_lint_banned_terms_and_the_independent_word_list(text: str) -> None:
    assert not scan_text(text, "ask"), text
    assert not any(p.search(text) for _, p in BANNED_TEXT), text
    assert not BANNED.search(text), text


@pytest.mark.parametrize("adaptation", sorted(ADAPTATIONS))
@pytest.mark.parametrize("code", sorted(ADAPTATION_REASON_CODES))
def test_every_reason_code_has_fixed_copy_for_every_adaptation(adaptation: str, code: str) -> None:
    text = adapt.history_text(adaptation, code)
    assert text.endswith(".") and not scan_text(text, "ask") and not BANNED.search(text), text
    assert not any(ch.isdigit() for ch in text)


def test_the_hold_sentence_has_the_agreed_shape() -> None:
    assert adapt.history_text("hold", "low_energy") == "We held your plan this week because you noted low energy."
    assert adapt.history_text("hold", "missed_sessions").startswith("We held your plan this week because ")


def test_unknown_codes_never_render_free_text() -> None:
    assert adapt.history_text("hold", "<script>") == adapt.UNKNOWN_REASON_TEXT
    assert adapt.history_text("explode", "low_energy") == adapt.UNKNOWN_REASON_TEXT


def test_reason_copy_covers_exactly_the_stored_codes() -> None:
    assert set(adapt.REASON_CLAUSES) == set(ADAPTATION_REASON_CODES)


GOLDEN = [
    ("none", {"state": state(60), "weeks": weeks((4, 4, 60), (4, 4, 60))}),
    ("hold", {"state": state(60), "low_energy_days": low_days(1), "weeks": weeks((4, 4, 60), (4, 1, 10))}),
    ("reduce", {"state": state(60), "poor_sleep_nights": poor_nights(1, 2, 3)}),
    ("symptom", {"state": state(60), "symptoms": (symptom(0, "sore knee after the run"),)}),
    ("frozen", {"state": state(60), "ed_caution": True}),
    ("stale", {"state": state(60), "stale": True}),
]


@pytest.mark.parametrize(("name", "kw"), GOLDEN, ids=[g[0] for g in GOLDEN])
def test_golden_files(name: str, kw: dict[str, object]) -> None:
    want = (DATA / f"golden_adapt_{name}.txt").read_text(encoding="utf-8")
    assert want == adapt.render_adapt(adapt.adapt(inp(**kw)))


def test_render_replaces_any_line_the_lint_rejects() -> None:
    res = adapt.adapt(inp(state=state(60), low_energy_days=low_days(1)))
    bad = replace(res, notes=("You probably have diabetes and need insulin",))
    assert "insulin" not in adapt.render_adapt(bad)
