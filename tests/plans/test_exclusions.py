"""Hard exclusions (ADDENDUM-1 decisions 4, 10; section 6): the schema must reject them, in every field and nesting."""

from __future__ import annotations

from typing import Any

import pytest
from plans_helpers import good_rule

from vitalis.plans import schema

FORBIDDEN_KEYS = [
    "calories",
    "calorie_target",
    "kcal",
    "kcal_per_day",
    "macros",
    "macro_split",
    "protein_per_kg",
    "protein_g",
    "weight",
    "target_weight",
    "goal_weight",
    "weight_kg",
    "bmi",
    "bmi_range",
    "heart_rate",
    "heart_rate_zone",
    "hr_zone",
    "bpm",
    "max_hr",
    "target",
    "targets",
    "dose",
    "dosage",
    "dose_mg",
    "supplement",
    "supplements",
    "Calories",
    "CALORIES",
    "heart-rate",
    "proteinPerKg",
]


@pytest.mark.parametrize("key", FORBIDDEN_KEYS)
def test_forbidden_field_is_rejected_top_level(key: str) -> None:
    rec = good_rule()
    rec[key] = 1200
    with pytest.raises(schema.PlansDataError, match="forbidden field"):
        schema.validate_guideline_rule(rec)


@pytest.mark.parametrize("key", ["calories", "bmi", "heart_rate", "protein_per_kg", "weight", "dose"])
def test_forbidden_field_is_rejected_when_nested(key: str) -> None:
    rec = good_rule()
    rec["corroboration"] = [{"source_id": "x", "source_url": "https://cdc.gov/x", "quoted_line": "y", key: 1}]
    with pytest.raises(schema.PlansDataError, match="forbidden field"):
        schema.validate_guideline_rule(rec)
    with pytest.raises(schema.PlansDataError, match="forbidden field"):
        schema.check_forbidden_fields("t", {"a": [{"b": {key: 2}}]})


def test_calorie_item_text_is_rejected() -> None:
    for text in [
        "Eat 1,200 kcal a day",
        "Around 2000 calories",
        "Eat 1200 kcal",
        "Aim for 120 g protein",
        "Weigh 70 kg",
    ]:
        with pytest.raises(schema.PlansDataError):
            schema.validate_guideline_rule({**good_rule(), "text": text})


@pytest.mark.parametrize(
    "text",
    [
        "Take 500 mg of magnesium",
        "A daily multivitamin",
        "Melatonin before bed",
        "Creatine for strength",
        "Protein powder after training",
        "Omega-3 fish oil",
        "Probiotics each morning",
        "A vitamin D supplement",
        "Collagen with breakfast",
        "Zinc for immunity",
    ],
)
def test_supplements_and_dosing_rejected(text: str) -> None:
    with pytest.raises(schema.PlansDataError):
        schema.validate_guideline_rule({**good_rule(), "text": text})


@pytest.mark.parametrize("text", ["Avoid sugary drinks", "Avoid processed meat", "You must avoid salt", "avoid"])
def test_avoid_not_valid_in_item_text(text: str) -> None:
    with pytest.raises(schema.PlansDataError, match="avoid"):
        schema.validate_guideline_rule({**good_rule(), "text": text})


@pytest.mark.parametrize("key", ["avoid", "avoid_list", "never_eat"])
def test_avoid_fields_rejected(key: str) -> None:
    rec: dict[str, Any] = good_rule()
    rec[key] = ["sugar"]
    with pytest.raises(schema.PlansDataError):
        schema.validate_guideline_rule(rec)


@pytest.mark.parametrize(
    "text",
    [
        "You have low iron",
        "This sounds like diabetes",
        "You should eat more fruit",
        "You must move more",
        "Push through the pain",
        "Detox with greens",
        "A cleanse for a week",
        "Burn off lunch",
        "Lose weight steadily",
        "Intermittent fasting works",
        "Boost immunity with vegetables",
        "No pain no gain",
        "A cure for tiredness",
        "Your symptoms point to anaemia",
        "Consistent with a sleep disorder",
        "Hit your target each day",
        "Reach a deficit",
        "Stay in your heart rate zone",
    ],
)
def test_diagnostic_or_prescriptive_wording_rejected(text: str) -> None:
    with pytest.raises(schema.PlansDataError):
        schema.validate_guideline_rule({**good_rule(), "text": text})


def test_digits_banned_except_on_information_items() -> None:
    with pytest.raises(schema.PlansDataError, match="digit"):
        schema.validate_guideline_rule({**good_rule(), "text": "Walk 10 minutes"})
    info = {
        **good_rule(),
        "area": "sleep",
        "kind": "information",
        "source_id": "cdc.sleep",
        "source_url": "https://www.cdc.gov/sleep/about/index.html",
        "text": "Public guidance says adults generally need 7 or more hours.",
        "quoted_line": "7 or more hours",
    }
    assert schema.validate_guideline_rule(info)
    with pytest.raises(schema.PlansDataError, match="digit"):
        schema.validate_guideline_rule({**info, "area": "activity"})


def test_exclusions_hold_for_every_shipped_item() -> None:
    from vitalis.plans import loader

    rs = loader.load_ruleset()
    texts = [r.text for r in rs.rules] + [g.text for g in rs.gates] + [a.text for a in rs.allergens]
    assert texts
    for text in texts:
        schema.check_text("shipped", "item", text, allow_digits=True)
        assert "avoid" not in text.lower()
