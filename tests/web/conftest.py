"""Fixtures for the web tests: the real app on a tmp SQLite file, FakeClock, the in-process fake LLM, fake search."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from webhelpers import Site, build_site


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    s = build_site(tmp_path)
    try:
        yield s
    finally:
        s.web.close()
        s.db.close()
