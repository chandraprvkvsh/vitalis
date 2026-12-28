"""Quiet hours, the nudge budget, Do Not Disturb and the crisis silence for soft items (PLAN 5.2, ADDENDUM-1 section 9).

Soft items (soft reminders and the three optional nudges) are:
- blocked in quiet hours (default 21:30-08:00);
- held while Do Not Disturb is on (an unknown DND state does not hold them);
- capped at 3 per local day (health nudges must be fewer than productivity ones; the person can lower the cap, never
  raise it above 3);
- silenced for 72 hours after a held crisis capture.
Explicit reminders (medications, appointments, anything the person set) ignore all four; the quiet-hours override is
marked in the text (copy.py).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from vitalis.config import Settings
from vitalis.timeutil.quiet import in_quiet_hours_at
from vitalis.timeutil.zones import utc_to_local

__all__ = [
    "DEFAULT_MIN_GAP_MIN",
    "MIN_GAP_CHOICES",
    "NUDGE_BUDGET_MAX",
    "SILENCE_S",
    "crisis_silenced",
    "gap_ok",
    "in_quiet",
    "local_date",
    "master_on",
    "min_gap_minutes",
    "nudge_budget",
    "snooze_until",
    "snoozed",
    "soft_allowed",
    "soft_remaining",
    "soft_sent_today",
]

NUDGE_BUDGET_MAX = 3
SILENCE_S = 72 * 3600
DEFAULT_MIN_GAP_MIN = 0  # unchanged behaviour until the person picks a gap
MIN_GAP_CHOICES = (0, 15, 30, 60, 120)


def local_date(now_utc: datetime, tz: str) -> str:
    return utc_to_local(now_utc, tz).date().isoformat()


def in_quiet(now_utc: datetime, tz: str, settings: Settings) -> bool:
    return in_quiet_hours_at(now_utc, tz, settings.quiet_start, settings.quiet_end)


def nudge_budget(db: sqlite3.Connection) -> int:
    """The daily cap: 3 unless the person lowered it. A bad stored value never raises it."""
    row = db.execute("SELECT value_json FROM settings WHERE key='nudge_budget'").fetchone()
    if row is None:
        return NUDGE_BUDGET_MAX
    try:
        value = json.loads(row["value_json"])
    except ValueError:
        return NUDGE_BUDGET_MAX
    if isinstance(value, bool) or not isinstance(value, int):
        return NUDGE_BUDGET_MAX
    return max(0, min(value, NUDGE_BUDGET_MAX))


def _stored(db: sqlite3.Connection, key: str) -> object:
    row = db.execute("SELECT value_json FROM settings WHERE key=?", (key,)).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row["value_json"])
    except ValueError:
        return None


def master_on(db: sqlite3.Connection) -> bool:
    """The master switch for optional nudges (`notify_master`). On unless the person turned it off; every individual
    kind is still off until they switch it on."""
    return _stored(db, "notify_master") is not False


def min_gap_minutes(db: sqlite3.Connection) -> int:
    value = _stored(db, "notify_min_gap_min")
    if isinstance(value, bool) or not isinstance(value, int) or value not in MIN_GAP_CHOICES:
        return DEFAULT_MIN_GAP_MIN
    return value


def snooze_until(db: sqlite3.Connection) -> int:
    """The epoch second until which optional nudges are paused (0 when not snoozed)."""
    value = _stored(db, "notify_snooze_until_utc")
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def snoozed(db: sqlite3.Connection, now_s: int) -> bool:
    return now_s < snooze_until(db)


def gap_ok(db: sqlite3.Connection, now_s: int) -> bool:
    """False while the last delivered soft notification is newer than the minimum gap."""
    gap = min_gap_minutes(db) * 60
    if gap <= 0:
        return True
    row = db.execute("SELECT max(created_utc) FROM notifications WHERE soft=1 AND delivered_ok=1").fetchone()
    last = row[0]
    return last is None or now_s - int(last) >= gap


def soft_sent_today(db: sqlite3.Connection, now_utc: datetime, tz: str) -> int:
    """Soft notifications actually delivered to a channel on this local day."""
    row = db.execute(
        "SELECT count(*) FROM notifications WHERE local_date=? AND soft=1 AND delivered_ok=1",
        (local_date(now_utc, tz),),
    ).fetchone()
    return int(row[0])


def soft_remaining(db: sqlite3.Connection, now_utc: datetime, tz: str) -> int:
    return max(nudge_budget(db) - soft_sent_today(db, now_utc, tz), 0)


def crisis_silenced(db: sqlite3.Connection, now_s: int) -> bool:
    """True for 72 hours after a held (not soft) crisis capture. Only the stored event row is read, never text."""
    row = db.execute(
        "SELECT 1 FROM safety_events WHERE detector='crisis' AND COALESCE(variant,'')<>'soft'"
        " AND created_utc<=? AND created_utc>? LIMIT 1",
        (now_s, now_s - SILENCE_S),
    ).fetchone()
    return row is not None


def soft_allowed(
    db: sqlite3.Connection, now_utc: datetime, tz: str, settings: Settings, dnd: bool | None = None
) -> int:
    """How many soft notifications may be sent right now (0 when the master switch is off, snoozed, silenced, in quiet
    hours, on DND, inside the minimum gap or over budget)."""
    now_s = int(now_utc.timestamp())
    if crisis_silenced(db, now_s) or not master_on(db) or snoozed(db, now_s) or not gap_ok(db, now_s):
        return 0
    if in_quiet(now_utc, tz, settings) or dnd is True:
        return 0
    return soft_remaining(db, now_utc, tz)
