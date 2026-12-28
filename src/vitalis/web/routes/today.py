"""Today: the daily actions (at most three), log-today prompts, the next reminders and the quiet-hours status."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from vitalis.config import ConfigError, Settings, load_settings
from vitalis.daemon import budget
from vitalis.plans.nutrition import monday_of
from vitalis.services import plans as svc_plans
from vitalis.timeutil.zones import utc_to_local
from vitalis.web import queries, theme, views
from vitalis.web.core import Req, render, session
from vitalis.web.routes.common import plans_off_reason

router = APIRouter()


def quiet_settings(c: Req) -> Settings:
    try:
        return load_settings(c.app.config_path)
    except ConfigError:
        return Settings()


def active_daily(c: Req) -> dict[str, object] | None:
    """The accepted daily list for this week, with the person's ticks."""
    plan = svc_plans.stored_plan_for_display(c.db, c.clock, "daily")  # gates re-run now; text from the guideline data
    if plan is None or plan.week_start != monday_of(c.today).isoformat():
        return None
    return views.accepted_view(plan)


@router.get("/", response_class=HTMLResponse)
def today(request: Request) -> HTMLResponse:
    with session(request) as c:
        settings = quiet_settings(c)
        off = plans_off_reason(c.db)
        accepted = None if off else active_daily(c)
        daily = None
        if not off and accepted is None:
            daily = views.daily_view(svc_plans.daily_view(c.db, c.clock), c.clock)
            daily["actions"] = daily["actions"][:3]
        logged = svc_plans.read_daily_inputs(c.db, c.clock).logged_today
        prompts = [
            (label, href)
            for key, label, href in (
                ("sleep", "Log last night's sleep", "/log#sleep"),
                ("activity", "Log any movement today", "/log#activity"),
            )
            if key not in logged
        ]
        prompts += [("Write a note in your own words", "/log#capture")]
        prefs = theme.load_prefs(c.db)
        cards = prefs.shown_cards()
        if off and "daily" not in cards:
            cards.insert(0, "daily")  # a safety rule switched plans off: the card that says why is never hidden
        upcoming = queries.upcoming_reminders(c.db, utc_to_local(c.now, c.tz))
        return render(
            c,
            "today.html",
            "Today",
            accepted=accepted,
            daily=daily,
            plans_off=off,
            cards=cards,
            hidden_count=len(theme.CARDS) - len(cards),
            prompts=prompts,
            upcoming=upcoming,
            quiet=(settings.quiet_start, settings.quiet_end, budget.in_quiet(c.now, c.tz, settings)),
            budget_left=budget.soft_remaining(c.db, c.now, c.tz),
        )
