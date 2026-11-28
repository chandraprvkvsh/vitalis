"""Plans: nutrition, activity, sleep and daily actions. Gate cards first; every item shows its status line, source link
and quote; a plan is a proposal until the person accepts it; step offers change nothing until accepted."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from starlette.responses import Response

from vitalis.db import plan_repo
from vitalis.plans.nutrition import monday_of
from vitalis.services import plans as svc_plans
from vitalis.web import views
from vitalis.web.core import FormData, Req, UserError, render, session
from vitalis.web.routes.common import guarded, plans_off_reason

router = APIRouter()
AREAS = {
    "nutrition": ("Food pattern suggestions", "General food-pattern ideas from public health guidance."),
    "activity": ("Activity and recovery", "A weekly movement outline built from public guidance and what you log."),
    "sleep": ("Sleep suggestions", "Sleep habits from public guidance, with the counts from your own log."),
    "daily": ("Daily actions", "At most three small actions for today."),
}


@router.get("/plans", response_class=HTMLResponse)
def plans_index(request: Request) -> HTMLResponse:
    with session(request) as c:
        return render(
            c,
            "plans_index.html",
            "Plans",
            areas=[(k, v[0], v[1]) for k, v in AREAS.items()],
            plans_off=plans_off_reason(c.db),
        )


@router.get("/plans/{area}", response_class=HTMLResponse)
def plan_page(request: Request, area: str) -> HTMLResponse:
    if area not in AREAS:
        raise HTTPException(status_code=404, detail="Not found")
    with session(request) as c:
        title, intro = AREAS[area]
        off = plans_off_reason(c.db)
        if off:
            return render(
                c, "plan.html", title, area=area, intro=intro, off=off, plan=None, accepted=None, daily=None, offer=None
            )
        stored = plan_repo.active_plan(c.db, area)
        this_week = monday_of(c.today).isoformat()
        # A stored plan is shown only if today's gates, flags and date still allow it, and then from the guideline
        # data by rule id; otherwise the gate card (the rebuilt plan) is shown instead of the stored items.
        accepted = None
        current_view = None
        if stored is not None and stored.week_start == this_week:
            shown = svc_plans.stored_plan_for_display(c.db, c.clock, area)
            if shown is not None:
                accepted = views.accepted_view(shown)
                if area != "daily":
                    current_view = views.plan_view(svc_plans.current_outcome(c.db, c.clock, area))
        offer = None
        if area == "activity":
            step = svc_plans.offer_activity_step(c.db, c.clock)
            offer = views.step_offer_view(step)
        if area == "daily":
            view = svc_plans.daily_view(c.db, c.clock)
            daily = views.daily_view(view, c.clock)
            proposal_id = None
            if accepted is None and view.status == "ok":
                out = svc_plans.propose_daily(c.db, c.clock)
                proposal_id = out.proposal_id
            return render(
                c,
                "plan.html",
                title,
                area=area,
                intro=intro,
                off=None,
                plan=None,
                accepted=accepted,
                daily=daily,
                proposal_id=proposal_id,
                offer=None,
            )
        if accepted is not None:
            return render(
                c,
                "plan.html",
                title,
                area=area,
                intro=intro,
                off=None,
                plan=current_view,
                accepted=accepted,
                daily=None,
                offer=offer,
            )
        propose = {
            "nutrition": svc_plans.propose_nutrition,
            "activity": svc_plans.propose_activity,
            "sleep": svc_plans.propose_sleep,
        }[area]
        out = propose(c.db, c.clock)
        return render(
            c,
            "plan.html",
            title,
            area=area,
            intro=intro,
            off=None,
            plan=views.plan_view(out),
            accepted=None,
            daily=None,
            offer=offer,
        )


@router.post("/plans/items/{item_id}/mark")
def mark_post(request: Request, item_id: int, form: FormData) -> Response:
    def work(c: Req) -> None:
        state = form.text("state")
        if state not in ("none", "ticked", "skipped"):
            raise UserError("That is not one of the choices.")
        if not svc_plans.mark_item(c.db, item_id, state, c.now_utc):
            raise UserError("That item no longer exists.")

    return guarded(request, form, "/", work)
