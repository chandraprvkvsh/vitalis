"""One daemon tick (PLAN section 5.2). Pure of clocks and desktops: both are injected. Adapted from Momentum.

Per tick: heartbeat, system-zone check, resume detection, stale-claim recovery, materialise the next instances, select
due pending instances, apply the policy, then claim, send and record; finally the optional soft nudges (`nudges.py`).

Who gets what (`docs/ADDENDUM-1.md` section 9, PLAN 5.2):
- Medication and appointment reminders, and anything else the person set as explicit, are always delivered. They ignore
  quiet hours (the text is marked when they arrive in quiet hours), the budget, DND and the crisis silence. A reminder
  of a medication or an appointment is explicit even if its row says `soft`: a skipped medication reminder is worse
  than a late one.
- Soft reminders wait for quiet hours and DND to end, count towards the budget of 3 a day, and are dropped quietly
  (no card, nothing "missed") when stale or during the 72 h silence after a held crisis capture.
- The text is generic ("You have a reminder"). The person's own label appears only if they opt in. The app never says
  "take" and never suggests, changes or times a dose; it shows only what the person wrote.

The daemon never calls a model or the network.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from vitalis.clock import Clock
from vitalis.config import Settings
from vitalis.daemon import budget, copy, dnd, nudges, store
from vitalis.db import repo
from vitalis.db.connection import write_tx
from vitalis.interfaces import DeliveryResult, Notification, Notifier
from vitalis.timeutil.recurrence import RecurSpecError, next_occurrence
from vitalis.timeutil.zones import InvalidZoneError, current_zone, effective_zone, local_to_utc

__all__ = [
    "HEARTBEAT_KEY",
    "HEARTBEAT_STALE_S",
    "MISSED_S",
    "RESUME_GAP_S",
    "TickResult",
    "daemon_down",
    "heartbeat_age",
    "tick",
]

log = logging.getLogger(__name__)

HEARTBEAT_KEY = "daemon_heartbeat_utc"
RESUMED_KEY = "daemon_resumed_utc"
ZONE_PROMPT_KEY = "daemon_zone_prompt"
RESUME_GAP_S = 120
MISSED_S = 24 * 3600  # late by 24 hours or more: missed (explicit) or dropped (soft)
HEARTBEAT_STALE_S = 180  # the web banner appears after 3 minutes
MAX_SEND_ATTEMPTS = 3
MAX_ROUNDS = 100
ALWAYS_EXPLICIT = ("medications", "appointments")
_LOCAL = "%Y-%m-%dT%H:%M"


@dataclass
class TickResult:
    now_utc: int = 0
    resumed: bool = False
    zone_prompted: bool = False
    silenced: bool = False
    released_stale: int = 0
    materialised: int = 0
    recomputed: int = 0
    individual: int = 0
    digests: int = 0
    missed: int = 0
    deferred_soft: int = 0
    cancelled: int = 0
    failed_sends: int = 0
    nudges_sent: int = 0
    nudges_blocked: int = 0


@dataclass(frozen=True)
class _Due:
    id: int
    title: str
    cls: str
    target: str
    due_local: str
    due_utc: int
    late: int

    @property
    def soft(self) -> bool:
        return self.cls == "soft" and self.target not in ALWAYS_EXPLICIT


@dataclass
class _Ctx:
    db: sqlite3.Connection
    now: datetime
    now_s: int
    tz: str
    local_date: str
    notifiers: Sequence[Notifier]
    settings: Settings
    dnd_probe: Callable[[], bool | None]
    result: TickResult
    show_label: bool
    silenced: bool
    _dnd: tuple[bool | None] | None = None

    def dnd(self) -> bool | None:
        """The DND state, probed once per tick. A probe that raises counts as unknown."""
        if self._dnd is None:
            try:
                self._dnd = (self.dnd_probe(),)
            except Exception:
                self._dnd = (None,)
        return self._dnd[0]

    @property
    def quiet(self) -> bool:
        return budget.in_quiet(self.now, self.tz, self.settings)


# --------------------------------------------------------------------------- health helpers


def _show_label(db: sqlite3.Connection) -> bool:
    """True only when the person opted in to seeing their own label in the notification text."""
    return repo.get_setting(db, "reminder_show_label", False) is True


def heartbeat_age(db: sqlite3.Connection, clock: Clock) -> float | None:
    """Seconds since the daemon's last tick, or None when it has never run."""
    value = repo.get_setting(db, HEARTBEAT_KEY)
    if value is None:
        return None
    return clock.now_utc().timestamp() - float(value)


def daemon_down(db: sqlite3.Connection, clock: Clock, threshold_s: int = HEARTBEAT_STALE_S) -> bool:
    """Banner data for the web UI: True when the heartbeat is older than `threshold_s` (or missing)."""
    age = heartbeat_age(db, clock)
    return age is None or age > threshold_s


# --------------------------------------------------------------------------- the tick


def tick(
    db: sqlite3.Connection,
    clock: Clock,
    notifiers: Sequence[Notifier],
    settings: Settings,
    *,
    system_zone: Callable[[], str] | None = None,
    dnd_probe: Callable[[], bool | None] | None = None,
) -> TickResult:
    """Run one pass. `system_zone` and `dnd_probe` default to the real desktop and are injectable."""
    now = clock.now_utc().astimezone(UTC)
    now_s = int(now.timestamp())
    result = TickResult(now_utc=now_s)

    previous = repo.get_setting(db, HEARTBEAT_KEY)
    with write_tx(db):
        repo.set_setting(db, HEARTBEAT_KEY, now_s, now_s)
        if previous is not None and now_s - int(previous) > RESUME_GAP_S:
            result.resumed = True
            repo.set_setting(db, RESUMED_KEY, now_s, now_s)

    system = (system_zone or current_zone)()
    configured = repo.get_setting(db, "current_tz")
    tz = str(configured or system)
    result.zone_prompted = _check_zone(db, now_s, configured, system, tz)

    ctx = _Ctx(
        db=db,
        now=now,
        now_s=now_s,
        tz=tz,
        local_date=budget.local_date(now, tz),
        notifiers=notifiers,
        settings=settings,
        dnd_probe=dnd_probe or dnd.dnd_active,
        result=result,
        show_label=_show_label(db),
        silenced=budget.crisis_silenced(db, now_s),
    )
    result.silenced = ctx.silenced

    with write_tx(db):
        result.released_stale = store.release_stale_claims(db, now_s)

    for _ in range(MAX_ROUNDS):
        result.recomputed += _recompute_floating(db, tz)
        result.materialised += _materialise(db, tz)
        if _process_due(ctx) == 0:
            break

    # The optional soft prompts use whatever budget the reminders left. A failure here never stops reminders.
    try:
        outcome = nudges.run(
            db,
            now=now,
            tz=tz,
            local_date=ctx.local_date,
            settings=settings,
            send=lambda notification: _send_chain(ctx, notification),
            dnd=ctx.dnd,
        )
    except Exception:
        log.exception("the nudge step failed; reminders are not affected")
    else:
        result.nudges_sent, result.nudges_blocked = outcome.sent, outcome.blocked
    return result


# --------------------------------------------------------------------------- zone


def _check_zone(db: sqlite3.Connection, now_s: int, configured: object, system: str, tz: str) -> bool:
    prompted = repo.get_setting(db, ZONE_PROMPT_KEY)
    if configured is None or system == tz:
        if prompted is not None:
            with write_tx(db):
                repo.set_setting(db, ZONE_PROMPT_KEY, None, now_s)
        return False
    if prompted == system:
        return False  # already asked about this zone; nothing changes until the person confirms
    title, body = copy.zone_prompt(system)
    with write_tx(db):
        store.insert_notification(
            db,
            now_s,
            kind="system",
            soft=0,
            local_date=budget.local_date(datetime.fromtimestamp(now_s, UTC), tz),
            title=title,
            body=body,
            channel="inbox_only",
            delivered_ok=0,
        )
        repo.set_setting(db, ZONE_PROMPT_KEY, system, now_s)
    return True


# --------------------------------------------------------------------------- materialise


def _materialise(db: sqlite3.Connection, tz: str) -> int:
    created = 0
    rows = db.execute(
        "SELECT r.id, r.recurrence_id, r.fire_local, r.tz, r.time_mode, r.created_utc,"
        " rc.rrule, rc.dtstart_local, rc.tz AS rc_tz, rc.time_mode AS rc_mode"
        " FROM reminders r LEFT JOIN recurrences rc ON rc.id=r.recurrence_id WHERE r.active=1"
    ).fetchall()
    for row in rows:
        try:
            if row["recurrence_id"] is not None:
                created += _materialise_recurring(db, row, tz)
            elif row["fire_local"] is not None:
                created += _materialise_one_off(db, row, tz)
        except (InvalidZoneError, RecurSpecError, ValueError):
            log.exception("cannot materialise reminder %s", row["id"])
    return created


def _materialise_one_off(db: sqlite3.Connection, row: sqlite3.Row, tz: str) -> int:
    exists = db.execute("SELECT 1 FROM reminder_instances WHERE reminder_id=? LIMIT 1", (row["id"],)).fetchone()
    if exists is not None:
        return 0
    zone = effective_zone(row["time_mode"], row["tz"], tz)
    resolved = local_to_utc(datetime.fromisoformat(row["fire_local"]), zone)
    with write_tx(db):
        new_id = store.insert_instance_once(
            db,
            reminder_id=row["id"],
            occurrence_key="once",
            due_local=resolved.local.strftime(_LOCAL),
            tz=zone,
            due_utc=int(resolved.utc.timestamp()),
            dst_adjusted=int(resolved.dst_adjusted),
        )
    return 0 if new_id is None else 1


def _materialise_recurring(db: sqlite3.Connection, row: sqlite3.Row, tz: str) -> int:
    open_instance = db.execute(
        "SELECT 1 FROM reminder_instances WHERE reminder_id=? AND status IN ('pending','claimed','snoozed') LIMIT 1",
        (row["id"],),
    ).fetchone()
    if open_instance is not None:
        return 0  # only the next instance exists; the one after it appears once this one is resolved
    mode = row["rc_mode"] or row["time_mode"]
    zone = effective_zone(mode, row["rc_tz"] or row["tz"], tz)
    after = _after_for(db, row, zone)
    occurrence = next_occurrence(row["rrule"], row["dtstart_local"], zone, after)
    if occurrence is None:
        return 0
    with write_tx(db):
        new_id = store.insert_instance_once(
            db,
            reminder_id=row["id"],
            occurrence_key=occurrence.occurrence_key,
            due_local=occurrence.local.strftime(_LOCAL),
            tz=zone,
            due_utc=int(occurrence.utc.timestamp()),
            dst_adjusted=int(occurrence.dst_adjusted),
        )
    return 0 if new_id is None else 1


def _after_for(db: sqlite3.Connection, row: sqlite3.Row, zone: str) -> datetime:
    """Search start: just before the local day after the newest key, else the reminder's creation time.

    Keys (not due times) are used so a late delivery can never make a day get skipped or repeated.
    """
    newest = db.execute(
        "SELECT max(occurrence_key) FROM reminder_instances WHERE reminder_id=?", (row["id"],)
    ).fetchone()[0]
    if newest is not None:
        try:
            next_day = date.fromisoformat(newest) + timedelta(days=1)
        except ValueError:
            next_day = None
        if next_day is not None:
            midnight = local_to_utc(datetime.combine(next_day, time.min), zone).utc
            return midnight.astimezone(UTC) - timedelta(seconds=1)
    return datetime.fromtimestamp(int(row["created_utc"]), UTC)


def _recompute_floating(db: sqlite3.Connection, tz: str) -> int:
    """After the person confirms a zone switch, move pending floating instances to the new zone."""
    rows = db.execute(
        "SELECT i.id, i.occurrence_key, r.fire_local, rc.dtstart_local"
        " FROM reminder_instances i JOIN reminders r ON r.id=i.reminder_id"
        " LEFT JOIN recurrences rc ON rc.id=r.recurrence_id"
        " WHERE i.status='pending' AND i.tz<>?"
        " AND COALESCE(rc.time_mode, r.time_mode)='floating'",
        (tz,),
    ).fetchall()
    changed = 0
    for row in rows:
        try:
            if row["dtstart_local"] is not None:
                wall = datetime.fromisoformat(f"{row['occurrence_key']}T{row['dtstart_local'].split('T', 1)[1]}")
            elif row["fire_local"] is not None:
                wall = datetime.fromisoformat(row["fire_local"])
            else:
                continue
            resolved = local_to_utc(wall, tz)
        except (InvalidZoneError, ValueError, IndexError):
            log.exception("cannot recompute instance %s", row["id"])
            continue
        with write_tx(db):
            cur = db.execute(
                "UPDATE reminder_instances SET tz=?, due_local=?, due_utc=?, dst_adjusted=?"
                " WHERE id=? AND status='pending'",
                (
                    tz,
                    resolved.local.strftime(_LOCAL),
                    int(resolved.utc.timestamp()),
                    int(resolved.dst_adjusted),
                    row["id"],
                ),
            )
        changed += cur.rowcount
    return changed


# --------------------------------------------------------------------------- policy


def _select_due(ctx: _Ctx) -> list[_Due]:
    rows = ctx.db.execute(
        "SELECT i.id, i.due_local, i.due_utc, r.title, r.class AS cls, r.target_table AS target, r.active"
        " FROM reminder_instances i JOIN reminders r ON r.id=i.reminder_id"
        " WHERE i.status='pending' AND i.due_utc<=? ORDER BY i.due_utc, i.id",
        (ctx.now_s,),
    ).fetchall()
    due: list[_Due] = []
    for row in rows:
        if not row["active"]:
            _cancel(ctx, row["id"])
            continue
        due.append(
            _Due(
                id=row["id"],
                title=row["title"],
                cls=row["cls"],
                target=row["target"],
                due_local=row["due_local"],
                due_utc=row["due_utc"],
                late=ctx.now_s - row["due_utc"],
            )
        )
    return due


def _cancel(ctx: _Ctx, instance_id: int) -> int:
    with write_tx(ctx.db):
        done = store.set_instance_status(ctx.db, instance_id, "cancelled", from_statuses=["pending"])
    if done:
        ctx.result.cancelled += 1
    return int(done)


def _process_due(ctx: _Ctx) -> int:
    """Apply the policy to every due pending instance. Returns how many were resolved (not deferred)."""
    resolved = 0
    explicit: list[_Due] = []
    soft: list[_Due] = []
    for item in _select_due(ctx):
        if item.soft and (ctx.silenced or item.late >= MISSED_S):
            resolved += _cancel(ctx, item.id)  # dropped quietly: no card, nothing "missed"
        elif item.late >= MISSED_S:
            resolved += _mark_missed(ctx, item)
        elif item.soft:
            soft.append(item)
        else:
            explicit.append(item)
    resolved += _deliver_group(ctx, explicit, soft=False)
    if soft:
        if budget.soft_allowed(ctx.db, ctx.now, ctx.tz, ctx.settings, ctx.dnd()) <= 0:
            ctx.result.deferred_soft = len(soft)
        else:
            resolved += _deliver_group(ctx, soft, soft=True)
    return resolved


def _copy_for(ctx: _Ctx, members: list[_Due], *, soft: bool) -> tuple[str, str, str]:
    """(kind, title, body). The quiet-hours mark is added only to explicit reminders that override quiet hours."""
    in_quiet = (not soft) and ctx.quiet
    if len(members) == 1:
        title, body = copy.reminder(members[0].title, show_label=ctx.show_label, in_quiet=in_quiet)
        return "reminder", title, body
    title, body = copy.digest([m.title for m in members], show_label=ctx.show_label, in_quiet=in_quiet)
    return "digest", title, body


def _deliver_group(ctx: _Ctx, group: list[_Due], *, soft: bool) -> int:
    if not group:
        return 0
    return _deliver(ctx, group, soft=soft)


def _mark_missed(ctx: _Ctx, item: _Due) -> int:
    with write_tx(ctx.db):
        cur = ctx.db.execute(
            "UPDATE reminder_instances SET status='missed', late_by_s=? WHERE id=? AND status='pending'",
            (item.late, item.id),
        )
        if cur.rowcount != 1:
            return 0
        title, body = copy.missed(item.title, show_label=ctx.show_label)
        _insert_row(ctx, "reminder", False, title, body, "inbox_only", 0, None, None, item.id)
    ctx.result.missed += 1
    return 1


# --------------------------------------------------------------------------- claim, send, record


def _insert_row(
    ctx: _Ctx,
    kind: str,
    soft: bool,
    title: str,
    body: str,
    channel: str,
    delivered_ok: int,
    dnd_active: bool | None,
    error: str | None,
    instance_id: int | None,
) -> None:
    store.insert_notification(
        ctx.db,
        ctx.now_s,
        instance_id=instance_id,
        kind=kind,
        soft=int(soft),
        local_date=ctx.local_date,
        title=title,
        body=body,
        channel=channel,
        delivered_ok=delivered_ok,
        dnd_active=None if dnd_active is None else int(dnd_active),
        error=error,
    )


def _send_chain(ctx: _Ctx, notification: Notification) -> tuple[DeliveryResult, str]:
    errors: list[str] = []
    for notifier in ctx.notifiers:
        try:
            outcome = notifier.send(notification)
        except Exception as exc:
            errors.append(f"{type(notifier).__name__}: {exc}")
            continue
        if outcome.ok:
            return outcome, str(getattr(notifier, "channel", "desktop"))
        errors.append(outcome.error or f"{type(notifier).__name__} failed")
    return DeliveryResult(ok=False, error="; ".join(errors) or "no notifier configured"), "desktop"


def _deliver(ctx: _Ctx, members: list[_Due], *, soft: bool) -> int:
    claimed: list[_Due] = []
    with write_tx(ctx.db):
        for member in members:
            if store.claim_instance(ctx.db, member.id, ctx.now_s):
                claimed.append(member)
    if not claimed:
        return 0
    kind, title, body = _copy_for(ctx, claimed, soft=soft)
    notification = Notification(
        kind="reminder" if kind == "reminder" else "digest",
        title=title,
        body=body,
        soft=soft,
        instance_id=claimed[0].id if kind == "reminder" else None,
    )
    dnd_active = ctx.dnd()
    outcome, channel = _send_chain(ctx, notification)
    if outcome.ok:
        with write_tx(ctx.db):
            _insert_row(
                ctx,
                kind,
                soft,
                title,
                body,
                channel,
                1,
                dnd_active,
                None,
                claimed[0].id if kind == "reminder" else None,
            )
            for member in claimed:
                store.mark_delivered(ctx.db, member.id, ctx.now_s, max(member.late, 0))
        if kind == "digest":
            ctx.result.digests += 1
        else:
            ctx.result.individual += 1
        return len(claimed)
    return _record_failure(ctx, claimed, soft, outcome.error, dnd_active)


def _record_failure(ctx: _Ctx, claimed: list[_Due], soft: bool, error: str | None, dnd_active: bool | None) -> int:
    """Leave failed instances claimed (the stale-claim rule retries them); give up to the inbox after 3 tries."""
    ctx.result.failed_sends += 1
    resolved = 0
    with write_tx(ctx.db):
        for member in claimed:
            tries = int(
                ctx.db.execute(
                    "SELECT count(*) FROM notifications"
                    " WHERE instance_id=? AND delivered_ok=0 AND channel<>'inbox_only'",
                    (member.id,),
                ).fetchone()[0]
            )
            title, body = copy.reminder(member.title, show_label=ctx.show_label, in_quiet=(not soft) and ctx.quiet)
            if tries + 1 >= MAX_SEND_ATTEMPTS:
                _insert_row(ctx, "reminder", soft, title, body, "inbox_only", 0, dnd_active, error, member.id)
                store.mark_delivered(ctx.db, member.id, ctx.now_s, max(member.late, 0))
                resolved += 1
            else:
                _insert_row(ctx, "reminder", soft, title, body, "desktop", 0, dnd_active, error, member.id)
    return resolved
