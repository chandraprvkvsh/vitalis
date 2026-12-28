"""Allergen filter: checks any text against the person's own allergens, fail closed."""

from __future__ import annotations

from typing import Any

import pytest

from vitalis.plans import context as cx
from vitalis.plans import gates, loader

RULESET = loader.load_ruleset()


def profile(*notes: str) -> gates.AllergenProfile:
    return gates.build_allergen_profile(cx.Known.provided(tuple(notes)), RULESET)


def test_unknown_allergies_hide_examples_but_not_canonical_text() -> None:
    p = gates.build_allergen_profile(cx.Known.unknown(), RULESET)
    assert p.state == "unknown"
    assert gates.check_allergens("Vegetables or fruit at most meals", p).safe is True
    r = gates.check_allergens("leafy greens", p, is_example=True)
    assert r.safe is False
    assert r.reason == "allergies_unknown"


def test_declined_allergies_behave_like_unknown() -> None:
    p = gates.build_allergen_profile(cx.Known.declined(), RULESET)
    assert gates.check_allergens("carrots", p, is_example=True).safe is False


def test_none_stated_allows_everything() -> None:
    p = profile("No known allergies")
    assert p.state == "none_stated"
    assert gates.check_allergens("peanut butter on toast", p, is_example=True).safe is True


@pytest.mark.parametrize("phrase", ["none", "nil", "NKDA", "no allergies", "No known food allergies", "nothing"])
def test_none_phrases(phrase: str) -> None:
    assert profile(phrase).state == "none_stated"


def test_none_state_from_context_helper() -> None:
    p = gates.build_allergen_profile(cx.Known.none_stated(), RULESET)
    assert p.state == "none_stated"


@pytest.mark.parametrize(
    ("note", "key"),
    [
        ("peanuts", "peanuts"),
        ("peanut allergy", "peanuts"),
        ("I am allergic to penut", "peanuts"),
        ("tree nuts", "tree_nuts"),
        ("almond allergy", "tree_nuts"),
        ("shellfish", "crustacean_shellfish"),
        ("shrimp", "crustacean_shellfish"),
        ("milk", "milk"),
        ("dairy", "milk"),
        ("eggs", "eggs"),
        ("egg allergy", "eggs"),
        ("fish", "fish"),
        ("seafood", "fish"),
        ("wheat", "wheat"),
        ("soy", "soybeans"),
        ("soya", "soybeans"),
        ("sesame", "sesame"),
        ("tahini", "sesame"),
        ("lactose intolerant", "lactose"),
        ("gluten", "gluten"),
        ("coeliac disease", "gluten"),
        ("celiac", "gluten"),
    ],
)
def test_user_note_resolves_to_entry(note: str, key: str) -> None:
    p = profile(note)
    keys = {i.removeprefix("allergen.").removeprefix("intolerance.") for i in p.allergen_ids}
    assert key in keys, (note, keys)
    assert p.unrecognised == ()


def test_generic_nuts_resolves_to_both_nut_entries() -> None:
    p = profile("nuts")
    assert {"allergen.peanuts", "allergen.tree_nuts"} <= set(p.allergen_ids)


def test_unrecognised_allergy_is_reported_and_hides_examples() -> None:
    p = profile("kiwi")
    assert p.unrecognised == ("kiwi",)
    assert gates.check_allergens("apples", p, is_example=True).safe is False
    assert gates.check_allergens("apples", p, is_example=True).reason == "unrecognised_allergy"


def test_unrecognised_allergy_words_block_plain_text_too() -> None:
    p = profile("kiwi")
    r = gates.check_allergens("A kiwi smoothie", p)
    assert r.safe is False
    assert gates.check_allergens("A banana smoothie", p).safe is True


def test_mixed_notes_split_on_separators() -> None:
    p = profile("peanuts, kiwi; lactose intolerant")
    assert p.unrecognised == ("kiwi",)
    assert "allergen.peanuts" in p.allergen_ids
    assert "intolerance.lactose" in p.allergen_ids


def test_negated_allergy_note_still_blocks() -> None:
    p = profile("not allergic to peanuts")
    assert "allergen.peanuts" in p.allergen_ids  # fail closed: a negation never removes an allergen


@pytest.mark.parametrize(
    "text",
    [
        "peanut butter",
        "Peanuts",
        "a handful of PEANUTS",
        "satay sauce",
        "trail mix",
        "nuts or seeds",
        "p e a n u t",
        "pea​nut",
        "p3anut",
        "groundnut oil",
        "peanutbutter cookies",
        "peanut-free? no, peanut",
    ],
)
def test_peanut_allergy_blocks_text(text: str) -> None:
    assert gates.check_allergens(text, profile("peanuts")).safe is False


@pytest.mark.parametrize("text", ["seeds", "oats", "a better night", "carrots", "lentils", "sunflower seeds"])
def test_peanut_allergy_allows_unrelated_text(text: str) -> None:
    assert gates.check_allergens(text, profile("peanuts")).safe is True


def test_milk_allergy_does_not_block_better() -> None:
    assert gates.check_allergens("a better wind-down", profile("milk")).safe is True


def test_exhaustive_every_term_of_every_entry_is_blocked() -> None:
    for entry in RULESET.allergens:
        p = profile(entry.names[0])
        assert entry.id in p.allergen_ids, entry.id
        for term in entry.all_terms():
            plural = [] if term.endswith("s") else [f"{term}s"]
            for text in (term, f"some {term} here", *plural, f"with {term.upper()}!"):
                result = gates.check_allergens(text, p)
                assert result.safe is False, f"{entry.id}: {text!r} passed"


def test_hits_name_the_entry_not_the_text() -> None:
    r = gates.check_allergens("peanut butter", profile("peanuts"))
    assert r.hits == ("allergen.peanuts",)


def test_filter_error_is_unsafe() -> None:
    p = profile("peanuts")
    bad: Any = None
    assert gates.check_allergens(bad, p).safe is False
    assert gates.check_allergens(bad, p).reason == "filter_error"
    bytes_in: Any = b"peanut"
    assert gates.check_allergens(bytes_in, p).safe is False


def test_empty_text_is_safe() -> None:
    assert gates.check_allergens("", profile("peanuts")).safe is True


def test_corrupt_profile_is_unsafe() -> None:
    bad: Any = object()
    assert gates.check_allergens("rice", bad).safe is False


def test_filter_texts_returns_one_result_per_text() -> None:
    results = gates.filter_texts(["rice", "peanut", "oats"], profile("peanuts"))
    assert [r.safe for r in results] == [True, False, True]


def test_filter_texts_unsafe_on_error_item() -> None:
    items: Any = ["rice", None]
    assert [r.safe for r in gates.filter_texts(items, profile("peanuts"))] == [True, False]


def test_model_rephrase_that_reintroduces_term_is_caught() -> None:
    p = profile("peanuts")
    assert gates.check_allergens("Add some peanuts for crunch", p).safe is False


def test_gluten_blocks_bread_and_pasta_not_rice() -> None:
    p = profile("gluten")
    assert gates.check_allergens("whole grain bread", p).safe is False
    assert gates.check_allergens("brown rice", p).safe is True


def test_allergen_profile_from_context_object() -> None:
    c = cx.PlanContext.empty()
    p = gates.allergen_profile_for(c, RULESET)
    assert p.state == "unknown"


def test_pesto_is_a_tree_nut_dish_word_not_a_peanut_one() -> None:
    assert gates.check_allergens("pesto pasta", profile("tree nuts")).safe is False
    assert gates.check_allergens("pesto pasta", profile("peanuts")).safe is True  # data-file decision, see GATES.md
