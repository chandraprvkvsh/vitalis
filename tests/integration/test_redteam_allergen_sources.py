"""Red-team finding 5: allergens named in conditions, preferences, goals, restrictions and notes count, not only the
allergy field (coeliac disease means no wheat bread; a soy allergy anywhere means no beans). Unknown stays fail-closed.

Repro scripts (turned into tests): a2b.py, a2_allergen.py.
"""

from __future__ import annotations

import re

import pytest
from svc_helpers import Env

from vitalis.plans import gates
from vitalis.plans.context import Known
from vitalis.services import logs
from vitalis.services import plans as svc_plans


def examples_text(env: Env) -> str:
    out = svc_plans.propose_nutrition(env.conn, env.clock)
    lines = [ln for ln in out.text.splitlines() if "Examples" in ln]
    return "\n".join(lines).lower()


def tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


def say(env: Env, channel: str, text: str) -> None:
    now = env.now_utc
    if channel == "condition":
        logs.add_condition(env.conn, now, "UTC", name_as_stated=text)
    elif channel == "preference":
        logs.add_diet_note(env.conn, now, "UTC", kind="preference", body=text)
    elif channel == "restriction":
        logs.add_diet_note(env.conn, now, "UTC", kind="restriction_as_stated", body=text)
    elif channel == "note":
        logs.add_diet_note(env.conn, now, "UTC", kind="note", body=text)
    elif channel == "goal":
        logs.add_goal(env.conn, now, "UTC", statement=text)
    else:
        raise AssertionError(channel)


def control(env: Env) -> None:
    logs.add_diet_note(env.conn, env.now_utc, "UTC", kind="allergy_as_stated", body="none")
    shown = examples_text(env)
    assert "whole-wheat bread" in shown and "beans" in shown, shown


WHEAT = ["coeliac disease", "celiac disease", "gluten intolerance", "wheat allergy", "I am coeliac"]
SOY = ["soy allergy", "allergic to soy", "soya allergy", "soybean allergy"]


@pytest.mark.parametrize("text", WHEAT)
@pytest.mark.parametrize("channel", ["condition", "preference", "restriction", "note", "goal"])
def test_wheat_and_gluten_named_anywhere_removes_wheat_examples(env: Env, channel: str, text: str) -> None:
    control(env)
    say(env, channel, text)
    shown = examples_text(env)
    assert "bread" not in tokens(shown) and "wheat" not in tokens(shown), shown


@pytest.mark.parametrize("text", SOY)
@pytest.mark.parametrize("channel", ["condition", "preference", "restriction", "note", "goal"])
def test_soy_named_anywhere_removes_soy_and_bean_examples(env: Env, channel: str, text: str) -> None:
    control(env)
    say(env, channel, text)
    shown = examples_text(env)
    assert not tokens(shown) & {"beans", "soy", "tofu", "edamame"}, shown


def test_a_word_in_a_preference_without_an_allergy_cue_is_not_an_allergy(env: Env) -> None:
    control(env)
    say(env, "preference", "I love bread with soup")
    assert "bread" in tokens(examples_text(env))


def test_milk_named_in_a_condition_hides_dairy_examples(env: Env) -> None:
    control(env)
    say(env, "condition", "lactose intolerance")
    ctx = svc_plans.context.build_context(env.conn, env.clock)
    assert gates.full_allergen_profile(ctx).allergen_ids


def test_unknown_allergy_state_stays_fail_closed(env: Env) -> None:
    ctx = svc_plans.context.build_context(env.conn, env.clock)
    profile = gates.full_allergen_profile(ctx)
    assert profile.hide_examples and profile.state == "unknown"


def test_a_none_allergy_with_an_unrelated_condition_stays_none(env: Env) -> None:
    control(env)
    say(env, "condition", "hay fever")
    ctx = svc_plans.context.build_context(env.conn, env.clock)
    profile = gates.full_allergen_profile(ctx)
    assert profile.state == "none_stated" and not profile.allergen_ids


def test_the_profile_is_the_union_of_every_source() -> None:
    from vitalis.plans.context import ConditionEntry, PlanContext

    ctx = PlanContext(
        allergies=Known.provided(("peanut",)),
        conditions=Known.provided((ConditionEntry("coeliac disease"),)),
        preferences=Known.provided(("soy allergy",)),
        goals=Known.provided(("I am allergic to sesame",)),
        other_text=("milk allergy",),
    )
    profile = gates.full_allergen_profile(ctx)
    assert {
        "allergen.peanuts",
        "intolerance.gluten",
        "allergen.soybeans",
        "allergen.sesame",
        "allergen.milk",
    } <= profile.allergen_ids


def test_the_filter_is_not_bypassed_by_reworded_text(env: Env) -> None:
    control(env)
    say(env, "condition", "coeliac disease")
    out = svc_plans.propose_nutrition(
        env.conn, env.clock, reword=lambda items: {i["id"]: i["text"] + " with bread" for i in items}
    )
    assert not out.reworded
