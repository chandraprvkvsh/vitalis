"""Doctor: plain status of the parts of Vitalis. No health text and no secrets are ever shown here."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from vitalis import __version__
from vitalis.daemon import tick as daemon_tick
from vitalis.db import migrate
from vitalis.plans import loader
from vitalis.services import proposals
from vitalis.web import queries
from vitalis.web.core import render, session
from vitalis.web.routes.ask import search_status
from vitalis.web.routes.settings import endpoint_status

router = APIRouter()


@router.get("/doctor", response_class=HTMLResponse)
def doctor(request: Request) -> HTMLResponse:
    with session(request) as c:
        age = daemon_tick.heartbeat_age(c.db, c.clock)
        daemon = "never started" if age is None else f"last seen {int(age)} seconds ago"
        try:
            loader.load_for_planning(c.clock)
            ruleset = "current"
        except Exception:
            ruleset = "past its review date or unreadable: plan pages stay off"
        return render(
            c,
            "doctor.html",
            "Doctor",
            version=__version__,
            schema=migrate.current_version(c.db),
            daemon=daemon,
            daemon_stopped=daemon_tick.daemon_down(c.db, c.clock),
            endpoint=endpoint_status(c.app),
            search=search_status() if c.app.researcher is not None else "not set up",
            ruleset=ruleset,
            events=queries.safety_event_counts(c.db),
            unconfirmed=proposals.unconfirmed_llm_rows(c.db),
            assistant="set up" if c.app.llm is not None else "not set up",
        )
