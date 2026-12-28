"""Voice test fixtures: the real web app on a tmp database with a fake LLM, plus a fake transcriber per test.

Pattern adapted from Momentum's tests/voice/conftest.py (see REUSE.md).
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1] / "web"))  # reuse the web tests' helpers

from webhelpers import Site, build_site


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    s = build_site(tmp_path)
    try:
        yield s
    finally:
        s.web.close()
        s.db.close()
