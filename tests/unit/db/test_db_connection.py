# ruff: noqa: S103
"""Connection pragmas and file modes."""

from __future__ import annotations

import os
import sqlite3
import stat
from pathlib import Path

import pytest

from vitalis import paths
from vitalis.db import connection as dbc


def mode(path: Path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_pragmas(db_path: Path) -> None:
    conn = dbc.connect(db_path)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == dbc.BUSY_TIMEOUT_MS
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    assert conn.execute("PRAGMA secure_delete").fetchone()[0] == 1
    conn.close()


def test_new_file_is_0600_and_new_dir_0700(db_path: Path) -> None:
    conn = dbc.connect(db_path)
    conn.execute("CREATE TABLE t(v)")
    conn.execute("INSERT INTO t VALUES (1)")
    assert mode(db_path) == 0o600
    assert mode(db_path.parent) == 0o700
    for suffix in ("-wal", "-shm"):
        side = Path(str(db_path) + suffix)
        if side.exists():
            assert mode(side) == 0o600
    conn.close()


def test_umask_cannot_loosen_the_file(db_path: Path) -> None:
    old = os.umask(0o000)
    try:
        conn = dbc.connect(db_path)
        conn.close()
    finally:
        os.umask(old)
    assert mode(db_path) == 0o600
    assert mode(db_path.parent) == 0o700


def test_existing_loose_database_file_is_tightened(db_path: Path) -> None:
    dbc.connect(db_path).close()
    os.chmod(db_path, 0o644)
    dbc.connect(db_path).close()
    assert mode(db_path) == 0o600


def test_existing_parent_is_left_alone_by_connect(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o755)
    os.chmod(shared, 0o755)
    dbc.connect(shared / "app.db").close()
    assert mode(shared) == 0o755  # never chmod a directory we did not create


def test_open_default_uses_xdg_path_and_hardens_directory(tmp_path: Path) -> None:
    target = paths.db_path()
    target.parent.mkdir(parents=True, mode=0o755)
    os.chmod(target.parent, 0o755)
    conn = dbc.connect_default()
    conn.close()
    assert target.exists()
    assert mode(target.parent) == 0o700
    assert mode(target) == 0o600


def test_symlinked_database_is_refused(tmp_path: Path) -> None:
    real = tmp_path / "real.db"
    real.touch()
    link = tmp_path / "link.db"
    link.symlink_to(real)
    with pytest.raises(dbc.UnsafeDatabasePathError):
        dbc.connect(link)


def test_write_tx_commits_and_rolls_back(db_path: Path) -> None:
    conn = dbc.connect(db_path)
    conn.execute("CREATE TABLE t(v INTEGER)")
    with dbc.write_tx(conn):
        conn.execute("INSERT INTO t VALUES (1)")
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 1
    with pytest.raises(RuntimeError), dbc.write_tx(conn):
        conn.execute("INSERT INTO t VALUES (2)")
        raise RuntimeError("boom")
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 1
    assert not conn.in_transaction
    conn.close()


def test_write_tx_takes_the_write_lock_up_front(db_path: Path) -> None:
    first = dbc.connect(db_path)
    first.execute("CREATE TABLE t(v)")
    second = sqlite3.connect(db_path, timeout=0.05, isolation_level=None)
    with dbc.write_tx(first), pytest.raises(sqlite3.OperationalError):
        second.execute("BEGIN IMMEDIATE")
    second.execute("BEGIN IMMEDIATE")
    second.execute("ROLLBACK")
    second.close()
    first.close()


def test_memory_database_works() -> None:
    conn = dbc.connect(":memory:")
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.close()
