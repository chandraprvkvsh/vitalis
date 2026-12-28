from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from vitalis.db import connection as dbc
from vitalis.db import migrate

NOW = datetime(2027, 1, 2, 3, 4, 5, tzinfo=UTC)


def make_dir(tmp_path: Path, files: dict[str, str]) -> Path:
    directory = tmp_path / "migs"
    directory.mkdir()
    for name, sql in files.items():
        (directory / name).write_text(sql, encoding="utf-8")
    return directory


def test_applies_to_empty_database_and_sets_version(tmp_path: Path) -> None:
    conn = dbc.connect(tmp_path / "app.db")
    assert migrate.current_version(conn) == 0
    result = migrate.migrate(conn, backups_dir=tmp_path / "bk", now=NOW)
    assert result.applied == (1, 2, 3)
    assert result.backup is None
    assert migrate.current_version(conn) == migrate.latest_version() >= 1
    conn.close()


def test_idempotent(tmp_path: Path) -> None:
    conn = dbc.connect(tmp_path / "app.db")
    migrate.migrate(conn, backups_dir=tmp_path / "bk", now=NOW)
    again = migrate.migrate(conn, backups_dir=tmp_path / "bk", now=NOW)
    assert again.applied == ()
    assert again.backup is None
    conn.close()


def test_backup_before_migrating_a_populated_database(tmp_path: Path) -> None:
    conn = dbc.connect(tmp_path / "app.db")
    conn.execute("CREATE TABLE legacy(v INTEGER)")
    conn.execute("INSERT INTO legacy VALUES (42)")
    result = migrate.migrate(conn, backups_dir=tmp_path / "bk", now=NOW)
    assert result.backup is not None
    assert result.backup.name == "app-0-20270102T030405Z.db"
    assert (result.backup.stat().st_mode & 0o777) == 0o600
    assert (result.backup.parent.stat().st_mode & 0o777) == 0o700
    copy = sqlite3.connect(result.backup)
    assert copy.execute("SELECT v FROM legacy").fetchone()[0] == 42
    copy.close()
    conn.close()


def test_database_newer_than_code_is_refused_and_untouched(tmp_path: Path) -> None:
    path = tmp_path / "app.db"
    conn = dbc.connect(path)
    migrate.migrate(conn, backups_dir=tmp_path / "bk", now=NOW)
    newest = migrate.latest_version()
    conn.execute(f"PRAGMA user_version={newest + 1}")
    with pytest.raises(migrate.SchemaTooNewError):
        migrate.migrate(conn, backups_dir=tmp_path / "bk", now=NOW)
    with pytest.raises(migrate.SchemaTooNewError):
        migrate.assert_schema_supported(conn)
    assert migrate.current_version(conn) == newest + 1
    assert not (tmp_path / "bk").exists()  # no backup either: nothing was done
    conn.close()


def test_open_database_refuses_a_newer_schema(tmp_path: Path) -> None:
    from vitalis.db import open_database

    path = tmp_path / "app.db"
    conn = open_database(path, backups_dir=tmp_path / "bk")
    conn.execute(f"PRAGMA user_version={migrate.latest_version() + 5}")
    conn.close()
    with pytest.raises(migrate.SchemaTooNewError):
        open_database(path, backups_dir=tmp_path / "bk")


def test_failed_migration_rolls_back_and_keeps_version(tmp_path: Path) -> None:
    directory = make_dir(
        tmp_path,
        {
            "0001_a.sql": "CREATE TABLE a(v INTEGER);",
            "0002_b.sql": "CREATE TABLE b(v INTEGER); INSERT INTO nope VALUES (1);",
        },
    )
    conn = dbc.connect(tmp_path / "app.db")
    with pytest.raises(migrate.MigrationError):
        migrate.migrate(conn, backups_dir=tmp_path / "bk", now=NOW, migrations_dir=directory)
    assert migrate.current_version(conn) == 1
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "a" in names
    assert "b" not in names
    conn.close()


def test_gap_and_duplicate_are_rejected(tmp_path: Path) -> None:
    gap = make_dir(tmp_path, {"0001_a.sql": "SELECT 1;", "0003_c.sql": "SELECT 1;"})
    with pytest.raises(migrate.MigrationError, match="gap"):
        migrate.discover(gap)
    dup_dir = tmp_path / "dup"
    dup_dir.mkdir()
    (dup_dir / "0001_a.sql").write_text("SELECT 1;")
    (dup_dir / "0001_b.sql").write_text("SELECT 1;")
    with pytest.raises(migrate.MigrationError, match="duplicate"):
        migrate.discover(dup_dir)


def test_trigger_bodies_are_not_split() -> None:
    sql = "CREATE TABLE t(v);\nCREATE TRIGGER x BEFORE INSERT ON t\nBEGIN SELECT 1; SELECT 2; END;\n"
    assert len(migrate.split_statements(sql)) == 2


def test_packaged_migrations_have_no_gaps() -> None:
    found = migrate.discover()
    assert [m.version for m in found] == list(range(1, len(found) + 1))
