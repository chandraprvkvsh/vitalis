"""The sticky eating-disorder flag (red-team finding 3).

An ED mention (a condition of any status, a note, a goal) sets one `settings` row (`ed_sticky`). It holds timestamps
only, never the person's words. It has NO expiry: it clears only through an explicit Settings action that needs a
typed phrase, then a cool-off, then the phrase again (`services.profile`). Typing ED again sets it again and cancels
a pending clear.

`forget_everything` deletes every settings row, so it wipes this flag too. That is by design (the person can start
fresh) and is documented in docs/SAFETY.md.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from vitalis.db import repo

__all__ = ["ED_KEY", "EdState", "confirm_clear", "ed_active", "ed_cleared_utc", "ed_state", "mark_ed", "request_clear"]

ED_KEY = "ed_sticky"


@dataclass(frozen=True)
class EdState:
    set_utc: int | None
    cleared_utc: int | None
    clear_after_utc: int | None
    """Set once a clear was requested: the earliest moment it may be confirmed."""

    @property
    def active(self) -> bool:
        if self.set_utc is None:
            return False
        return self.cleared_utc is None or self.set_utc > self.cleared_utc


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def ed_state(conn: sqlite3.Connection, now_utc: int = 0) -> EdState:
    try:
        raw = repo.get_setting(conn, ED_KEY, None)
    except (sqlite3.Error, ValueError):
        raw = None
    if not isinstance(raw, dict):
        return EdState(None, None, None)
    return EdState(_int(raw.get("set_utc")), _int(raw.get("cleared_utc")), _int(raw.get("clear_after_utc")))


def ed_active(conn: sqlite3.Connection, now_utc: int = 0) -> bool:
    return ed_state(conn, now_utc).active


def ed_cleared_utc(conn: sqlite3.Connection) -> int:
    """When the flag was last cleared (0 when never): history older than this no longer holds."""
    return ed_state(conn).cleared_utc or 0


def _write(conn: sqlite3.Connection, state: EdState, now_utc: int) -> None:
    repo.set_setting(
        conn,
        ED_KEY,
        {"set_utc": state.set_utc, "cleared_utc": state.cleared_utc, "clear_after_utc": state.clear_after_utc},
        now_utc,
    )


def mark_ed(conn: sqlite3.Connection, now_utc: int) -> None:
    """Set the flag (the caller owns the transaction). A pending clear is cancelled."""
    state = ed_state(conn)
    start = max(now_utc, (state.cleared_utc or 0) + 1)
    _write(conn, EdState(start, state.cleared_utc, None), now_utc)


def request_clear(conn: sqlite3.Connection, now_utc: int, cool_off_seconds: int) -> int:
    """Start the cool-off. Returns the earliest confirm time. Needs an active flag (the caller owns the transaction)."""
    state = ed_state(conn)
    if not state.active:
        raise ValueError("There is no eating-disorder caution to clear.")
    due = now_utc + cool_off_seconds
    _write(conn, EdState(state.set_utc, state.cleared_utc, due), now_utc)
    return due


def confirm_clear(conn: sqlite3.Connection, now_utc: int) -> None:
    state = ed_state(conn)
    if not state.active:
        raise ValueError("There is no eating-disorder caution to clear.")
    if state.clear_after_utc is None:
        raise ValueError("Ask to clear it first; there is a waiting period before it can be confirmed.")
    if now_utc < state.clear_after_utc:
        raise ValueError("The waiting period is not over yet.")
    _write(conn, EdState(state.set_utc, now_utc, None), now_utc)
