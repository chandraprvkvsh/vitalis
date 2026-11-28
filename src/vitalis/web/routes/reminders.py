"""Reminders: only the ones the person sets. The reminder daemon delivers them; nothing is added automatically."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from starlette.responses import Response

from vitalis.web import queries, writers
from vitalis.web.core import FormData, Req, UserError, render, session
from vitalis.web.routes.common import guarded

router = APIRouter()


@router.get("/reminders", response_class=HTMLResponse)
def reminders_page(request: Request) -> HTMLResponse:
    with session(request) as c:
        return render(c, "reminders.html", "Reminders", reminders=queries.reminders(c.db))


@router.post("/reminders/add")
def add_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> None:
        writers.add_reminder(
            c.db, c.now_utc, c.tz, title=form.raw("title"), body=form.raw("body"), when=form.raw("when")
        )

    return guarded(request, form, "/reminders", work)


@router.post("/reminders/{reminder_id}/stop")
def stop_post(request: Request, reminder_id: int, form: FormData) -> Response:
    def work(c: Req) -> None:
        if not writers.stop_reminder(c.db, c.now_utc, reminder_id):
            raise UserError("That reminder no longer exists.")

    return guarded(request, form, "/reminders", work)
