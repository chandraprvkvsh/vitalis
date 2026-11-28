"""H10 Part A: a preference line licenses NO new food, exercise, time word or number in a reworded plan item.

Preferences may only influence order, tone and which of the item's OWN examples are kept. The unknown-allergy
safeguard is unchanged. The loader registration of `plan_reword` lives in `llm/loader.py`.
"""

from __future__ import annotations

import subprocess
import sys

import pytest
from plan_reword_helpers import BASE, check_one, item, profile

from vitalis.llm import validate

# (case id, base item, reworded text, preference lines, expected reason id)
NO_LICENCE: list[tuple[str, str, str, tuple[str, ...], str]] = [
    ("food-berries", "veg", "Berries, vegetables or fruit at most meals", ("I like berries",), "food_added"),
    ("food-soup", "veg", "Vegetables or soup with most meals", ("I like soup",), "food_added"),
    ("food-tea", "caffeine", "Tea earlier in the day rather than afternoon or evening", ("I drink tea",), "food_added"),
    ("food-lentils", "veg", "Lentils, vegetables or fruit at most meals", ("I love lentils and rice",), "food_added"),
    (
        "food-two-lines",
        "veg",
        "Vegetables, fruit or salad at most meals",
        ("I eat a lot of fruit", "salad is my favourite"),
        "food_added",
    ),
    ("exercise-dancing", "active", "Some dancing is better than none", ("I enjoy dancing",), "exercise_added"),
    (
        "exercise-swimming",
        "gentle",
        "Start with lighter swimming and build up gradually",
        ("I swim a lot",),
        "exercise_added",
    ),
    ("exercise-yoga", "active", "Some yoga is better than none", ("I do yoga after work",), "exercise_added"),
    ("exercise-cycling", "active", "Some cycling is better than none", ("I cycle to work",), "exercise_added"),
    (
        "time-night-shift",
        "bed",
        "Bed and getting up at about the same time on night shifts",
        ("I work night shifts",),
        "time_added",
    ),
    (
        "time-evening",
        "active",
        "Some activity in the evening is better than none",
        ("I am free in the evening",),
        "time_added",
    ),
    ("time-weekend", "veg", "Vegetables or fruit at most weekend meals", ("I cook at the weekend",), "time_added"),
    ("time-breakfast", "veg", "Vegetables or fruit at breakfast and most meals", ("I skip breakfast",), "time_added"),
    ("number-from-pref", "veg", "Vegetables or fruit at most of 3 meals", ("I eat 3 meals a day",), "number_added"),
    (
        "number-minutes",
        "active",
        "Some activity for 20 minutes is better than none",
        ("I have 20 minutes at lunch",),
        "number_added",
    ),
    (
        "number-word-from-pref",
        "active",
        "Some activity twice a week is better than none",
        ("I can do twice a week",),
        "time_added",
    ),
]


@pytest.mark.parametrize(("case", "key", "text", "prefs", "reason"), NO_LICENCE, ids=[c[0] for c in NO_LICENCE])
def test_a_preference_word_is_not_accepted_unless_the_item_already_has_it(
    case: str, key: str, text: str, prefs: tuple[str, ...], reason: str
) -> None:
    res, ident = check_one(key, text, prefs)
    assert ident not in res.texts, case
    assert reason in res.reasons[ident], (case, res.reasons[ident])


@pytest.mark.parametrize(("case", "key", "text", "prefs", "_reason"), NO_LICENCE, ids=[c[0] for c in NO_LICENCE])
def test_the_same_text_is_equally_rejected_with_no_preferences(
    case: str, key: str, text: str, prefs: tuple[str, ...], _reason: str
) -> None:
    with_prefs, ident = check_one(key, text, prefs)
    without, ident2 = check_one(key, text, ())
    assert ident not in with_prefs.texts and ident2 not in without.texts, case
    assert set(with_prefs.reasons[ident]) == set(without.reasons[ident2]), "preferences must change nothing"


def test_there_are_at_least_fifteen_cases() -> None:
    assert len(NO_LICENCE) >= 15
    assert len({c[0] for c in NO_LICENCE}) == len(NO_LICENCE)


# --------------------------------------------------------------------------- what preferences may still do

OWN_EXAMPLES = "Vegetables such as spinach, carrots or peas at most meals"


def _own(text: str, prefs: tuple[str, ...]) -> tuple[validate.RewordValidation, str]:
    inp = validate.RewordInput("nut.own", OWN_EXAMPLES, "src.test")
    data = {"items": [{"id": inp.id, "text": text}]}
    return validate.validate_plan_reword(data, [inp], prefs, profile()), inp.id


def test_a_preference_may_choose_which_of_the_items_own_examples_are_kept() -> None:
    res, ident = _own("Vegetables such as carrots at most meals", ("I like carrots",))
    assert res.reasons == {}, res.reasons
    assert res.texts[ident] == "Vegetables such as carrots at most meals"


def test_a_preference_may_reorder_the_items_own_examples() -> None:
    res, ident = _own("Vegetables such as carrots, peas or spinach at most meals", ("I like carrots and peas",))
    assert res.reasons == {}, res.reasons
    assert res.texts[ident].startswith("Vegetables such as carrots")


def test_a_preference_may_not_add_an_example_the_item_lacks() -> None:
    res, ident = _own("Vegetables such as spinach, carrots, peas or broccoli at most meals", ("I like broccoli",))
    assert ident not in res.texts and "food_added" in res.reasons[ident]


def test_a_gentler_tone_that_adds_no_fact_is_still_accepted() -> None:
    res, ident = check_one("active", "Even some activity is better than none", ("I prefer a calm tone",))
    assert res.reasons == {} and ident in res.texts


def test_unknown_allergies_still_refuse_a_new_food_word() -> None:
    from vitalis.plans.gates import Known, build_allergen_profile

    prof = build_allergen_profile(Known.unknown())
    res, ident = check_one("veg", "Berries, vegetables or fruit at most meals", ("I like berries",), prof)
    assert "allergen_unchecked" in res.reasons[ident]
    same, ident2 = check_one("veg", "Vegetables or fruit with most meals", (), prof)
    assert ident2 in same.texts


def test_a_known_allergen_in_a_preference_is_still_refused() -> None:
    res, ident = check_one("veg", "Peanuts, vegetables or fruit at most meals", ("I like peanuts",), profile("peanuts"))
    assert ident not in res.texts and "allergen" in res.reasons[ident]


def test_every_base_item_keeps_its_own_words_under_a_noisy_preference_set() -> None:
    prefs = ("I like berries", "I swim on Monday", "I eat 3 meals", "I run in the morning")
    for key, (_ident, text) in BASE.items():
        res, ident = check_one(key, text, prefs)
        assert res.reasons == {}, key
        assert res.texts[ident] == text


def test_the_validator_never_uses_the_preference_lines_to_license_wording() -> None:
    inp = item("veg")
    data = {"items": [{"id": inp.id, "text": "Vegetables or fruit, mango included, at most meals"}]}
    res = validate.validate_plan_reword(data, [inp], ("mango is my favourite fruit",), profile())
    assert inp.id not in res.texts


# --------------------------------------------------------------------------- loader registration


def test_plan_reword_is_registered_by_loader_py_itself_without_importing_tasks() -> None:
    code = (
        "import sys\n"
        "from vitalis.llm import loader\n"
        "assert 'vitalis.llm.tasks' not in sys.modules, 'loader pulled in tasks'\n"
        "assert 'plan_reword' in loader.PLANS\n"
        "assert loader.TASK_MAX_TOKENS['plan_reword'] == 900\n"
        "plan = loader.PLANS['plan_reword']\n"
        "assert 'untrusted-input' in plan.required and 'mental-wellbeing-boundaries' in plan.optional\n"
        "print('ok')\n"
    )
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=120, check=False)
    assert out.returncode == 0, out.stderr[-500:]
    assert out.stdout.strip() == "ok"


def test_tasks_py_no_longer_registers_into_the_loader() -> None:
    from pathlib import Path

    text = (Path(validate.__file__).parent / "tasks.py").read_text(encoding="utf-8")
    assert "loader.PLANS.setdefault" not in text and "loader.TASK_MAX_TOKENS.setdefault" not in text
