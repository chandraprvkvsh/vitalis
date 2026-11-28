"""Notifier implementations (PLAN section 5.2). Adapted from Momentum `daemon/notifiers.py` (REUSE.md).

- `DbusNotifier`        org.freedesktop.Notifications.Notify over the session bus (jeepney). No action buttons: a
                        reminder is acknowledged in the app, so nothing on the lock screen can change a record.
- `NotifySendNotifier`  fallback: `notify-send` with an argument list (no shell).
- `CaptureNotifier`     appends JSONL (tests and desktop checks).
- `NtfyNotifier`        disabled stub; raises NotConfigured. Nothing leaves this machine.

Titles and bodies are escaped for the desktop's notification markup before they are sent, so a label with `<` or `&`
in it shows as typed. Notifiers never raise for delivery problems; they return `DeliveryResult(ok=False, error=...)`.
Only the ntfy stub raises, by design, and the tick treats any exception as a failed delivery.
"""

from __future__ import annotations

import importlib
import json
import logging
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from vitalis.interfaces import DeliveryResult, Notification

__all__ = [
    "APP_NAME",
    "CaptureNotifier",
    "DbusNotifier",
    "NotConfigured",
    "NotifySendNotifier",
    "NtfyNotifier",
    "escape_markup",
]

log = logging.getLogger(__name__)

APP_NAME = "Vitalis"
_BUS_NAME = "org.freedesktop.Notifications"
_BUS_PATH = "/org/freedesktop/Notifications"
_CALL_TIMEOUT_S = 5.0


class NotConfigured(RuntimeError):
    """The notifier is disabled or missing its configuration."""


def escape_markup(text: str) -> str:
    """Escape the characters a notification server may read as markup."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class CaptureNotifier:
    """Appends one JSON object per notification to a file. Used by tests and the desktop check."""

    channel = "capture"

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._count = 0

    def send(self, notification: Notification) -> DeliveryResult:
        record = {
            "kind": notification.kind,
            "title": notification.title,
            "body": notification.body,
            "soft": notification.soft,
            "instance_id": notification.instance_id,
            "actions": list(notification.actions),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._count += 1
        return DeliveryResult(ok=True, server_id=self._count)

    def read(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]


class NtfyNotifier:
    """Placeholder for an opt-in ntfy channel. Disabled: sending raises NotConfigured."""

    channel = "ntfy"
    enabled = False

    def send(self, notification: Notification) -> DeliveryResult:
        raise NotConfigured("ntfy is disabled; nothing leaves this machine unless you turn it on")


class NotifySendNotifier:
    """Fallback notifier using the `notify-send` binary. No actions, no shell."""

    channel = "desktop"

    def send(self, notification: Notification) -> DeliveryResult:
        exe = shutil.which("notify-send")
        if exe is None:
            return DeliveryResult(ok=False, error="notify-send not found")
        argv = [
            exe,
            f"--app-name={APP_NAME}",
            "--",
            escape_markup(notification.title),
            escape_markup(notification.body),
        ]
        try:
            done = subprocess.run(  # noqa: S603 - argument list, no shell
                argv, capture_output=True, text=True, timeout=_CALL_TIMEOUT_S, check=False
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return DeliveryResult(ok=False, error=f"notify-send: {exc}")
        if done.returncode != 0:
            return DeliveryResult(ok=False, error=f"notify-send exited {done.returncode}: {done.stderr.strip()[:200]}")
        return DeliveryResult(ok=True)


def _jeepney() -> Any:
    return importlib.import_module("jeepney")


def open_session_bus() -> Any:
    """A blocking jeepney connection to the session bus."""
    blocking = importlib.import_module("jeepney.io.blocking")
    return blocking.open_dbus_connection(bus="SESSION")


def _notifications_address() -> Any:
    return _jeepney().DBusAddress(_BUS_PATH, bus_name=_BUS_NAME, interface=_BUS_NAME)


def _is_error(reply: Any) -> bool:
    return bool(reply.header.message_type.name == "error")


class DbusNotifier:
    """Shows a notification through the freedesktop notification server."""

    channel = "desktop"

    def __init__(self, connect: Callable[[], Any] = open_session_bus) -> None:
        self._connect = connect
        self._conn: Any = None
        self._lock = threading.Lock()

    def _connection(self) -> Any:
        if self._conn is None:
            self._conn = self._connect()
        return self._conn

    def _drop_connection(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                log.debug("closing the bus connection failed", exc_info=True)

    def send(self, notification: Notification) -> DeliveryResult:
        with self._lock:
            try:
                conn = self._connection()
                hints = {"urgency": ("y", 1)}
                msg = _jeepney().new_method_call(
                    _notifications_address(),
                    "Notify",
                    "susssasa{sv}i",
                    (
                        APP_NAME,
                        0,
                        "",
                        escape_markup(notification.title),
                        escape_markup(notification.body),
                        [],
                        hints,
                        -1,
                    ),
                )
                reply = conn.send_and_get_reply(msg, timeout=_CALL_TIMEOUT_S)
                if _is_error(reply):
                    self._drop_connection()
                    return DeliveryResult(ok=False, error=f"Notify failed: {reply.body[0] if reply.body else 'error'}")
                return DeliveryResult(ok=True, server_id=int(reply.body[0]))
            except Exception as exc:
                self._drop_connection()
                return DeliveryResult(ok=False, error=f"dbus: {exc}")

    def close(self) -> None:
        with self._lock:
            self._drop_connection()
