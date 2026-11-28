"""Fixtures for the services tests: a migrated database, an adult profile, FakeClock, a fake LLM and `Tasks`."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from svc_helpers import Backstop, Env, build_env

from vitalis.db import repo
from vitalis.services import proposals


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = build_env(tmp_path)
    yield e
    # The audit invariant, checked after EVERY test: no model-origin row without an accepted proposal.
    assert repo.llm_rows_without_accepted_proposal(e.conn) == {}
    assert proposals.unconfirmed_llm_rows(e.conn) == 0
    e.conn.close()


@pytest.fixture
def benv(tmp_path: Path) -> Iterator[Env]:
    """The same, with a counting model backstop that flags nothing."""
    e = build_env(tmp_path, backstop=Backstop())
    yield e
    assert repo.llm_rows_without_accepted_proposal(e.conn) == {}
    assert proposals.unconfirmed_llm_rows(e.conn) == 0
    e.conn.close()
