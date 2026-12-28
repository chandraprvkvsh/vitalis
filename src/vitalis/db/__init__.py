"""Storage: SQLite WAL, versioned migrations, a small repo layer (see docs/STORAGE.md)."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from vitalis import paths
from vitalis.db import connection, migrate

__all__ = ["connection", "migrate", "open_database"]


def open_database(
    path: str | Path | None = None, *, backups_dir: Path | None = None, now: datetime | None = None
) -> sqlite3.Connection:
    """Connect and bring the schema up to date. Raises `SchemaTooNewError` for a database from newer code.

    With no `path` the app database in the XDG data directory is used (directory hardened to 0700).
    """
    if path is None:
        conn = connection.connect_default()
        backups = backups_dir if backups_dir is not None else paths.backups_dir()
    else:
        conn = connection.connect(path)
        backups = backups_dir if backups_dir is not None else Path(path).parent / "backups"
    try:
        migrate.migrate(conn, backups_dir=backups, now=now)
    except BaseException:
        conn.close()
        raise
    return conn
