"""Trends: counts and simple charts as accessible tables plus inline SVG. No targets and no judgement.

H16 additions: weekly progress tables (activity minutes planned and logged, sleep nights, energy entries, symptom entry
counts, plan items ticked or skipped, labs as printed), a note on how the plan was adjusted and why (fixed copy per
reason code), and one POST that records the review. The page itself only reads. An easing step is a proposal that is
accepted through the existing `/proposals/{id}/accept` route, so CSRF, Origin and the accept-time re-checks do not
change.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from starlette.responses import Response

from vitalis.plans import adapt, progress
from vitalis.services import progress as svc_progress
from vitalis.web import queries, views
from vitalis.web.core import FormData, Req, render, session
from vitalis.web.routes.common import guarded, plans_off_reason

router = APIRouter()

REVIEW_HEADING = "Your plan this week"
REVIEW_BUTTON = "Save this review"
REVIEW_INTRO = "This looks at what you logged and checks whether your plan should stay as it is."
ACCEPT_BUTTON = "Accept the smaller week"
SVG_W, SVG_H, SVG_PAD = 320, 110, 14


def _svg(chart: progress.Chart) -> dict[str, Any]:
    """Coordinates only (whole numbers), so the template never builds markup from text. The scale starts at zero."""
    values = [v for _, vals in chart.series for v in vals if v is not None]
    high = max([*values, 1])
    n = len(chart.labels)
    out = []
    for index, (name, vals) in enumerate(chart.series):
        pts = []
        for i, v in enumerate(vals):
            if v is None:
                continue
            x = SVG_PAD + (SVG_W - 2 * SVG_PAD) * (i / (n - 1) if n > 1 else 0.5)
            y = SVG_H - SVG_PAD - (SVG_H - 2 * SVG_PAD) * (v / high)
            pts.append({"x": round(x, 1), "y": round(y, 1), "label": chart.labels[i], "value": v})
        out.append({"name": name, "dashed": index == 0 and len(chart.series) > 1, "dots": pts,
                    "line": " ".join(f"{p['x']},{p['y']}" for p in pts)})  # fmt: skip
    return {"title": chart.title, "width": SVG_W, "height": SVG_H, "series": out, "high": high}


def _section(s: progress.Section) -> dict[str, Any]:
    return {
        "key": s.key, "heading": s.heading, "note": s.note, "empty": s.empty,
        "caption": s.table.caption, "headers": s.table.headers, "rows": s.table.rows,
        "chart": _svg(s.chart) if s.chart is not None and not s.empty else None,
    }  # fmt: skip


def _adaptation(c: Req) -> dict[str, Any]:
    result = svc_progress.evaluate(c.db, c.clock)
    proposal_id = svc_progress.open_reduce_offer(c.db, result.proposal) if result.proposal is not None else None
    return {
        "status": result.status,
        "cards": [views.card_view(card) for card in result.cards],
        "notes": [views.safe(n) for n in result.notes],
        "message": views.safe(result.message) if result.message else None,
        "offer": views.safe(result.proposal.text) if result.proposal is not None else None,
        "proposal_id": proposal_id,
        "stays": adapt.STAYS_TEXT if result.status == "none" else None,
    }


@router.get("/trends", response_class=HTMLResponse)
def trends(request: Request) -> HTMLResponse:
    with session(request) as c:
        view = svc_progress.progress_view(c.db, c.clock)
        show_plan = plans_off_reason(c.db) is None
        return render(
            c,
            "trends.html",
            "Trends",
            counts=queries.count_by_day(c.db, 28, c.now),
            series=views.series_views(queries.trend_series(c.db)),
            progress_sections=[_section(s) for s in view.sections],
            progress_history=[{"day": h.day, "text": h.text} for h in view.history],
            adaptation=_adaptation(c) if show_plan else None,
            show_plan=show_plan,
            progress_copy={
                "nothing_yet": progress.NOTHING_YET, "no_adjustments": progress.NO_ADJUSTMENTS,
                "history_heading": progress.HISTORY_HEADING, "history_caption": progress.HISTORY_CAPTION,
                "history_columns": progress.HISTORY_COLUMNS, "review_heading": REVIEW_HEADING,
                "review_intro": REVIEW_INTRO, "review_button": REVIEW_BUTTON, "accept_button": ACCEPT_BUTTON,
            },
        )  # fmt: skip


@router.post("/trends/adapt")
def adapt_post(request: Request, form: FormData) -> Response:
    """Record the review: reason codes in the adaptation history and, for an easing step, one open proposal."""

    def work(c: Req) -> None:
        if plans_off_reason(c.db) is not None:
            return
        svc_progress.run_adaptation(c.db, c.clock)

    return guarded(request, form, "/trends", work)
