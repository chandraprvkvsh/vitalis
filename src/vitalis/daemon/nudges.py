"""The three optional soft prompts (ADDENDUM-1 section 9, PLAN H15): log today, weekly summary ready, daily actions.

All three are opt-in (off until the person turns them on in Settings), soft (they respect quiet hours, Do Not Disturb,
the crisis silence and the shared budget of 3 per local day) and generic (the text holds no health detail). Nothing
here calls a model: each prompt is a yes/no question about rows already in the database.

Settings keys (all in the `settings` table):
- `nudge_log_today`, `nudge_weekly_summary`, `nudge_daily_actions`  booleans, default off
- `log_prompt_time` (default 19:00), `daily_actions_time` (default 09:00)  local HH:MM
- `weekly_summary_ready_week`  set by the weekly summary job to the week it finished (for example 2027-01-11)

Each prompt is sent at most once per period (a local day, or a weekly-summary week) by claim-then-send: the claim is a
row in `settings` (`nudge_claim:<kind>:<period>`), so a second process or a restart cannot send it twice. A crash after
the send frees the claim after 5 minutes and the prompt is sent again (at-least-once). After 3 failed sends it is
dropped.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable
from datetime import datetime, time, timedelta

from vitalis.config import Settings
from vitalis.daemon import budget, copy, store
from vitalis.daemon.store import NUDGE_PREFIX
from vitalis.db.connection import write_tx
from vitalis.interfaces import DeliveryResult, Notification
from vitalis.timeutil.zones import local_to_utc, utc_to_local

__all__ = ["KINDS", "NUDGE_PREFIX", "NudgeOutcome", "run"]

KINDS = ("daily_actions", "weekly_summary", "log_today")
"""Priority order when the budget cannot cover them all: the plan, then the summary, then the log prompt."""
_FLAGS = {
    "log_today": "nudge_log_today",
    "weekly_summary": "nudge_weekly_summary",
    "daily_actions": "nudge_daily_actions",
}
_HHMM = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
_DEFAULT_TIMES = {"log_today": "19:00", "daily_actions": "09:00"}
_TIME_KEYS = {"log_today": "log_prompt_time", "daily_actions": "daily_actions_time"}

Send = Callable[[Notification], tuple[DeliveryResult, str]]


class NudgeOutcome:
    def __init__(self) -> None:
        self.sent = 0
        self.blocked = 0


def _setting(db: sqlite3.Connection, key: str) -> object:
    row = db.execute("SELECT value_json FROM settings WHERE key=?", (key,)).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row["value_json"])
    except ValueError:
        return None


def _enabled(db: sqlite3.Connection, kind: str) -> bool:
    return _setting(db, _FLAGS[kind]) is True


def _time_of_day(db: sqlite3.Connection, kind: str) -> time:
    value = _setting(db, _TIME_KEYS[kind])
    text = value if isinstance(value, str) and _HHMM.fullmatch(value) else _DEFAULT_TIMES[kind]
    hour, minute = text.split(":")
    return time(int(hour), int(minute))


def _logged_today(db: sqlite3.Connection, local_day: datetime, tz: str) -> bool:
    start = int(local_to_utc(local_day.replace(hour=0, minute=0, second=0, microsecond=0), tz).utc.timestamp())
    end = int(
        local_to_utc(
            local_day.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1), tz
        ).utc.timestamp()
    )
    row = db.execute("SELECT 1 FROM captures WHERE created_utc>=? AND created_utc<? LIMIT 1", (start, end)).fetchone()
    return row is not None


def _has_open_daily_actions(db: sqlite3.Connection) -> bool:
    try:
        row = db.execute(
            "SELECT 1 FROM plans p JOIN plan_items i ON i.plan_id=p.id"
            " WHERE p.area='daily' AND p.status='active' AND i.user_state='none' LIMIT 1"
        ).fetchone()
    except sqlite3.OperationalError:  # the plan tables are not there yet
        return False
    return row is not None


def _period(db: sqlite3.Connection, kind: str, local_date: str, local_now: datetime) -> str | None:
    """The once-only key for weekly_summary and daily_actions, or None when the prompt is not wanted right now."""
    if kind == "weekly_summary":
        week = _setting(db, "weekly_summary_ready_week")
        return week if isinstance(week, str) and 0 < len(week) <= 32 and ":" not in week else None
    if local_now.time() < _time_of_day(db, kind):
        return None
    return local_date if _has_open_daily_actions(db) else None


def run(
    db: sqlite3.Connection,
    *,
    now: datetime,
    tz: str,
    local_date: str,
    settings: Settings,
    send: Send,
    dnd: Callable[[], bool | None],
) -> NudgeOutcome:
    """Send the nudges that are wanted and allowed, at most one claim each, within the shared budget."""
    outcome = NudgeOutcome()
    now_s = int(now.timestamp())
    local_now = utc_to_local(now, tz)
    for kind in KINDS:
        if not _enabled(db, kind):
            continue
        if kind == "log_today":
            wanted = local_now.time() >= _time_of_day(db, kind) and not _logged_today(db, local_now, tz)
            period = local_date if wanted else None
        else:
            period = _period(db, kind, local_date, local_now)
        if period is None:
            continue
        if budget.soft_allowed(db, now, tz, settings, dnd()) <= 0:
            if db.execute("SELECT 1 FROM settings WHERE key=?", (f"{NUDGE_PREFIX}{kind}:{period}",)).fetchone() is None:
                outcome.blocked += 1
            continue
        with write_tx(db):
            claimed = store.claim_nudge(db, kind, period, now_s)
        if not claimed:
            continue
        title, body = copy.nudge(kind)
        result, channel = send(Notification(kind="review_prompt", title=title, body=body, soft=True))
        if result.ok:
            with write_tx(db):
                store.insert_notification(
                    db,
                    now_s,
                    kind="review_prompt",
                    soft=1,
                    local_date=local_date,
                    title=title,
                    body=body,
                    channel=channel,
                    delivered_ok=1,
                )
                store.mark_nudge_delivered(db, kind, period, now_s)
            outcome.sent += 1
        else:
            with write_tx(db):
                store.insert_notification(
                    db,
                    now_s,
                    kind="review_prompt",
                    soft=1,
                    local_date=local_date,
                    title=title,
                    body=body,
                    channel=channel,
                    delivered_ok=0,
                    error=result.error,
                )
                store.nudge_failed(db, kind, period, now_s)
    return outcome
