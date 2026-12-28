"""The SQL the daemon owns: instance claims, notification rows, and the claims for generated nudges.

The daemon writes only `reminder_instances` (status columns and the rows it materialises), `notifications`, and a few
`settings` keys (`daemon_*`, `nudge_claim:*`). It reads `reminders`, `recurrences`, `captures`, `safety_events` and
the plan tables, and never writes them. Delivery is claim-then-send: a conditional `pending -> claimed` UPDATE whose
rowcount is checked, then the send, then one transaction that records the notification and marks the instance
delivered. A crash in between leaves the instance claimed; it returns to pending after 5 minutes (at-least-once).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence

__all__ = [
    "NUDGE_PREFIX",
    "STALE_CLAIM_S",
    "claim_instance",
    "claim_nudge",
    "insert_instance_once",
    "insert_notification",
    "mark_delivered",
    "mark_nudge_delivered",
    "nudge_failed",
    "release_stale_claims",
    "set_instance_status",
]

STALE_CLAIM_S = 300
MAX_NUDGE_TRIES = 3
NUDGE_PREFIX = "nudge_claim:"


def insert_instance_once(
    db: sqlite3.Connection,
    *,
    reminder_id: int,
    occurrence_key: str,
    due_local: str,
    tz: str,
    due_utc: int,
    dst_adjusted: int = 0,
) -> int | None:
    """Insert a pending instance; None when (reminder_id, occurrence_key) already exists."""
    cur = db.execute(
        "INSERT OR IGNORE INTO reminder_instances(reminder_id, occurrence_key, due_local, tz, due_utc, dst_adjusted)"
        " VALUES (?,?,?,?,?,?)",
        (reminder_id, occurrence_key, due_local, tz, due_utc, dst_adjusted),
    )
    return cur.lastrowid if cur.rowcount == 1 else None


def claim_instance(db: sqlite3.Connection, instance_id: int, now_s: int) -> bool:
    """Conditional pending -> claimed. True only for the one caller whose UPDATE changed the row."""
    cur = db.execute(
        "UPDATE reminder_instances SET status='claimed', claimed_utc=? WHERE id=? AND status='pending'",
        (now_s, instance_id),
    )
    return cur.rowcount == 1


def release_stale_claims(db: sqlite3.Connection, now_s: int) -> int:
    """Claimed instances older than 5 minutes go back to pending, and stale nudge claims are freed."""
    cutoff = now_s - STALE_CLAIM_S
    cur = db.execute(
        "UPDATE reminder_instances SET status='pending', claimed_utc=NULL WHERE status='claimed' AND claimed_utc<=?",
        (cutoff,),
    )
    count = cur.rowcount
    rows = db.execute("SELECT key, value_json FROM settings WHERE key LIKE ?", (NUDGE_PREFIX + "%",)).fetchall()
    for row in rows:
        value = json.loads(row["value_json"])
        if value.get("state") == "claimed" and int(value.get("claimed_utc", 0)) <= cutoff:
            value["state"] = "free"
            db.execute("UPDATE settings SET value_json=? WHERE key=?", (json.dumps(value), row["key"]))
    return int(count)


def mark_delivered(db: sqlite3.Connection, instance_id: int, now_s: int, late_s: int) -> bool:
    cur = db.execute(
        "UPDATE reminder_instances SET status='delivered', delivered_utc=?, late_by_s=?"
        " WHERE id=? AND status='claimed'",
        (now_s, late_s, instance_id),
    )
    return cur.rowcount == 1


def set_instance_status(db: sqlite3.Connection, instance_id: int, status: str, *, from_statuses: Sequence[str]) -> bool:
    marks = ",".join("?" for _ in from_statuses)
    cur = db.execute(
        f"UPDATE reminder_instances SET status=? WHERE id=? AND status IN ({marks})",  # noqa: S608 - placeholders only
        (status, instance_id, *from_statuses),
    )
    return cur.rowcount == 1


def insert_notification(
    db: sqlite3.Connection,
    now_s: int,
    *,
    kind: str,
    soft: int,
    local_date: str,
    title: str,
    body: str,
    channel: str,
    delivered_ok: int,
    instance_id: int | None = None,
    dnd_active: int | None = None,
    error: str | None = None,
) -> int:
    cur = db.execute(
        "INSERT INTO notifications(instance_id, kind, soft, local_date, title, body, channel, delivered_ok,"
        " dnd_active, error, created_utc) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (instance_id, kind, soft, local_date, title, body, channel, delivered_ok, dnd_active, error, now_s),
    )
    if cur.lastrowid is None:  # pragma: no cover - INSERT always sets it
        raise sqlite3.DatabaseError("insert returned no rowid")
    return cur.lastrowid


# --------------------------------------------------------------------------- nudge claims (settings rows)


def _key(kind: str, period: str) -> str:
    return f"{NUDGE_PREFIX}{kind}:{period}"


def claim_nudge(db: sqlite3.Connection, kind: str, period: str, now_s: int) -> bool:
    """Claim one nudge for a period (a local date, or a week). False when it is claimed, delivered or given up."""
    key = _key(kind, period)
    fresh = json.dumps({"state": "claimed", "claimed_utc": now_s, "tries": 0})
    cur = db.execute("INSERT OR IGNORE INTO settings(key, value_json, updated_utc) VALUES (?,?,?)", (key, fresh, now_s))
    if cur.rowcount == 1:
        return True
    row = db.execute("SELECT value_json FROM settings WHERE key=?", (key,)).fetchone()
    value = json.loads(row["value_json"])
    if value.get("state") != "free":
        return False
    value.update(state="claimed", claimed_utc=now_s)
    cur = db.execute(
        "UPDATE settings SET value_json=?, updated_utc=? WHERE key=? AND value_json=?",
        (json.dumps(value), now_s, key, row["value_json"]),
    )
    return cur.rowcount == 1


def mark_nudge_delivered(db: sqlite3.Connection, kind: str, period: str, now_s: int) -> None:
    key = _key(kind, period)
    db.execute(
        "UPDATE settings SET value_json=?, updated_utc=? WHERE key=?",
        (json.dumps({"state": "delivered", "claimed_utc": now_s, "tries": 0}), now_s, key),
    )


def nudge_failed(db: sqlite3.Connection, kind: str, period: str, now_s: int) -> bool:
    """Record a failed send. True while a retry is allowed; False once the nudge is given up for this period."""
    key = _key(kind, period)
    row = db.execute("SELECT value_json FROM settings WHERE key=?", (key,)).fetchone()
    value = json.loads(row["value_json"])
    tries = int(value.get("tries", 0)) + 1
    value["tries"] = tries
    value["state"] = "claimed" if tries < MAX_NUDGE_TRIES else "given_up"
    db.execute("UPDATE settings SET value_json=?, updated_utc=? WHERE key=?", (json.dumps(value), now_s, key))
    return tries < MAX_NUDGE_TRIES
