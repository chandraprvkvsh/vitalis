"""Helpers shared by the route modules."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse

from vitalis.db import repo
from vitalis.safety.copy import Card
from vitalis.web import views
from vitalis.web.core import Form, Req, UserError, redirect, render, safe_next, session

__all__ = ["guarded", "plans_off_reason", "result_page"]


def plans_off_reason(db: sqlite3.Connection) -> str | None:
    """`minor` or `unconfirmed` when the plan pages must stay off (a minor signal, or no confirmed adult age band)."""
    row = repo.get_profile(db)
    if row is not None and row["llm_paused_reason"] == "possible_minor":
        return "minor"
    if row is None or not row["adult_confirmed"] or row["age_band"] in (None, "prefer_not"):
        return "unconfirmed"
    return None


def result_page(c: Req, cards: tuple[Card, ...], back: str, heading: str = "Saved") -> HTMLResponse:
    """Fixed safety cards after a write (for example a red-flag word in a quick log). Shown directly, not redirected."""
    return render(c, "result.html", heading, cards=views.safety_cards(cards, c.region), back=back)


def guarded(
    request: Request, form: Form, default_back: str, work: Callable[[Req], Any]
) -> HTMLResponse | RedirectResponse:
    """Run one state-changing action. A fixable problem (bad input) goes back to the page with a plain note."""
    with session(request) as c:
        back = safe_next(form.text("next"), default_back)
        try:
            outcome = work(c)
        except (ValueError, UserError) as exc:
            return redirect(c, back, str(exc), "error")
        except sqlite3.Error:
            return redirect(c, back, "That could not be saved. Nothing was changed.", "error")
        if isinstance(outcome, (HTMLResponse, RedirectResponse)):
            return outcome
        return redirect(c, back, "Saved.", "info")
