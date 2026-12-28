"""`vitalis export timeline`: reads the existing database only, writes a private file, never creates a database."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from vitalis import cli, paths
from vitalis.db import connection, migrate
from vitalis.services import logs


@pytest.fixture
def xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    return tmp_path


def make_db() -> None:
    conn = connection.connect(paths.db_path(), harden_dir=True)
    migrate.migrate(conn, backups_dir=paths.backups_dir())
    logs.log_mood(conn, 1_800_000_000, "UTC", mood_as_stated="@calm")
    conn.close()


def test_writes_csv_file_with_private_mode(xdg: Path) -> None:
    make_db()
    out = xdg / "out" / "t.csv"
    assert cli.main(["export", "timeline", "--format", "csv", "--out", str(out)]) == 0
    assert (os.stat(out).st_mode & 0o777) == 0o600
    assert "'@calm" in out.read_text()


def test_prints_markdown_to_stdout_without_out(xdg: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_db()
    assert cli.main(["export", "timeline", "--format", "md"]) == 0
    assert "@calm" in capsys.readouterr().out


def test_missing_database_is_an_error_and_is_not_created(xdg: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["export", "timeline", "--format", "csv"]) == 1
    assert "no database" in capsys.readouterr().err.lower()
    assert not paths.db_path().exists()


def test_refuses_to_overwrite_without_flag(xdg: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_db()
    out = xdg / "t.csv"
    out.write_text("old")
    assert cli.main(["export", "timeline", "--format", "csv", "--out", str(out)]) == 1
    assert out.read_text() == "old"
    assert cli.main(["export", "timeline", "--format", "csv", "--out", str(out), "--overwrite"]) == 0
