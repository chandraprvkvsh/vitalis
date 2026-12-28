"""`vitalis notify`: explicit, idempotent, and a dry run changes nothing. systemctl is always faked here."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from vitalis import notify_cli


class FakeSystemctl:
    def __init__(self, code: int = 0) -> None:
        self.calls: list[list[str]] = []
        self.code = code

    def __call__(self, argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), self.code, stdout="active\n", stderr="")


@pytest.fixture
def xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    return tmp_path


def test_dry_run_prints_the_unit_and_changes_nothing(xdg: Path, capsys: pytest.CaptureFixture[str]) -> None:
    runner = FakeSystemctl()
    assert notify_cli.main(["install", "--dry-run"], runner) == 0
    out = capsys.readouterr().out
    assert "dry run" in out and "ExecStart=" in out and "systemctl --user enable --now" in out
    assert runner.calls == [] and not (xdg / "cfg").exists() and not (xdg / "data").exists()


def test_uninstall_dry_run_and_status_dry_run_touch_nothing(xdg: Path) -> None:
    runner = FakeSystemctl()
    assert notify_cli.main(["uninstall", "--dry-run"], runner) == 0
    assert notify_cli.main(["status", "--dry-run"], runner) == 0
    assert runner.calls == []


def test_install_writes_the_unit_and_enables_it_once(xdg: Path) -> None:
    runner = FakeSystemctl()
    assert notify_cli.main(["install"], runner) == 0
    unit = xdg / "cfg" / "systemd" / "user" / notify_cli.UNIT_NAME
    assert unit.is_file()
    assert runner.calls == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "--now", notify_cli.UNIT_NAME],
    ]
    first = unit.read_text()
    assert notify_cli.main(["install"], runner) == 0  # idempotent: same file, same commands
    assert unit.read_text() == first


def test_unit_is_a_hardened_user_unit_with_no_network(xdg: Path) -> None:
    text = notify_cli.render_unit("/opt/venv/bin/python")
    assert "ExecStart=/opt/venv/bin/python -m vitalis.daemon.loop" in text
    for line in ("NoNewPrivileges=yes", "IPAddressDeny=any", "RestrictAddressFamilies=AF_UNIX", "ProtectSystem=strict"):
        assert line in text
    assert "WantedBy=default.target" in text and "WantedBy=multi-user" not in text
    assert f"ReadWritePaths={xdg / 'data' / 'vitalis'}" in text


def test_uninstall_removes_only_the_unit_and_keeps_data(xdg: Path) -> None:
    runner = FakeSystemctl()
    notify_cli.main(["install"], runner)
    data = xdg / "data" / "vitalis"
    (data / "app.db").write_text("keep me")
    assert notify_cli.main(["uninstall"], runner) == 0
    assert not (xdg / "cfg" / "systemd" / "user" / notify_cli.UNIT_NAME).exists()
    assert (data / "app.db").read_text() == "keep me"
    assert notify_cli.main(["uninstall"], runner) == 0  # nothing there: still fine


def test_a_failing_systemctl_is_reported_not_hidden(xdg: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert notify_cli.main(["install"], FakeSystemctl(code=1)) == 1
    assert "failed" in capsys.readouterr().out


def test_status_reports_state_without_changing_anything(xdg: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert notify_cli.main(["status"], FakeSystemctl()) == 0
    out = capsys.readouterr().out
    assert "not installed" in out and "is-active" in out and "desktop notifications" in out
    assert not (xdg / "cfg").exists()


def test_the_top_level_command_routes_to_notify(xdg: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from vitalis.cli import main

    assert main(["notify", "install", "--dry-run"]) == 0
    assert "dry run" in capsys.readouterr().out
