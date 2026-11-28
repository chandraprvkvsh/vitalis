"""Loader and validator for the versioned rule files in `safety/data/`.

Every entry in a data file (rule, list, category, resource) must carry `id`, `version`,
`source_url` and `checked_on`. A file that breaks that contract fails to load.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

DATA_DIR = Path(__file__).parent / "data"
REQUIRED_KEYS = ("id", "version", "source_url", "checked_on")
SECTIONS = ("rules", "lists", "categories", "resources")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class DataError(Exception):
    """A rule file is missing or breaks the provenance contract."""


def validate(name: str, data: Any) -> dict[str, Any]:
    if not isinstance(data, dict) or "version" not in data or "checked_on" not in data:
        raise DataError(f"{name}: needs top-level version and checked_on")
    seen: set[str] = set()
    for section in SECTIONS:
        for entry in data.get(section, []):
            missing = [key for key in REQUIRED_KEYS if not entry.get(key)]
            if missing:
                raise DataError(f"{name}: entry {entry.get('id', '?')} lacks {', '.join(missing)}")
            if not _DATE.match(str(entry["checked_on"])):
                raise DataError(f"{name}: entry {entry['id']} has a bad checked_on")
            if not all(isinstance(word, str) for word in entry.get("words", [])):
                raise DataError(f"{name}: entry {entry['id']} has a non-string word (quote yes/no/on/off)")
            if entry["id"] in seen:
                raise DataError(f"{name}: duplicate id {entry['id']}")
            seen.add(entry["id"])
    return data


def load(name: str) -> dict[str, Any]:
    """Load `<name>.v1.yaml` from the data directory."""
    path = DATA_DIR / f"{name}.v1.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise DataError(f"{name}: cannot read rule file ({type(exc).__name__})") from exc
    return validate(name, raw)


def word_lists(data: dict[str, Any]) -> dict[str, tuple[str, ...]]:
    """Map list name (the id after the last dot) to its words."""
    return {entry["id"].rsplit(".", 1)[-1]: tuple(entry["words"]) for entry in data.get("lists", [])}
