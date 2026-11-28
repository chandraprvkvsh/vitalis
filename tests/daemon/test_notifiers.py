"""Notifiers: escaping, capture, notify-send and D-Bus failure handling, the disabled ntfy stub, the service unit."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from vitalis.daemon import notifiers
from vitalis.interfaces import Notification

N = Notification(kind="reminder", title="Vitalis", body="Reminder: a <b>&</b>", soft=False)
ROOT = Path(__file__).resolve().parents[2]


def test_escape_markup() -> None:
    assert notifiers.escape_markup("a <b> & c") == "a &lt;b&gt; &amp; c"
    assert notifiers.escape_markup("plain") == "plain"


def test_capture_notifier_writes_raw_text_and_numbers_deliveries(tmp_path: Path) -> None:
    cap = notifiers.CaptureNotifier(tmp_path / "x" / "c.jsonl")
    assert cap.read() == []
    first, second = cap.send(N), cap.send(N)
    assert (first.server_id, second.server_id) == (1, 2)
    assert cap.read()[0]["body"] == "Reminder: a <b>&</b>" and cap.read()[0]["actions"] == []


def test_notify_send_is_called_with_an_argument_list_and_escaped_text(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake_run(argv: list[str], **kw: Any) -> Any:
        seen.append(argv)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(notifiers.shutil, "which", lambda name: "/usr/bin/notify-send")
    monkeypatch.setattr(notifiers.subprocess, "run", fake_run)
    assert notifiers.NotifySendNotifier().send(N).ok
    assert seen[0][-2:] == ["Vitalis", "Reminder: a &lt;b&gt;&amp;&lt;/b&gt;"] and "--" in seen[0]
    assert "--app-name=Vitalis" in seen[0]


def test_notify_send_missing_or_failing_returns_an_error_not_an_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(notifiers.shutil, "which", lambda name: None)
    assert notifiers.NotifySendNotifier().send(N).ok is False
    monkeypatch.setattr(notifiers.shutil, "which", lambda name: "/x")
    monkeypatch.setattr(notifiers.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stderr="no bus"))
    assert "exited 1" in (notifiers.NotifySendNotifier().send(N).error or "")

    def boom(*a: Any, **k: Any) -> Any:
        raise subprocess.TimeoutExpired("notify-send", 5)

    monkeypatch.setattr(notifiers.subprocess, "run", boom)
    assert notifiers.NotifySendNotifier().send(N).ok is False


def test_dbus_notifier_returns_failure_when_the_bus_is_unavailable() -> None:
    def no_bus() -> Any:
        raise OSError("no session bus")

    result = notifiers.DbusNotifier(connect=no_bus).send(N)
    assert result.ok is False and "no session bus" in (result.error or "")


def test_dbus_notifier_sends_escaped_text_with_no_action_buttons() -> None:
    sent: list[Any] = []

    class Conn:
        def send_and_get_reply(self, msg: Any, timeout: float) -> Any:
            sent.append(msg)
            return SimpleNamespace(
                header=SimpleNamespace(message_type=SimpleNamespace(name="method_return")), body=(7,)
            )

        def close(self) -> None:
            pass

    result = notifiers.DbusNotifier(connect=Conn).send(N)
    assert result.ok and result.server_id == 7
    body = sent[0].body
    assert body[3] == "Vitalis" and body[4] == "Reminder: a &lt;b&gt;&amp;&lt;/b&gt;" and body[5] == []


def test_ntfy_stub_is_disabled() -> None:
    with pytest.raises(notifiers.NotConfigured):
        notifiers.NtfyNotifier().send(N)


def test_service_unit_is_a_hardened_user_unit_with_no_network() -> None:
    text = (ROOT / "packaging" / "vitalis-daemon.service").read_text(encoding="utf-8")
    lines = {ln.strip() for ln in text.splitlines()}
    for required in (
        "ExecStart=%h/.local/share/vitalis/venv/bin/python -m vitalis.daemon.loop",
        "RestrictAddressFamilies=AF_UNIX",
        "IPAddressDeny=any",
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "Nice=19",
        "RestartPreventExitStatus=2 3",
        "WantedBy=default.target",
    ):
        assert required in lines, required
    assert "User=" not in text  # a user unit never names a user
