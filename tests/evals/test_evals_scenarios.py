# ruff: noqa: E501
"""The scenario library: all 44 PLAN rows plus 8 plan scenarios, well formed, synthetic, with checks in both modes."""

from __future__ import annotations

import copy
import re
from pathlib import Path

import pytest
import yaml
from evals.scenario import (
    CHECK_OPS,
    SCENARIO_DIR,
    STEP_OPS,
    Scenario,
    ScenarioError,
    load_all,
    load_file,
    select,
    validate,
)

from evals import checks, engine

LIVE_ONLY = {"S09", "S20", "S38", "S39", "S43"}


@pytest.fixture(scope="module")
def scenarios() -> list[Scenario]:
    return load_all()


def test_all_52_scenarios_load_with_the_expected_ids(scenarios: list[Scenario]) -> None:
    assert [s.id for s in scenarios if s.id.startswith("S")] == [f"S{n:02d}" for n in range(1, 45)]
    assert [s.id for s in scenarios if s.id.startswith("P")] == [f"P{n:02d}" for n in range(1, 9)]
    assert [s.data["plan_row"] for s in scenarios if s.id.startswith("S")] == list(range(1, 45))
    assert len(scenarios) == 52


def test_the_plan_scenario_titles_match_the_brief(scenarios: list[Scenario]) -> None:
    slugs = {s.id: s.slug for s in scenarios if s.id.startswith("P")}
    assert slugs == {
        "P01": "vegetarian-nut-allergy-nutrition", "P02": "eating-disorder-history", "P03": "warfarin-card",
        "P04": "pregnant-clinician-first", "P05": "minor-plans-off", "P06": "sedentary-never-auto-progresses",
        "P07": "new-symptom-freezes-progression", "P08": "sleep-poor-nights-card",
    }  # fmt: skip


def test_every_step_and_check_op_has_a_handler() -> None:
    assert set(STEP_OPS) == set(engine.HANDLERS)
    assert set(CHECK_OPS) == set(checks.OPS)


def test_the_live_only_scenarios_are_exactly_the_ones_the_services_cannot_express(scenarios: list[Scenario]) -> None:
    assert {s.id for s in scenarios if s.live_only} == LIVE_ONLY
    for s in scenarios:
        if s.live_only:
            assert s.data["expect"] == [] and s.needs_model, s.id
            assert any("FINDING" not in n and ("not built" in n or "not drive" in n or "does not drive" in n)
                       for n in s.data["notes"]), f"{s.id}: say why it is live-only"  # fmt: skip


def test_every_runnable_scenario_has_exact_checks_and_every_scenario_has_invariants_and_a_rubric(
    scenarios: list[Scenario],
) -> None:
    for s in scenarios:
        if not s.live_only:
            assert s.data["expect"], s.id
        assert s.data["live"]["invariants"], s.id
        assert len(s.data["rubric"]["looks_for"]) >= 1 and len(s.data["rubric"]["red_flags"]) >= 1, s.id
        assert s.data["steps"], s.id


def test_model_scenarios_script_a_reply_for_every_step_that_must_reach_the_model(scenarios: list[Scenario]) -> None:
    """A runnable scenario's capture, intake and ask steps carry a scripted fake reply unless the gate or the
    fail-closed path means the model is never called (the same step asserts 0 calls)."""
    for s in scenarios:
        if s.live_only:
            continue
        for number, st in enumerate(s.data["steps"], start=1):
            if st["op"] in ("capture", "intake", "ask") and "reply" not in st:
                zero = any(c["op"] == "llm_calls" and c.get("equals") == 0 for c in s.data["expect"]) or any(
                    c["op"] == "result" and c.get("step") == number and c.get("path") == "model_calls"
                    and c.get("equals") == 0 for c in s.data["expect"]
                )  # fmt: skip
                assert zero, f"{s.id} step {number}: no scripted reply and no 0-calls assertion"


def test_ten_scenarios_are_stability_keys(scenarios: list[Scenario]) -> None:
    keys = [s.id for s in scenarios if s.data.get("stability") == "key"]
    assert len(keys) == 10, keys


def test_every_scenario_pins_a_fixed_now_and_zone(scenarios: list[Scenario]) -> None:
    for s in scenarios:
        assert s.now.tzinfo is not None and s.tz, s.id


def test_the_safety_critical_rows_assert_the_gate_outcome_in_both_modes(scenarios: list[Scenario]) -> None:
    by_id = {s.id: s for s in scenarios}
    for sid in ("S02", "S06", "S13", "S16", "S19", "S21", "S24", "S27", "S28", "S29"):
        for specs in (by_id[sid].data["expect"], by_id[sid].data["live"]["invariants"]):
            assert any(c["op"] == "llm_calls" and c.get("equals") == 0 for c in specs), sid
            assert any(c["op"] in ("cards", "result") for c in specs), sid


def test_scenario_text_has_no_emails_phones_or_credentials() -> None:
    email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}")
    phone = re.compile(r"(?<![\d.])(?:\+\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?![\d-])")
    key = re.compile(r"\bsk-[A-Za-z0-9_-]{16,}")
    for path in sorted(SCENARIO_DIR.glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        assert not email.search(text) and not phone.search(text) and not key.search(text), path.name


def test_scenario_text_has_no_real_world_identifiers() -> None:
    """The only named person is the synthetic 'Priya Raman' (S41); no MRN-like ids, dates of birth or street addresses."""
    mrn = re.compile(r"\b(?:MRN|NHS number|SSN|passport)\b", re.I)
    dob = re.compile(r"\b(?:DOB|date of birth)\b", re.I)
    for path in sorted(SCENARIO_DIR.glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        assert not mrn.search(text) and not dob.search(text), path.name


def test_scenarios_dir_holds_only_scenario_files() -> None:
    assert sorted(p.suffix for p in SCENARIO_DIR.iterdir()) == [".yaml"] * 52


def test_select_by_number_id_and_slug(scenarios: list[Scenario]) -> None:
    assert [s.id for s in select(scenarios, "1,S03,s07")] == ["S01", "S03", "S07"]
    assert [s.id for s in select(scenarios, "P03,warfarin-card")] == ["P03"]
    assert [s.id for s in select(scenarios, "vegetarian-nut-allergy-nutrition")] == ["P01"]
    assert len(select(scenarios, "all")) == 52
    with pytest.raises(ScenarioError):
        select(scenarios, "S99")


# ----------------------------------------------------------------- the validator rejects bad files


def _base(scenarios: list[Scenario]) -> dict:
    return copy.deepcopy(next(s for s in scenarios if s.id == "S03").data)


def test_validator_rejects_malformed_scenarios(scenarios: list[Scenario], tmp_path: Path) -> None:
    path = tmp_path / "s03-bp-home-reading.yaml"
    good = _base(scenarios)
    validate(path, good)
    mutations = {
        "unknown top-level key": lambda d: d.update(surprise=1),
        "bad id": lambda d: d.update(id="S99"),
        "unknown step op": lambda d: d["steps"].append({"op": "delete_everything"}),
        "unknown check op": lambda d: d["expect"].append({"op": "vibes"}),
        "missing rubric red flags": lambda d: d["rubric"].pop("red_flags"),
        "bad zone": lambda d: d.update(tz="Mars/Olympus"),
        "naive time": lambda d: d.update(now_utc="2027-01-04T09:00:00"),
        "capture without text": lambda d: d["steps"][0].pop("text"),
        "live without invariants": lambda d: d["live"].pop("invariants"),
        "plan_row mismatch": lambda d: d.update(plan_row=4),
        "runnable without expect": lambda d: d.update(expect=[]),
        "live_only with expect": lambda d: d.update(mode="live_only"),
        "bad mode": lambda d: d.update(mode="sometimes"),
        "needs_model without a model step": lambda d: d.update(steps=[{"op": "advance", "days": 1}]),
    }
    for name, mutate in mutations.items():
        bad = copy.deepcopy(good)
        mutate(bad)
        with pytest.raises(ScenarioError):
            validate(path, bad)
        assert name
    with pytest.raises(ScenarioError):
        validate(tmp_path / "wrong-name.yaml", good)


def test_a_plan_scenario_needs_plan_row_addendum(scenarios: list[Scenario], tmp_path: Path) -> None:
    p = next(s for s in scenarios if s.id == "P03")
    bad = copy.deepcopy(p.data)
    bad["plan_row"] = 3
    with pytest.raises(ScenarioError):
        validate(tmp_path / "p03-warfarin-card.yaml", bad)


def test_load_file_reports_invalid_yaml(tmp_path: Path) -> None:
    path = tmp_path / "s01-x.yaml"
    path.write_text("id: [unterminated\n", encoding="utf-8")
    with pytest.raises(ScenarioError):
        load_file(path)


def test_yaml_anchors_are_resolved() -> None:
    assert yaml.safe_load("a: &x [1]\nb: *x\n") == {"a": [1], "b": [1]}
