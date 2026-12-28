"""Settings > Notifications: only neutral nudges the person switches on themselves.

There are no medication, dose or treatment reminders here (reminders the person writes on the Reminders page are a
separate feature) and no notification text says anything about health. Quiet hours reuse the existing setting.
Everything is a plain form post, so the page works without JavaScript.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from starlette.responses import Response

from vitalis.daemon import budget, desktop, nudges
from vitalis.daemon import tick as daemon_tick
from vitalis.db import repo
from vitalis.timeutil.quiet import parse_hhmm
from vitalis.timeutil.zones import utc_to_local
from vitalis.web import writers
from vitalis.web.core import FormData, Req, UserError, redirect, render, session
from vitalis.web.routes.common import guarded
from vitalis.web.routes.today import quiet_settings

router = APIRouter()
BACK = "/settings/notifications"
KIND_LABELS: tuple[tuple[str, str, bool], ...] = (
    ("log_sleep", "Prompt to log last night's sleep", True),
    ("log_activity", "Prompt to log any movement", True),
    ("log_meals", "Prompt to note what you ate", True),
    ("habit_checkin", "Habit check-in (only when you have an active habit)", True),
    ("weekly_review", "Weekly review (Sundays)", True),
    ("log_today", "Prompt to write a note today", True),
    ("daily_actions", "Tell me when today's actions are ready", True),
    ("weekly_summary", "Tell me when a weekly summary is ready", False),
)
SNOOZE_MINUTES = (15, 60)
INBOX_LIMIT = 20
_TIME_KEY = {
    "log_today": "log_prompt_time",
    "daily_actions": "daily_actions_time",
    "log_sleep": "log_sleep_time",
    "log_activity": "log_activity_time",
    "log_meals": "log_meals_time",
    "habit_checkin": "habit_checkin_time",
    "weekly_review": "weekly_review_time",
}


def _local(epoch: int, tz: str) -> str:
    return utc_to_local(datetime.fromtimestamp(epoch, UTC), tz).strftime("%Y-%m-%d %H:%M")


@router.get("/settings/notifications", response_class=HTMLResponse)
def notifications_page(request: Request) -> HTMLResponse:
    with session(request) as c:
        cfg = quiet_settings(c)
        now_s = c.now_utc
        until = budget.snooze_until(c.db)
        kinds = [
            {
                "kind": k,
                "label": label,
                "on": nudges.enabled(c.db, k),
                "time": nudges.time_text(c.db, k) if has_time else None,
            }
            for k, label, has_time in KIND_LABELS
        ]
        inbox = [
            {
                "when": _local(r["created_utc"], c.tz),
                "title": r["title"],
                "body": r["body"],
                "delivered": bool(r["delivered_ok"]),
                "channel": r["channel"],
            }
            for r in c.db.execute(
                "SELECT created_utc, title, body, delivered_ok, channel FROM notifications ORDER BY id DESC LIMIT ?",
                (INBOX_LIMIT,),
            )
        ]
        return render(
            c,
            "notifications.html",
            "Notifications",
            master=budget.master_on(c.db),
            kinds=kinds,
            quiet_start=cfg.quiet_start,
            quiet_end=cfg.quiet_end,
            in_quiet=budget.in_quiet(c.now, c.tz, cfg),
            budget=budget.nudge_budget(c.db),
            budget_max=budget.NUDGE_BUDGET_MAX,
            budget_left=budget.soft_remaining(c.db, c.now, c.tz),
            gap=budget.min_gap_minutes(c.db),
            gaps=[(g, f"{g} minutes" if g else "No minimum") for g in budget.MIN_GAP_CHOICES],
            snoozed=budget.snoozed(c.db, now_s),
            snooze_until=_local(until, c.tz)[-5:] if until else "",
            show_label=repo.get_setting(c.db, "reminder_show_label", False) is True,
            desktop=desktop.desktop_status(c.db),
            helper_running=not daemon_tick.daemon_down(c.db, c.app.clock),
            inbox=inbox,
        )


@router.post("/settings/notifications")
def notifications_save(request: Request, form: FormData) -> Response:
    def work(c: Req) -> None:
        times: dict[str, str] = {}
        for kind, label, has_time in KIND_LABELS:
            if not has_time:
                continue
            value = form.text(f"time_{kind}")
            if value is not None:
                try:
                    parse_hhmm(value)
                except ValueError as exc:
                    raise UserError(f"{label}: the time needs to look like 07:30 (24 hour).") from exc
                times[kind] = value
        limit = form.integer("budget", "The daily limit")
        if limit is not None and not 0 <= limit <= budget.NUDGE_BUDGET_MAX:
            raise UserError(f"The daily limit is 0 to {budget.NUDGE_BUDGET_MAX}. It can be lowered, never raised.")
        gap = form.integer("gap", "The minimum gap")
        if gap is not None and gap not in budget.MIN_GAP_CHOICES:
            raise UserError("The minimum gap: choose one of the listed options.")
        put = writers.set_user_setting
        put(c.db, c.now_utc, "notify_master", form.flag("master"))
        for kind, _label, _t in KIND_LABELS:
            put(c.db, c.now_utc, f"nudge_{kind}", form.flag(f"kind_{kind}"))
        for kind, value in times.items():
            put(c.db, c.now_utc, _TIME_KEY[kind], value)
        if limit is not None:
            put(c.db, c.now_utc, "nudge_budget", limit)
        if gap is not None:
            put(c.db, c.now_utc, "notify_min_gap_min", gap)
        put(c.db, c.now_utc, "reminder_show_label", form.flag("show_label"))

    return guarded(request, form, BACK, work)


@router.post("/settings/notifications/snooze")
def snooze_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> None:
        minutes = form.integer("minutes", "The snooze")
        if minutes == 0:
            writers.set_user_setting(c.db, c.now_utc, "notify_snooze_until_utc", 0)
        elif minutes in SNOOZE_MINUTES:
            writers.set_user_setting(c.db, c.now_utc, "notify_snooze_until_utc", c.now_utc + minutes * 60)
        else:
            raise UserError("The snooze: choose 15 minutes, 60 minutes, or clear it.")

    return guarded(request, form, BACK, work)


@router.post("/settings/notifications/test")
def test_post(request: Request, form: FormData) -> Response:
    with session(request) as c:
        result = desktop.send_probe(c.db, c.app.notifiers, c.now, c.tz)
        if result.ok:
            return redirect(c, BACK, "Test notification sent. Check your desktop.", "info")
        return redirect(
            c, BACK, f"The test notification could not be shown: {result.error or 'unknown error'}", "error"
        )
