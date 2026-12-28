"""Schema tests: required provenance, strict fields, hard exclusions."""

from __future__ import annotations

from typing import Any

import pytest
from plans_helpers import good_rule

from vitalis.plans import schema


def rule(**changes: Any) -> dict[str, Any]:
    rec = good_rule()
    for key, value in changes.items():
        if value is None:
            rec.pop(key, None)
        else:
            rec[key] = value
    return rec


def test_good_rule_validates() -> None:
    item = schema.validate_guideline_rule(rule())
    assert item.id == "act.test.item"
    assert item.review_due.isoformat() == "2027-11-28"


@pytest.mark.parametrize(
    "missing", ["id", "text", "source_id", "source_url", "quoted_line", "checked_on", "review_due", "tier", "status"]
)
def test_missing_provenance_field_fails_closed(missing: str) -> None:
    with pytest.raises(schema.PlansDataError, match=missing):
        schema.validate_guideline_rule(rule(**{missing: None}))


def test_empty_quote_fails() -> None:
    with pytest.raises(schema.PlansDataError, match="quoted_line"):
        schema.validate_guideline_rule(rule(quoted_line="   "))


def test_unknown_field_is_rejected() -> None:
    with pytest.raises(schema.PlansDataError, match="unknown field"):
        schema.validate_guideline_rule(rule(colour="red"))


def test_bad_tier_rejected() -> None:
    with pytest.raises(schema.PlansDataError, match="tier"):
        schema.validate_guideline_rule(rule(tier=3))


def test_unverified_status_rejected_in_main_files() -> None:
    with pytest.raises(schema.PlansDataError, match="VERIFIED"):
        schema.validate_guideline_rule(rule(status="UNVERIFIED"))


@pytest.mark.parametrize(
    "url", ["http://www.cdc.gov/x", "https://blog.example.com/x", "https://cdc.gov.evil.com/x", "ftp://cdc.gov"]
)
def test_non_primary_or_insecure_url_rejected(url: str) -> None:
    with pytest.raises(schema.PlansDataError, match="source_url"):
        schema.validate_guideline_rule(rule(source_url=url))


def test_review_due_must_be_twelve_months_after_checked_on() -> None:
    with pytest.raises(schema.PlansDataError, match="review_due"):
        schema.validate_guideline_rule(rule(review_due="2028-11-28"))
    with pytest.raises(schema.PlansDataError, match="review_due"):
        schema.validate_guideline_rule(rule(review_due="2027-05-28"))


def test_bad_date_rejected() -> None:
    with pytest.raises(schema.PlansDataError, match="checked_on"):
        schema.validate_guideline_rule(rule(checked_on="28/11/2026"))


def test_design_tier_not_allowed_on_guideline_rules() -> None:
    with pytest.raises(schema.PlansDataError, match="design"):
        schema.validate_guideline_rule(rule(tier="design", source_url="docs/ADDENDUM-1.md#2"))


def test_design_tier_allowed_for_gates_with_local_doc_url() -> None:
    gate = {
        "id": "gate.t",
        "text": "Check with your clinician first.",
        "card_id": "card.t",
        "matches": ["thing"],
        "actions": {"nutrition": "allowed", "activity": "allowed", "sleep": "allowed"},
        "source_id": "design.addendum1",
        "source_url": "docs/ADDENDUM-1.md#2",
        "quoted_line": "A possible minor turns OFF all plan features (the LLM is already paused).",
        "checked_on": "2026-11-28",
        "review_due": "2027-11-28",
        "tier": "design",
        "status": "VERIFIED",
    }
    assert schema.validate_gate(gate).tier == "design"


def test_food_agreement_rule() -> None:
    base = rule(
        area="nutrition",
        list="often",
        text="Vegetables or fruit at most meals",
        source_id="who.diet.fact",
        source_url="https://www.who.int/news-room/fact-sheets/detail/healthy-diet",
        quoted_line="Carbohydrates in the diet should come primarily from whole grains, vegetables, fruits and pulses.",
    )
    # one source without badge and sign-off flag is rejected
    with pytest.raises(schema.PlansDataError, match="agreement"):
        schema.validate_guideline_rule({**base, "agreement": "one_source"})
    ok = {**base, "agreement": "one_source", "badge": "one_source", "signoff_required": True, "allergen_tags": []}
    assert schema.validate_guideline_rule(ok).badge == "one_source"
    # "both" without a corroborating national source is rejected
    with pytest.raises(schema.PlansDataError, match="corroborat"):
        schema.validate_guideline_rule({**base, "agreement": "both", "allergen_tags": []})
    corr = [
        {
            "source_id": "dga.2025",
            "source_url": "https://realfood.gov/",
            "quoted_line": "Whole grains are encouraged. Refined carbohydrates are not.",
        }
    ]
    assert schema.validate_guideline_rule({**base, "agreement": "both", "corroboration": corr, "allergen_tags": []})
    # corroboration from the same publisher does not count
    same = [
        {
            "source_id": "who.pa.fact",
            "source_url": "https://www.who.int/news-room/fact-sheets/detail/physical-activity",
            "quoted_line": "any amount of physical activity is better than none",
        }
    ]
    with pytest.raises(schema.PlansDataError, match="corroborat"):
        schema.validate_guideline_rule({**base, "agreement": "both", "corroboration": same, "allergen_tags": []})


def test_nutrition_item_needs_list_and_agreement() -> None:
    with pytest.raises(schema.PlansDataError, match="list"):
        schema.validate_guideline_rule(rule(area="nutrition"))
