"""SQLite connections with the pragmas every process must use (docs/STORAGE.md).

The database holds health information, so file modes are part of the contract: the database file (and its WAL and
shared-memory files) is 0600 and a directory we create for it is 0700. A symlinked database path is refused.
"""

from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from vitalis import paths

__all__ = ["BUSY_TIMEOUT_MS", "UnsafeDatabasePathError", "connect", "connect_default", "harden_files", "write_tx"]

BUSY_TIMEOUT_MS = 5000
_SIDE_FILES = ("-wal", "-shm", "-journal")


class UnsafeDatabasePathError(RuntimeError):
    """The database path is a symlink or not a regular file."""


def harden_files(path: str | Path) -> None:
    """Make the database file and any WAL, shm and journal files 0600 (never follows symlinks)."""
    base = str(path)
    for candidate in (base, *(base + suffix for suffix in _SIDE_FILES)):
        try:
            info = os.lstat(candidate)
        except FileNotFoundError:
            continue
        if stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) != 0o600:
            os.chmod(candidate, 0o600)


def _prepare(file: Path, *, harden_dir: bool) -> None:
    parent = file.parent
    created = not parent.exists()
    if created:
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if created or harden_dir:
        os.chmod(parent, 0o700)  # only for a directory we made, or the app's own data directory
    try:
        info = os.lstat(file)
    except FileNotFoundError:
        fd = os.open(file, os.O_CREAT | os.O_WRONLY | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        return
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise UnsafeDatabasePathError(f"{file} is not a regular file (symlinks are refused)")


def connect(path: str | Path, *, harden_dir: bool = False) -> sqlite3.Connection:
    """Open a connection configured for sharing between the web process and the daemon.

    - WAL, foreign keys on, busy_timeout 5000 ms, synchronous FULL, secure_delete on, on every connection.
    - Autocommit mode (`isolation_level=None`): transactions are explicit, see `write_tx`.
    - Rows are `sqlite3.Row`. One connection per thread (the default `check_same_thread`).
    - The file is created 0600; a parent directory we create is 0700. An existing parent is only tightened when
      `harden_dir` is true (the app's own data directory), never otherwise.
    """
    target = str(path)
    if target != ":memory:":
        _prepare(Path(target), harden_dir=harden_dir)
    conn = sqlite3.connect(target, isolation_level=None, timeout=BUSY_TIMEOUT_MS / 1000)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=FULL")  # a power cut keeps every commit
    conn.execute("PRAGMA secure_delete=ON")
    if target != ":memory:":
        harden_files(target)
    return conn


def connect_default() -> sqlite3.Connection:
    """Connect to `paths.db_path()` (XDG data directory) and tighten that directory to 0700."""
    return connect(paths.db_path(), harden_dir=True)


@contextmanager
def write_tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """A write transaction that takes the write lock up front (`BEGIN IMMEDIATE`).

    Commits on success, rolls back on any exception. Not re-entrant. Keep it short.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
