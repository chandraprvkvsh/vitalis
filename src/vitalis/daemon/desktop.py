"""Is a desktop notification possible here, did the last one arrive, and the 'send a test' action.

Used by the Notifications settings page and `vitalis notify status`. Nothing here reads or sends health text: the test
message is a fixed sentence (`copy.probe_message`).
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from vitalis.daemon import budget, copy, store
from vitalis.db.connection import write_tx
from vitalis.interfaces import DeliveryResult, Notification, Notifier

__all__ = ["DesktopStatus", "availability", "desktop_status", "send_probe"]


@dataclass(frozen=True)
class DesktopStatus:
    working: bool
    line: str


def availability(
    environ: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    exists: Callable[[str], bool] = os.path.exists,
    has_jeepney: Callable[[], bool] | None = None,
) -> tuple[bool, str]:
    """(possible, reason). Looks for a session bus (with jeepney) or the `notify-send` program. Nothing is sent."""
    env = os.environ if environ is None else environ
    jeepney_ok = (importlib.util.find_spec("jeepney") is not None) if has_jeepney is None else has_jeepney()
    runtime = env.get("XDG_RUNTIME_DIR", "")
    bus = bool(env.get("DBUS_SESSION_BUS_ADDRESS")) or (bool(runtime) and exists(f"{runtime}/bus"))
    if bus and jeepney_ok:
        return True, "a desktop session bus was found"
    if which("notify-send"):
        return True, "notify-send was found"
    if not bus:
        return False, "no desktop session bus and no notify-send program (is this a graphical session?)"
    return False, "the jeepney package is missing and notify-send was not found"


def desktop_status(db: sqlite3.Connection, **probe: object) -> DesktopStatus:
    """'Desktop notifications: working' only after a real notification was delivered, and not after a failed one."""
    last = db.execute(
        "SELECT delivered_ok, error FROM notifications WHERE channel='desktop' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    possible, reason = availability(**probe)  # type: ignore[arg-type]
    if last is not None and last["delivered_ok"] == 1:
        return DesktopStatus(True, "Desktop notifications: working (the last one was delivered).")
    if last is not None:
        detail = str(last["error"] or "unknown error")[:160]
        return DesktopStatus(False, f"Desktop notifications: not available: the last attempt failed ({detail}).")
    if possible:
        return DesktopStatus(False, f"Desktop notifications: not tested yet ({reason}). Use the test button.")
    return DesktopStatus(False, f"Desktop notifications: not available: {reason}.")


def send_probe(db: sqlite3.Connection, notifiers: Sequence[Notifier], now: datetime, tz: str) -> DeliveryResult:
    """Send the fixed test sentence through the first notifier that works and record it in the inbox. It is not a soft
    nudge, so it does not count against the daily budget and is not held by quiet hours: the person asked for it."""
    title, body = copy.probe_message()
    note = Notification(kind="system", title=title, body=body, soft=False)
    errors: list[str] = []
    result = DeliveryResult(ok=False, error="no notifier configured")
    channel = "desktop"
    for notifier in notifiers:
        try:
            out = notifier.send(note)
        except Exception as exc:
            errors.append(f"{type(notifier).__name__}: {exc}")
            continue
        if out.ok:
            result, channel = out, str(getattr(notifier, "channel", "desktop"))
            break
        errors.append(out.error or f"{type(notifier).__name__} failed")
    else:
        if errors:
            result = DeliveryResult(ok=False, error="; ".join(errors)[:300])
    with write_tx(db):
        store.insert_notification(
            db,
            int(now.timestamp()),
            kind="system",
            soft=0,
            local_date=budget.local_date(now, tz),
            title=title,
            body=body,
            channel=channel,
            delivered_ok=int(result.ok),
            error=None if result.ok else result.error,
        )
    return result
