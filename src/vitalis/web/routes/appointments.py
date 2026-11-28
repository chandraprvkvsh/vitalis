"""Appointments and the questions the person wants to ask their clinician."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.responses import Response

from vitalis.services import ask as svc_ask
from vitalis.web import queries, writers
from vitalis.web.core import Form, FormData, Req, render, session
from vitalis.web.routes.common import guarded, result_page

router = APIRouter()


@router.get("/appointments", response_class=HTMLResponse)
def appointments_page(request: Request) -> HTMLResponse:
    with session(request) as c:
        appts = queries.appointments(c.db)
        return render(
            c,
            "appointments.html",
            "Appointments",
            appointments=appts,
            appointments_options=[(str(a["id"]), f"{a['title']} ({a['start_local']})") for a in appts],
            questions=queries.clinician_questions(c.db),
        )


@router.post("/appointments/add")
def add_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> None:
        writers.add_appointment(c.db, c.now_utc, c.tz, title=form.raw("title"), when=form.raw("when"))

    return guarded(request, form, "/appointments", work)


def add_question(request: Request, form: Form) -> HTMLResponse | RedirectResponse:
    def work(c: Req) -> Any:
        appt = form.integer("appointment_id", "Appointment")
        text = form.raw("text") or ""
        svc_ask.add_clinician_question(c.db, c.now_utc, c.tz, text.strip(), appointment_id=appt)

    return guarded(request, form, "/appointments#questions", work)


@router.post("/appointments/question")
def question_post(request: Request, form: FormData) -> Response:
    return add_question(request, form)


__all__ = ["add_question", "result_page", "router"]
