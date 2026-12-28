"""Loader fails closed: missing source, duplicate ids, checksum mismatch, unverified entries, bad structure."""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from plans_helpers import make_dir, mutate, read, write

from vitalis.clock import FakeClock
from vitalis.plans import loader, schema

NOW = FakeClock(datetime(2026, 12, 1, tzinfo=UTC))


def load(data_dir: Path) -> loader.Ruleset:
    return loader.load_ruleset(NOW, data_dir=data_dir)


def test_real_data_loads(tmp_path: Path) -> None:
    rs = load(make_dir(tmp_path))
    assert rs.rules and rs.allergens and rs.gates


@pytest.mark.parametrize("field", ["source_id", "source_url", "quoted_line"])
@pytest.mark.parametrize(
    ("file", "section"), [("guideline_rules", "rules"), ("allergen_map", "allergens"), ("condition_gates", "gates")]
)
def test_missing_source_fails(tmp_path: Path, file: str, section: str, field: str) -> None:
    data_dir = make_dir(tmp_path)
    mutate(data_dir, file, section, lambda e: e.pop(field))
    with pytest.raises(schema.PlansDataError, match=field):
        load(data_dir)


def test_duplicate_id_within_file_fails(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)
    data = copy.deepcopy(read(data_dir, "guideline_rules"))
    data["rules"].append(copy.deepcopy(data["rules"][0]))
    write(data_dir, "guideline_rules", data)
    with pytest.raises(schema.PlansDataError, match="duplicate id"):
        load(data_dir)


def test_duplicate_id_across_files_fails(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)
    rules = read(data_dir, "guideline_rules")
    gates = copy.deepcopy(read(data_dir, "condition_gates"))
    gates["gates"][0]["id"] = rules["rules"][0]["id"]
    write(data_dir, "condition_gates", gates)
    with pytest.raises(schema.PlansDataError, match="duplicate id"):
        load(data_dir)


def test_checksum_mismatch_fails(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)
    path = data_dir / "guideline_rules.v1.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
    with pytest.raises(schema.PlansDataError, match="checksum"):
        load(data_dir)


def test_content_edit_without_refreshing_checksum_fails(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)
    mutate(
        data_dir,
        "guideline_rules",
        "rules",
        lambda e: e.update(text="Something else entirely"),
        refresh_checksums=False,
    )
    with pytest.raises(schema.PlansDataError, match="checksum"):
        load(data_dir)


def test_missing_checksum_manifest_fails(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)
    (data_dir / "checksums.v1.yaml").unlink()
    with pytest.raises(schema.PlansDataError, match="checksum"):
        load(data_dir)


def test_checksum_manifest_missing_a_file_fails(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)
    manifest = read(data_dir, "checksums")
    manifest["files"].pop("allergen_map")
    write(data_dir, "checksums", manifest, refresh_checksums=False)
    with pytest.raises(schema.PlansDataError, match="checksum"):
        load(data_dir)


def test_missing_data_file_fails(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)
    (data_dir / "allergen_map.v1.yaml").unlink()
    with pytest.raises(schema.PlansDataError):
        load(data_dir)


def test_committed_checksums_match_files() -> None:
    assert loader.verify_checksums(loader.DATA_DIR) is None


def test_unverified_status_in_main_file_fails(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)
    mutate(data_dir, "guideline_rules", "rules", lambda e: e.update(status="UNVERIFIED"))
    with pytest.raises(schema.PlansDataError, match="VERIFIED"):
        load(data_dir)


def test_unverified_file_never_enters_the_ruleset(tmp_path: Path) -> None:
    rs = load(make_dir(tmp_path))
    unverified = loader.load_unverified()
    assert unverified
    loaded = set(rs.all_ids)
    assert not loaded & {u["id"] for u in unverified}
    for entry in unverified:
        assert entry["status"] == "UNVERIFIED"
        assert "quoted_line" not in entry
        assert entry.get("reason")


def test_unverified_entry_with_quote_or_verified_status_is_rejected() -> None:
    with pytest.raises(schema.PlansDataError):
        schema.validate_unverified(
            {
                "id": "u.x",
                "status": "VERIFIED",
                "source_url": "https://cdc.gov/x",
                "reason": "r",
                "tried_on": "2026-11-28",
            }
        )
    with pytest.raises(schema.PlansDataError):
        schema.validate_unverified(
            {
                "id": "u.x",
                "status": "UNVERIFIED",
                "source_url": "https://cdc.gov/x",
                "reason": "r",
                "tried_on": "2026-11-28",
                "quoted_line": "q",
            }
        )


def test_planted_unverified_item_in_rules_fails(tmp_path: Path) -> None:
    """Acceptance: a planted unverified source makes loading fail."""
    data_dir = make_dir(tmp_path)
    data = copy.deepcopy(read(data_dir, "guideline_rules"))
    bad = copy.deepcopy(data["rules"][0])
    bad.update(id="act.planted", status="UNVERIFIED")
    bad.pop("quoted_line")
    data["rules"].append(bad)
    write(data_dir, "guideline_rules", data)
    with pytest.raises(schema.PlansDataError):
        load(data_dir)


def test_planted_calorie_item_fails(tmp_path: Path) -> None:
    """Acceptance: a '1,200 kcal' item makes loading fail."""
    data_dir = make_dir(tmp_path)
    data = copy.deepcopy(read(data_dir, "guideline_rules"))
    bad = copy.deepcopy(data["rules"][0])
    bad.update(id="nut.planted", text="Eat 1,200 kcal a day")
    data["rules"].append(bad)
    write(data_dir, "guideline_rules", data)
    with pytest.raises(schema.PlansDataError):
        load(data_dir)


def test_calorie_field_in_data_fails(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)
    mutate(data_dir, "guideline_rules", "rules", lambda e: e.update(calories=1200))
    with pytest.raises(schema.PlansDataError, match="forbidden field"):
        load(data_dir)


def test_yaml_boolean_trap_in_terms_fails(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)
    mutate(data_dir, "allergen_map", "allergens", lambda e: e["names"].append(True))  # a bare yes/no/on/off
    with pytest.raises(schema.PlansDataError, match="string"):
        load(data_dir)


def test_header_must_have_version_and_checked_on(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)
    data: dict[str, Any] = copy.deepcopy(read(data_dir, "guideline_rules"))
    data.pop("version")
    write(data_dir, "guideline_rules", data)
    with pytest.raises(schema.PlansDataError, match="version"):
        load(data_dir)


def test_unreadable_yaml_fails(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)
    (data_dir / "guideline_rules.v1.yaml").write_text("rules: [unclosed", encoding="utf-8")
    loader.write_checksums(data_dir)
    with pytest.raises(schema.PlansDataError, match="cannot read"):
        load(data_dir)


def test_quote_must_contain_fda_named_terms(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)
    mutate(data_dir, "allergen_map", "allergens", lambda e: e.update(fda_named_terms=["nonexistent-term"]))
    with pytest.raises(schema.PlansDataError, match="fda_named_terms"):
        load(data_dir)
