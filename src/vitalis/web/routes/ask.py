"""Ask: the question box -> the exact minimised query with a Send or Cancel step -> cited results or a fail-closed card.

The question is kept only in this process's memory between the preview and the Send (single use, short lived).
At Send the query is rebuilt and compared with the one shown; any difference cancels. Blocked categories get
fixed copy and no confirm.
"""

from __future__ import annotations

import secrets
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.responses import Response

from vitalis.search import copy as search_copy
from vitalis.search.adapter import verified_search_available
from vitalis.search.answer import QueryProposal, SearchAnswer
from vitalis.services import ask as svc_ask
from vitalis.web import views
from vitalis.web.core import FormData, Req, UserError, redirect, render, session

router = APIRouter()
MAX_QUESTION = 500
TTL_S = 600
MAX_PENDING = 50
OPTION_LINKS = {
    "Add to my clinician questions": "/appointments#questions",
    "Search MedlinePlus yourself": "https://medlineplus.gov/",
    "Try different words": "/ask",
}


@router.get("/ask", response_class=HTMLResponse)
def ask_page(request: Request) -> HTMLResponse:
    with session(request) as c:
        history = list(
            c.db.execute("SELECT outgoing_query, status, created_utc FROM search_log ORDER BY id DESC LIMIT 5")
        )
        return render(c, "ask.html", "Ask", history=history, max_question=MAX_QUESTION)


def _remember(c: Req, question: str, shown: str) -> str:
    token = secrets.token_urlsafe(16)
    with c.app.lock:
        now = c.now_utc
        for key in [k for k, v in c.app.pending_asks.items() if now - v["at"] > TTL_S]:
            c.app.pending_asks.pop(key, None)
        while len(c.app.pending_asks) >= MAX_PENDING:
            c.app.pending_asks.pop(next(iter(c.app.pending_asks)))
        c.app.pending_asks[token] = {"question": question, "shown": shown, "at": now}
    return token


def _take(c: Req, token: str | None) -> dict[str, Any] | None:
    with c.app.lock:
        found = c.app.pending_asks.pop(token or "", None)
    if found is None or c.now_utc - found["at"] > TTL_S:
        return None
    return found


def _result(c: Req, answer: SearchAnswer) -> Response:
    options = [{"label": o, "href": OPTION_LINKS.get(o)} for o in answer.options]
    sources = [
        {**dict(s), "href": views.safe_url(s.get("url")), "url_text": views.safe(s.get("url"))} for s in answer.sources
    ]
    points = [{"text": views.safe(p["text"]), "ids": ", ".join(str(i) for i in p["claim_ids"])} for p in answer.points]
    return render(
        c,
        "ask_result.html",
        "Answer",
        answer=answer,
        cards=views.safety_cards(answer.cards, c.region),
        options=options,
        sources=sources,
        points=points,
        tried=[views.safe(t) for t in answer.tried],
        prefix=search_copy,
        shown=answer.shown_query,
    )


@router.post("/ask/preview", response_class=HTMLResponse)
def preview(request: Request, form: FormData) -> Response:
    with session(request) as c:
        question = form.raw("question") or ""
        if not question.strip() or len(question) > MAX_QUESTION:
            return redirect(c, "/ask", f"Ask in 1 to {MAX_QUESTION} characters.", "error")
        try:
            answer = svc_ask.ask(
                c.db,
                question,
                tasks=c.tasks(),
                researcher=c.app.researcher,
                confirm_query=None,
                now_utc=c.now_utc,
                require_confirm=True,
            )
        except ValueError as exc:
            return redirect(c, "/ask", str(exc), "error")
        if answer.status != "needs_confirmation" or not answer.shown_query:
            return _result(c, answer)
        token = _remember(c, question, answer.shown_query)
        return render(
            c,
            "ask_preview.html",
            "Check before sending",
            token=token,
            shown=answer.shown_query,
            cards=views.safety_cards(answer.cards, c.region),
        )


@router.post("/ask/send", response_class=HTMLResponse)
def send(request: Request, form: FormData) -> Response:
    with session(request) as c:
        pending = _take(c, form.text("token"))
        if pending is None:
            return redirect(
                c, "/ask", "That preview is no longer available. Nothing was sent. Ask again if you like.", "error"
            )

        def confirm(proposal: QueryProposal) -> str:
            shown = proposal.shown or proposal.shown_with_terms
            if shown != pending["shown"]:
                return "cancel"  # the query is no longer the one the person saw
            return "send" if proposal.query else "send_with_terms"

        try:
            answer = svc_ask.ask(
                c.db,
                pending["question"],
                tasks=c.tasks(),
                researcher=c.app.researcher,
                confirm_query=confirm,
                now_utc=c.now_utc,
            )
        except (ValueError, UserError) as exc:
            return redirect(c, "/ask", str(exc), "error")
        return _result(c, answer)


@router.post("/ask/cancel")
def cancel(request: Request, form: FormData) -> RedirectResponse:
    with session(request) as c:
        _take(c, form.text("token"))
        return redirect(c, "/ask", "Nothing was sent.", "info")


@router.post("/ask/clinician-question")
def clinician_question(request: Request, form: FormData) -> Response:
    from vitalis.web.routes.appointments import add_question

    return add_question(request, form)


def search_status() -> str:
    from vitalis.search.native import build_researcher

    if build_researcher() is not None:
        return "available (local SearxNG)"
    return "available" if verified_search_available() else "not installed"
