"""Summaries: counts for the week (no model), and an optional phrased version that falls back to a fixed template."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from vitalis.services import summaries as svc_summaries
from vitalis.web import views
from vitalis.web.core import FormData, Req, render, session

router = APIRouter()


def _week(c: Req) -> str:
    today = c.today
    return (today - timedelta(days=today.weekday())).isoformat()


def _facts(facts: Mapping[str, Any]) -> list[tuple[str, Any]]:
    rows: list[tuple[str, Any]] = []
    for key, value in facts.items():
        if key == "week_start":
            continue
        rows.append((key.replace("_", " ").capitalize(), value))
    return rows


@router.get("/summaries", response_class=HTMLResponse)
def summaries_page(request: Request) -> HTMLResponse:
    with session(request) as c:
        week = _week(c)
        facts = svc_summaries.weekly_facts(c.db, week_start=week)
        return render(c, "summaries.html", "Summaries", week=week, facts=_facts(facts), outcome=None)


@router.post("/summaries/generate", response_class=HTMLResponse)
def generate(request: Request, form: FormData) -> HTMLResponse:
    with session(request) as c:
        week = _week(c)
        outcome = svc_summaries.weekly_summary(c.db, tasks=c.tasks(), now_utc=c.now_utc, week_start=week)
        return render(
            c,
            "summaries.html",
            "Summaries",
            week=week,
            facts=_facts(outcome.facts),
            outcome={
                "text": views.safe(outcome.text),
                "template": outcome.used_template,
                "prompts": [views.safe(p) for p in outcome.prompts],
                "cards": views.safety_cards(outcome.cards, c.region),
            },
        )
