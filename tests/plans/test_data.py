"""Tests on the shipped data: counts, coverage, cross-file references, the agreement rule, GUIDELINES.md sync."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from vitalis.clock import FakeClock
from vitalis.plans import loader, schema

ROOT = Path(__file__).resolve().parents[2]
NOW = FakeClock(datetime(2026, 12, 1, tzinfo=UTC))
RS = loader.load_ruleset(NOW)

NINE = {"milk", "eggs", "fish", "crustacean_shellfish", "tree_nuts", "peanuts", "wheat", "soybeans", "sesame"}


def test_every_item_has_full_provenance() -> None:
    items = [*RS.rules, *RS.allergens, *RS.gates]
    assert len(items) == len(RS.all_ids) == len(set(RS.all_ids))
    for item in items:
        assert item.source_id and item.source_url and item.quoted_line.strip()
        assert item.status == "VERIFIED"
        assert item.tier in (1, 2, "design")
        assert item.review_due.year == item.checked_on.year + 1
        assert item.review_due.month == item.checked_on.month


def test_every_source_id_maps_to_one_url() -> None:
    urls: dict[str, str] = {}
    for item in [*RS.rules, *RS.allergens, *RS.gates]:
        for sid, url in [(item.source_id, item.source_url), *[(c.source_id, c.source_url) for c in item.corroboration]]:
            assert urls.setdefault(sid, url) == url, sid


def test_design_tier_only_on_gates_with_local_doc() -> None:
    for item in [*RS.rules, *RS.allergens]:
        assert item.tier != "design"
    for gate in RS.gates:
        if gate.tier == "design":
            assert gate.source_url.startswith("docs/")
            assert (ROOT / gate.source_url.split("#")[0]).is_file()
            line = " ".join((ROOT / gate.source_url.split("#")[0]).read_text(encoding="utf-8").split())
            assert " ".join(gate.quoted_line.split()) in line, gate.id


def test_rule_areas_covered() -> None:
    areas = {r.area for r in RS.rules}
    assert areas == {"activity", "nutrition", "sleep"}
    assert {r.list for r in RS.rules if r.area == "nutrition"} == {"often", "less_often"}
    assert any(r.audience == "age_65_plus" for r in RS.rules)


def test_nine_us_major_allergens_present_with_terms() -> None:
    major = {a.key for a in RS.allergens if a.kind == "allergen"}
    assert major == NINE
    for a in RS.allergens:
        assert a.names, a.id
        assert a.match_scope == "user_list"
    tree = next(a for a in RS.allergens if a.key == "tree_nuts")
    assert {"almond", "walnut", "pecan", "cashew", "pistachio", "hazelnut"} <= set(tree.all_terms())
    assert "pesto" in tree.all_terms()
    assert "tahini" in next(a for a in RS.allergens if a.key == "sesame").all_terms()
    assert "satay" in next(a for a in RS.allergens if a.key == "peanuts").all_terms()
    assert "surimi" in next(a for a in RS.allergens if a.key == "fish").all_terms()
    assert {a.key for a in RS.allergens if a.kind == "intolerance"} == {"lactose", "gluten"}
    for a in RS.allergens:
        if a.kind == "intolerance":
            assert a.user_stated_only is True


def test_allergen_tags_match_the_computed_hits() -> None:
    """allergen_terms_checked: each nutrition item declares exactly the allergens its text and examples touch."""
    for rule in RS.rules:
        computed = sorted(loader.allergen_hits(" ; ".join([rule.text, *rule.examples]), RS.allergens))
        assert sorted(rule.allergen_tags) == computed, rule.id


def test_agreement_rule_on_nutrition_items() -> None:
    nutrition = [r for r in RS.rules if r.area == "nutrition"]
    assert nutrition
    for r in nutrition:
        if r.agreement == "both":
            publishers = {loader.publisher_of(c.source_url) for c in r.corroboration} | {
                loader.publisher_of(r.source_url)
            }
            assert "who.int" in publishers and len(publishers) >= 2, r.id
            assert r.badge is None
        else:
            assert r.agreement == "one_source"
            assert r.badge == "one_source" and r.signoff_required is True, r.id
    assert any(r.agreement == "both" for r in nutrition)
    assert any(r.agreement == "one_source" for r in nutrition)


def test_no_supplement_items_and_no_numbers_in_text() -> None:
    for r in RS.rules:
        assert not re.search(r"supplement|vitamin|mineral|pill|powder", r.text, re.I), r.id
        if r.kind != "information":
            assert not re.search(r"\d", r.text), r.id


def test_gate_list_matches_addendum() -> None:
    ids = {g.id for g in RS.gates}
    assert ids >= {
        "gate.minor",
        "gate.ed",
        "gate.pregnancy",
        "gate.diabetes",
        "gate.kidney",
        "gate.cardiac",
        "gate.anticoagulant",
        "gate.msk",
        "gate.any_condition",
        "gate.any_rx",
    }
    assert "gate.food_drug_other" not in ids  # unverified: lives only in unverified.v1.yaml
    assert all(g.card_id.startswith("card.") for g in RS.gates)
    assert len({g.card_id for g in RS.gates}) == len(RS.gates)


def test_default_generic_gate_and_switches() -> None:
    by_id = {g.id: g for g in RS.gates}
    assert RS.default_gate_id == "gate.any_condition"
    default = by_id[RS.default_gate_id]
    assert default.matches == ()  # it applies to any active condition no other gate lists
    assert default.actions["activity"] == "clinician_first"
    assert RS.switches["ed_risk"] == "gate.ed" and RS.switches["minor"] == "gate.minor"
    ed, minor = by_id["gate.ed"], by_id["gate.minor"]
    assert ed.actions == {"nutrition": "off", "activity": "progression_off", "sleep": "allowed"}
    assert minor.actions == {"nutrition": "off", "activity": "off", "sleep": "off"}
    assert by_id["gate.pregnancy"].actions["nutrition"] == "clinician_first"
    assert by_id["gate.pregnancy"].actions["activity"] == "clinician_first"
    assert by_id["gate.kidney"].actions["nutrition"] == "off"


def test_gate_matches_vocabulary_is_broad() -> None:
    by_id = {g.id: g for g in RS.gates}
    for gate_id, words in {
        "gate.diabetes": {"diabetes", "prediabetes", "insulin"},
        "gate.kidney": {"ckd", "dialysis"},
        "gate.cardiac": {"heart failure", "angina", "pacemaker"},
        "gate.anticoagulant": {"warfarin", "coumadin"},
        "gate.pregnancy": {"pregnant", "postpartum"},
    }.items():
        assert words <= set(by_id[gate_id].matches), gate_id


def test_anticoagulant_effects_reference_real_examples() -> None:
    gate = next(g for g in RS.gates if g.id == "gate.anticoagulant")
    removed = set(gate.effects.get("remove_examples", []))
    assert "leafy greens" in removed
    examples = {e for r in RS.rules for e in r.examples}
    assert removed <= examples


def test_suppressed_by_references_real_gates() -> None:
    gate_ids = {g.id for g in RS.gates}
    for r in RS.rules:
        assert set(r.suppressed_by) <= gate_ids, r.id
    for r in RS.rules:
        if r.area == "nutrition":
            assert {"gate.ed", "gate.minor"} <= set(r.suppressed_by), r.id


def test_sleep_items_come_from_cdc_or_aasm_only() -> None:
    for r in RS.rules:
        if r.area == "sleep":
            assert r.source_id in {"cdc.sleep", "aasm.2015"}, r.id


def test_status_line_sources_are_primary_domains() -> None:
    for item in [*RS.rules, *RS.allergens, *RS.gates]:
        if item.tier != "design":
            assert loader.publisher_of(item.source_url) in schema.PRIMARY_DOMAINS


def test_guidelines_md_is_in_sync_and_lists_every_item() -> None:
    text = (ROOT / "docs" / "GUIDELINES.md").read_text(encoding="utf-8")
    assert text == loader.render_guidelines_md(RS)
    for item_id in RS.all_ids:
        assert f"`{item_id}`" in text


def test_unverified_file_has_expected_entries() -> None:
    ids = {u["id"] for u in loader.load_unverified()}
    assert {"unv.myplate", "unv.who_pa_2020_numbers", "unv.fda_pregnancy_avoid_list", "gate.food_drug_other"} <= ids


def test_yaml_files_are_plain_safe_yaml() -> None:
    for path in loader.DATA_DIR.glob("*.yaml"):
        assert isinstance(yaml.safe_load(path.read_text(encoding="utf-8")), dict)


def test_sources_md_exists_and_names_every_source_id() -> None:
    sources = (loader.DATA_DIR / "SOURCES.md").read_text(encoding="utf-8")
    ids = set()
    for item in [*RS.rules, *RS.allergens, *RS.gates]:
        ids.add(item.source_id)
        ids.update(c.source_id for c in item.corroboration)
    for sid in ids:
        assert f"`{sid}`" in sources, sid


@pytest.mark.parametrize("name", ["guideline_rules", "allergen_map", "condition_gates", "unverified"])
def test_header_fields(name: str) -> None:
    raw = yaml.safe_load((loader.DATA_DIR / f"{name}.v1.yaml").read_text(encoding="utf-8"))
    assert raw["version"] == 1 and raw["ruleset"] == name and str(raw["checked_on"]) == "2026-11-28"
