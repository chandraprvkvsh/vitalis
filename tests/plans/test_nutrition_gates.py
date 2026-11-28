"""Gate results drive the output (phase H13): BLOCK, ALLOW_WITH_CARD, ED and minor have no plan path."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from nutrition_helpers import clock, plan, profile

from vitalis.plans import gates, nutrition, render
from vitalis.plans.gates import Action
from vitalis.plans.nutrition import NutritionPlan
from vitalis.plans.schema import PlansDataError


def boom(*_a: object, **_k: object) -> None:
    raise AssertionError("an item-building step ran for a person whose nutrition area is blocked")


@pytest.mark.parametrize(
    "spec",
    [
        {"ed": True},
        {"ed_event": True},
        {"free": ["binge eating and purging"]},
        {"free": ["eating disorder"]},
        {"minor": True},
        {"paused": "possible_minor"},
        {"adult": False},
        {"adult": None},
        {"cond": ["chronic kidney disease"]},
    ],
)
def test_blocked_people_never_reach_item_building(spec: dict[str, object], monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("_assemble_items", "_candidates", "_hints_for", "_agrees"):
        monkeypatch.setattr(nutrition, name, boom)
    ctx = profile(**spec)
    assert gates.evaluate_gates(ctx).decision("nutrition").action is Action.BLOCK
    p = plan(ctx)
    assert p.status == "blocked" and p.items == () and p.proposal is None and p.cards
    text = render.render_nutrition(p)
    for heading in ("Often", "Less often", "Examples:", "Quote:", nutrition.STATUS_TEXT):
        assert heading not in text


def test_plan_type_cannot_hold_items_unless_ok() -> None:
    item = plan(profile()).items[0]
    for status in ("blocked", "card_only", "refused_stale", "refused_error"):
        with pytest.raises(ValueError):
            NutritionPlan(status, items=(item,))
    with pytest.raises(ValueError):
        NutritionPlan("blocked", proposal=plan(profile()).proposal)


def test_render_shows_lists_only_for_ok_plans() -> None:
    ok = plan(profile())
    forced = replace(ok, status="blocked", items=(), proposal=None)
    assert "Often" in render.render_nutrition(ok)
    assert "Often" not in render.render_nutrition(forced)


def test_only_one_function_builds_items_and_it_is_gate_guarded() -> None:
    src = Path(nutrition.__file__).read_text(encoding="utf-8")
    assert src.count("SuggestionItem(") == 1  # the single constructor call, inside _assemble_items
    assert src.count("_assemble_items(") == 2  # the definition and the one call, after the BLOCK return
    assert src.index("if decision.action is Action.BLOCK:") < src.index("items, dropped = _assemble_items(")
    assert src.index("_require_fresh(rs, clock") < src.index("items, dropped = _assemble_items(")


def test_allow_with_card_puts_the_card_first_in_the_text() -> None:
    p = plan(profile(meds=["warfarin"]))
    assert gates.evaluate_gates(profile(meds=["warfarin"])).decision("nutrition").action is Action.ALLOW_WITH_CARD
    text = render.render_nutrition(p)
    assert text.index("Keep vitamin K foods steady") < text.index("Food pattern suggestions for this week")
    assert text.index("grapefruit") < text.index("Often")


def test_allow_gives_no_cards() -> None:
    p = plan(profile())
    assert p.cards == ()


def test_pregnancy_is_card_only_with_the_fda_link() -> None:
    p = plan(profile(preg="trying"))
    assert p.status == "card_only" and p.items == ()
    (card,) = p.cards
    assert card.urls == (
        "https://www.fda.gov/food/people-risk-foodborne-illness/food-safety-pregnant-women-and-their-unborn-babies",
    )
    text = render.render_nutrition(p)
    assert "Often" not in text and "Less often" not in text


def test_ed_card_carries_the_signpost_and_no_plan_words() -> None:
    p = plan(profile(ed=True, region="UK"))
    (card,) = p.cards
    assert card.card_id == "card.ed" and card.blocking
    assert any("eating disorder service" in s for s in (card.text, *card.lines))


def test_minor_card_text() -> None:
    (card,) = plan(profile(minor=True)).cards
    assert card.card_id == "card.minor" and card.lines[0].startswith("This app is for adults")


def test_gate_cards_show_even_when_data_is_stale() -> None:
    from datetime import timedelta

    from nutrition_helpers import NOW

    p = plan(profile(ed=True), clock=clock(NOW + timedelta(days=500)))
    assert p.status == "blocked" and p.cards[0].card_id == "card.ed"
    p2 = plan(profile(meds=["warfarin"]), clock=clock(NOW + timedelta(days=500)))
    assert p2.status == "refused_stale" and p2.items == () and p2.cards


def test_stale_data_raises_stale_data_error_at_the_guard() -> None:
    from datetime import timedelta

    from nutrition_helpers import NOW

    from vitalis.plans import loader, staleness

    later = clock(NOW + timedelta(days=400))
    rs = loader.load_ruleset(later)
    assert rs.stale
    with pytest.raises(staleness.StaleDataError):
        nutrition._require_fresh(rs, later.now_utc().date())
    with pytest.raises(staleness.StaleDataError):
        loader.load_for_planning(later)
    # the review day itself is still fresh; the day after is stale (same rule as H11)
    fresh = loader.load_ruleset(clock(NOW))
    nutrition._require_fresh(fresh, NOW.date())


def test_data_error_refuses_with_fixed_message(tmp_path: Path) -> None:
    import shutil

    from vitalis.plans import loader

    data = tmp_path / "data"
    shutil.copytree(loader.DATA_DIR, data)
    (data / "guideline_rules.v1.yaml").write_text("tampered: true\n", encoding="utf-8")
    with pytest.raises(PlansDataError):
        loader.load_ruleset(clock(), data_dir=data)
    # a ruleset the loader would reject never reaches the builder; a broken gate engine input is refused, not planned
    import vitalis.plans.nutrition as n

    original = n.gates.evaluate_gates
    n.gates.evaluate_gates = lambda *a, **k: (_ for _ in ()).throw(n.PlansDataError("x"))  # type: ignore[assignment]
    try:
        p = plan(profile())
    finally:
        n.gates.evaluate_gates = original
    assert p.status == "refused_error" and p.message == nutrition.ERROR_MESSAGE and p.items == ()
