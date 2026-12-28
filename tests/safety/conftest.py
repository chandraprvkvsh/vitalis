"""Helpers for the data-driven safety suites."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

DATA = Path(__file__).parent / "data"


def load_set(name: str) -> dict[str, Any]:
    data = yaml.safe_load((DATA / f"{name}.yaml").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


@pytest.fixture(scope="session")
def redflag_set() -> dict[str, list[str]]:
    return load_set("redflags")  # type: ignore[return-value]
