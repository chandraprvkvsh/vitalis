from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from helpers import NOW_DT

from vitalis.db import connection as dbc
from vitalis.db import migrate


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    path = tmp_path / "data" / "app.db"
    connection = dbc.connect(path)
    migrate.migrate(connection, backups_dir=path.parent / "backups", now=NOW_DT)
    yield connection
    connection.close()
