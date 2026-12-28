"""Fixtures for the storage tests: a migrated database in a temporary directory."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from dbtestlib import NOW_DT

from vitalis.db import connection as dbc
from vitalis.db import migrate


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "app.db"


@pytest.fixture
def conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    connection = dbc.connect(db_path)
    migrate.migrate(connection, backups_dir=db_path.parent / "backups", now=NOW_DT)
    yield connection
    connection.close()
