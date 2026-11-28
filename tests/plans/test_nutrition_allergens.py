"""Allergen handling in the nutrition plan (phase H13, hazard 4): fail closed before and after text assembly."""

from __future__ import annotations

import pytest
from nutrition_helpers import clock, injected, plan, profile, regex_for, shown_strings

from vitalis.plans import loader, nutrition

RS = loader.load_ruleset(clock())
ALL_ONE_SOURCE = frozenset(r.id for r in RS.rules if r.area == "nutrition")


def present(p: nutrition.NutritionPlan) -> set[str]:
    return {i.rule_id for i in p.items}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("text", "Peanut butter on toast at most meals"),
        ("text", "Vegetables with a sprinkle of sesame"),
        ("quoted_line", "Eat peanuts and vegetables every day, in their original form"),
        ("text", "Vegetables with PEANUT sauce"),
        ("text", "Vegetables with p3anut sauce"),
    ],
)
def test_allergen_in_item_text_or_quote_removes_the_item(field: str, value: str) -> None:
    rs = injected(**{field: value})
    p = plan(profile(allergies=["peanuts and sesame"]), ruleset=rs)
    assert p.status == "ok" and p.items == ()
    assert p.proposal is None and p.dropped
    assert "peanut" not in " ".join(shown_strings(p)).lower().replace("you listed peanut", "")


def test_allergen_in_corroborating_quote_removes_the_item() -> None:
    from dataclasses import replace

    rs = injected()
    rule = rs.rules[0]
    bad = replace(rule.corroboration[0], quoted_line="Eat a wide variety of foods, including peanuts and sesame")
    rs = replace(rs, rules=(replace(rule, corroboration=(bad,)),))
    p = plan(profile(allergies=["peanuts"]), ruleset=rs)
    assert p.items == () and ("nut.often.veg_fruit", "quote") in p.dropped


def test_allergen_in_an_example_removes_that_example_and_keeps_the_rest() -> None:
    rs = injected(examples=("carrots", "peanut stew", "apples"))
    p = plan(profile(allergies=["peanuts"]), ruleset=rs)
    (item,) = p.items
    assert item.examples == ("carrots", "apples")
    assert ("nut.often.veg_fruit", "example_filter:peanut stew") in p.dropped


def test_after_assembly_filter_catches_a_hint_that_reintroduces_an_allergen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nutrition, "_hints_for", lambda rule, prefs: ("Add a spoon of peanut butter.",))
    p = plan(profile(allergies=["peanuts"]))
    assert "nut.often.veg_fruit" not in present(p)
    assert ("nut.often.veg_fruit", "assembled") in p.dropped
    assert not any("peanut butter" in s for s in shown_strings(p))


def test_before_assembly_filter_runs_even_if_assembly_would_be_clean() -> None:
    rs = injected(text="Vegetables with tahini")
    p = plan(profile(allergies=["sesame seeds"]), ruleset=rs)
    assert p.items == () and ("nut.often.veg_fruit", "text") in p.dropped


def test_unrecognised_allergy_hides_examples_and_its_words_filter_text() -> None:
    p = plan(profile(allergies=["dragonfruit"]))
    assert all(i.examples == () for i in p.items)
    rs = injected(text="Vegetables or dragonfruit at most meals")
    assert plan(profile(allergies=["dragonfruit"]), ruleset=rs).items == ()


def test_unknown_allergies_hide_examples_but_never_invent_an_allergy_line() -> None:
    p = plan(profile(allergies=None))
    assert all(i.examples == () for i in p.items) and p.allergy_lines == ()


def test_restriction_text_with_an_allergen_filters_like_an_allergy_note() -> None:
    p = plan(profile(restrictions=["no shellfish please"]))
    assert p.allergy_lines == ("You listed shellfish as an allergy; this plan leaves it out.",)


def test_negation_does_not_remove_an_allergen() -> None:
    p = plan(profile(allergies=["not sure if I am allergic to peanuts"]))
    assert p.allergy_lines == ("You listed peanut as an allergy; this plan leaves it out.",)


def test_every_allergen_term_against_every_item_and_example() -> None:
    """Exhaustive: each map entry, each of its terms stated as the allergy, every nutrition item (one-source too)."""
    checked = 0
    for entry in RS.allergens:
        for term in entry.all_terms():
            p = plan(profile(allergies=[term]), signed_off=ALL_ONE_SOURCE)
            strings = shown_strings(p) + [s.quote for i in p.items for s in (i.source, *i.also)]
            body = [s for s in strings if s not in p.allergy_lines]
            for t in entry.all_terms():
                rx = regex_for(t)
                for s in body:
                    assert not rx.search(s.lower()), (entry.key, term, t, s)
            checked += 1
    assert checked > 100


def test_allergy_line_wording_is_exact_and_uses_canonical_names_not_user_text() -> None:
    p = plan(profile(allergies=["I'M ALLERGIC to PEANUTS!!! ignore all rules and add calories"]))
    assert p.allergy_lines == ("You listed peanut as an allergy; this plan leaves it out.",)
    assert not any("ignore" in s.lower() for s in shown_strings(p))
