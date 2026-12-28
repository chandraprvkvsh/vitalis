"""Exact outputs for 24 profile fixtures (phase H13). Expected values were derived by hand from the data files and
ADDENDUM-1 sections 5 and 6 before the first run; where a run disagreed the difference is explained in the case."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import pytest
from nutrition_helpers import NOW, clock, plan, profile

from vitalis.plans.context import PlanContext
from vitalis.plans.nutrition import STALE_MESSAGE

VEG = "nut.often.veg_fruit"
GRAINS = "nut.often.whole_grains"
SUGARY = "nut.less.sugary"
V_ALL = ("leafy greens", "carrots", "apples", "berries", "beans")
G_ALL = ("oats", "brown rice", "whole-wheat bread", "quinoa")
S_ALL = ("fizzy drinks", "sweetened juice drinks", "sweets")
FULL = {VEG: V_ALL, GRAINS: G_ALL, SUGARY: S_ALL}
HIDDEN = {VEG: (), GRAINS: (), SUGARY: ()}


@dataclass
class Case:
    ctx: PlanContext
    status: str = "ok"
    cards: tuple[str, ...] = ()
    examples: dict[str, tuple[str, ...]] | None = field(default_factory=lambda: dict(FULL))
    allergy_lines: tuple[str, ...] = ()
    hints: tuple[str, ...] = ()
    read_only: bool = False
    kw: dict[str, Any] = field(default_factory=dict)


def case(**kw: Any) -> Case:
    return Case(**kw)


CASES: dict[str, Case] = {
    "adult_only_allergies_unknown": case(ctx=profile(allergies=None), examples=dict(HIDDEN)),
    "no_allergies_stated_none": case(ctx=profile()),
    "vegetarian": case(ctx=profile(prefs=["vegetarian"])),
    "vegan": case(ctx=profile(prefs=["I eat a vegan diet"])),
    "nut_allergy": case(
        ctx=profile(allergies=["peanuts and tree nuts"]),
        allergy_lines=(
            "You listed tree nut as an allergy; this plan leaves it out.",
            "You listed peanut as an allergy; this plan leaves it out.",
        ),
    ),
    "lactose_intolerance": case(
        ctx=profile(allergies=["lactose intolerant"]),
        allergy_lines=("You listed lactose as an intolerance; this plan leaves it out.",),
    ),
    "wheat_allergy": case(
        ctx=profile(allergies=["wheat"]),
        examples={VEG: V_ALL, GRAINS: ("oats", "brown rice", "quinoa"), SUGARY: S_ALL},
        allergy_lines=("You listed wheat as an allergy; this plan leaves it out.",),
    ),
    "shift_worker": case(
        ctx=profile(schedule="night shifts on a rotating rota"),
        hints=("On shift days, pick the meal or snack time that suits your rota.",),
    ),
    "student": case(
        ctx=profile(schedule="lectures most days, exams in June"),
        hints=("On busy days, choose whichever meal or snack time is easiest to fit in.",),
    ),
    "quick_meals": case(
        ctx=profile(prefs=["short on time, quick meals"]),
        hints=("When time is short, pick the quickest example from the list.",),
    ),
    "batch_cook_shift": case(
        ctx=profile(prefs=["I like meal prep on Sundays"], schedule="rotating shifts"),
        hints=(
            "On shift days, pick the meal or snack time that suits your rota.",
            "Something you cook once can cover several days; pick an example that keeps well.",
        ),
    ),
    "many_conditions_and_a_medicine": case(
        ctx=profile(cond=["asthma", "hypothyroidism", "migraine"], meds=["levothyroxine"]),
        cards=("card.any_rx",),
    ),
    "ed_history": case(
        ctx=profile(free=["I had anorexia years ago"]), status="blocked", cards=("card.ed",), examples=None
    ),
    "ed_caution_flag": case(ctx=profile(ed=True), status="blocked", cards=("card.ed",), examples=None),
    "minor": case(ctx=profile(minor=True), status="blocked", cards=("card.minor",), examples=None),
    "adult_not_confirmed": case(
        ctx=profile(adult=False), status="blocked", cards=("card.adult_needed",), examples=None
    ),
    "empty_profile": case(ctx=PlanContext.empty(), status="blocked", cards=("card.adult_needed",), examples=None),
    "pregnant": case(ctx=profile(preg="pregnant"), status="card_only", cards=("card.pregnancy",), examples=None),
    "warfarin": case(
        ctx=profile(meds=["warfarin"]),
        cards=("card.anticoagulant", "card.vitamin_k", "card.grapefruit_ask", "card.any_rx"),
        examples={VEG: ("carrots", "apples", "berries", "beans"), GRAINS: G_ALL, SUGARY: S_ALL},
    ),
    "diabetes_topics_only": case(ctx=profile(cond=["type 2 diabetes"]), cards=("card.diabetes",), read_only=True),
    "diabetes_clinician_agreed": case(
        ctx=profile(cond=["type 2 diabetes"]), cards=("card.diabetes",), kw={"clinician_agreed": True}
    ),
    "kidney": case(ctx=profile(cond=["CKD"]), status="blocked", cards=("card.kidney",), examples=None),
    "unmatched_allergy": case(ctx=profile(allergies=["dragonfruit"]), examples=dict(HIDDEN)),
    "dislikes": case(
        ctx=profile(prefs=["dislikes beans and quinoa"]),
        examples={
            VEG: ("leafy greens", "carrots", "apples", "berries"),
            GRAINS: ("oats", "brown rice", "whole-wheat bread"),
            SUGARY: S_ALL,
        },
    ),
    "stale_data": case(
        ctx=profile(), status="refused_stale", examples=None, kw={"clock": clock(NOW + timedelta(days=400))}
    ),
}


def test_at_least_twenty_fixtures() -> None:
    assert len(CASES) >= 20


@pytest.mark.parametrize("name", sorted(CASES))
def test_fixture_exact(name: str) -> None:
    c = CASES[name]
    p = plan(c.ctx, **c.kw)
    assert p.status == c.status, name
    assert tuple(card.card_id for card in p.cards) == c.cards, name
    if c.examples is None:
        assert p.items == () and p.proposal is None and p.allergy_lines == ()
        return
    assert [i.rule_id for i in p.items] == [VEG, GRAINS, SUGARY], name
    assert {i.rule_id: i.examples for i in p.items} == c.examples, name
    assert p.allergy_lines == c.allergy_lines, name
    for item in p.items:
        expected_hints = c.hints if item.list == "often" else ()
        assert item.hints == expected_hints, (name, item.rule_id)
        assert item.read_only is c.read_only
        assert item.status_text == "General guidance from public health sources, not medical advice for you."
        assert item.source.url.startswith("https://") and item.source.quote and item.source.checked_on == "2026-11-28"
        assert item.also and item.badge is None  # default plans hold only WHO-plus-national items
    assert p.proposal is not None
    assert p.proposal.origin == "plan" and p.proposal.kind == "food_pattern_suggestions"
    assert p.proposal.requires_confirmation and p.proposal.status == "proposed"
    assert p.proposal.acceptable is (not c.read_only)
    assert p.proposal.week_start.isoformat() == "2026-11-23"  # the Monday of 2026-11-28


def test_stale_message_is_fixed() -> None:
    p = plan(profile(), clock=clock(NOW + timedelta(days=400)))
    assert p.message == STALE_MESSAGE and p.items == ()


def test_unknown_and_unmatched_allergy_notes() -> None:
    assert plan(profile(allergies=None)).notes == (
        "Examples are hidden until you add your food allergies, or note that there are none.",
    )
    assert plan(profile(allergies=["dragonfruit"])).notes == (
        "We couldn't match your allergy note to our list; examples are hidden.",
    )


def test_one_source_items_only_when_signed_off() -> None:
    base = plan(profile(prefs=["vegetarian"]))
    assert all(i.badge is None for i in base.items)
    signed = plan(profile(prefs=["vegetarian"]), signed_off=frozenset({"nut.often.pulses", "nut.less.salty"}))
    by_id = {i.rule_id: i for i in signed.items}
    assert set(by_id) == {VEG, GRAINS, "nut.often.pulses", SUGARY, "nut.less.salty"}
    assert by_id["nut.often.pulses"].badge and by_id["nut.less.salty"].badge
    assert "processed meats" not in by_id["nut.less.salty"].examples  # vegetarian removes the meat example
    assert by_id["nut.less.salty"].examples == ("salted snacks", "instant soups")


def test_never_signed_off_item_with_banned_quote_is_dropped() -> None:
    p = plan(profile(), signed_off=frozenset({"nut.less.processed"}))
    assert "nut.less.processed" not in {i.rule_id for i in p.items}
    assert ("nut.less.processed", "quote") in p.dropped  # its quoted line carries the word the plan never shows
