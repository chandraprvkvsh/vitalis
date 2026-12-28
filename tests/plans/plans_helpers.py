"""Helpers for the plans data tests: temp copies of the real data directory and minimal valid records."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any

import yaml

from vitalis.plans import loader

REAL_DIR = loader.DATA_DIR
FILES = ("guideline_rules", "allergen_map", "condition_gates")


def make_dir(tmp_path: Path) -> Path:
    """Copy the real data files into tmp_path/data (checksums included, so the copy loads cleanly)."""
    dest = tmp_path / "data"
    dest.mkdir()
    for path in REAL_DIR.glob("*.yaml"):
        shutil.copy(path, dest / path.name)
    return dest


def read(data_dir: Path, name: str) -> dict[str, Any]:
    raw = yaml.safe_load((data_dir / f"{name}.v1.yaml").read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return raw


def write(data_dir: Path, name: str, data: dict[str, Any], *, refresh_checksums: bool = True) -> None:
    (data_dir / f"{name}.v1.yaml").write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    if refresh_checksums:
        loader.write_checksums(data_dir)


def mutate(data_dir: Path, name: str, section: str, fn: Any, *, refresh_checksums: bool = True) -> None:
    """Apply fn(first_entry_dict) to the first entry of `section` in a data file and save it."""
    data = copy.deepcopy(read(data_dir, name))
    fn(data[section][0])
    write(data_dir, name, data, refresh_checksums=refresh_checksums)


def good_rule() -> dict[str, Any]:
    return {
        "id": "act.test.item",
        "area": "activity",
        "kind": "action",
        "text": "Some movement on most days",
        "source_id": "pag2.exec",
        "source_url": "https://odphp.health.gov/sites/default/files/2019-10/PAG_ExecutiveSummary.pdf",
        "quoted_line": "Some physical activity is better than none.",
        "checked_on": "2026-11-28",
        "review_due": "2027-11-28",
        "tier": 1,
        "status": "VERIFIED",
    }
