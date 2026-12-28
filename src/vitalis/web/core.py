"""Shared web plumbing: application context, per-request session, rendering, flash messages and form reading.

Pattern adapted from Momentum's web/core.py (see REUSE.md). The web layer reads display data through
`queries.py` and writes only through `vitalis.services` (plus the three small writers in `writers.py` that no
service covers yet).
"""

from __future__ import annotations

import secrets
import sqlite3
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import jinja2
from fastapi import Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.datastructures import UploadFile

from vitalis.clock import Clock
from vitalis.config import LLMSettings
from vitalis.daemon import tick as daemon_tick
from vitalis.db import connection, repo
from vitalis.interfaces import LLMResult, Notifier, Usage
from vitalis.llm.tasks import Tasks
from vitalis.safety import copy as safety_copy
from vitalis.safety.llm_backstop import Completion
from vitalis.search.adapter import Researcher
from vitalis.services import profile as svc_profile
from vitalis.services.profile import default_region
from vitalis.timeutil.zones import utc_to_local
from vitalis.web import copy as web_copy
from vitalis.web import theme
from vitalis.web.security import csrf_token

__all__ = ["ENV", "AppContext", "Form", "FormData", "Req", "UserError", "redirect", "render", "safe_next", "session"]

NAV = (
    ("/", "Today"),
    ("/log", "Log"),
    ("/profile", "Profile"),
    ("/plans", "Plans"),
    ("/trends", "Trends"),
    ("/ask", "Ask"),
    ("/reminders", "Reminders"),
    ("/appointments", "Appointments"),
    ("/summaries", "Summaries"),
    ("/settings", "Settings"),
    ("/doctor", "Doctor"),
    ("/safety", "Safety"),
)
MAX_FLASH = 200
MAX_FLASH_TEXT = 300
HERE = Path(__file__).resolve().parent

ENV = jinja2.Environment(
    loader=jinja2.FileSystemLoader(HERE / "templates"),
    autoescape=jinja2.select_autoescape(["html"], default_for_string=True, default=True),
    undefined=jinja2.StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


class UserError(Exception):
    """A problem the person can fix (bad input). The message is fixed or service text and is shown as a note."""


class _NoModel:
    """Stands in for the assistant when none is configured: every call reports 'no usable reply'."""

    last_record_id: int | None = None

    def complete_json(
        self, task: str, messages: Any, schema: dict[str, Any], max_tokens: int, reasoning: str, *, check: Any = None
    ) -> LLMResult:
        return LLMResult(data=None, raw="", usage=Usage(), outcome="http_error")

    def record_blocked(self, task: str) -> None:
        return None


@dataclass
class AppContext:
    """Process-wide settings of one app instance. Tests pass a FakeClock, a fake LLM and a fake researcher."""

    db_path: Path
    clock: Clock
    port: int
    default_tz: str
    backups_dir: Path
    config_path: Path
    llm: Any | None = None
    backstop: Completion | None = None
    researcher: Researcher | None = None
    llm_settings: LLMSettings | None = None
    notifiers: Sequence[Notifier] = ()
    flash: dict[str, dict[str, Any]] = field(default_factory=dict)
    pending_asks: dict[str, dict[str, Any]] = field(default_factory=dict)
    batch_questions: dict[str, tuple[Mapping[str, Any], ...]] = field(default_factory=dict)
    batch_route_cards: dict[str, tuple[Any, ...]] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def put_flash(self, kind: str, text: str, **extra: Any) -> str:
        token = secrets.token_urlsafe(9)
        with self.lock:
            while len(self.flash) >= MAX_FLASH:
                self.flash.pop(next(iter(self.flash)))
            self.flash[token] = {"kind": kind, "text": text[:MAX_FLASH_TEXT], **extra}
        return token

    def pop_flash(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        with self.lock:
            return self.flash.pop(token, None)


@dataclass
class Req:
    """What a route needs: the open connection, the clock reading, the zone and the app context."""

    request: Request
    app: AppContext
    db: sqlite3.Connection
    now: datetime
    tz: str

    @property
    def now_utc(self) -> int:
        return int(self.now.timestamp())

    @property
    def today(self) -> date:
        return utc_to_local(self.now, self.tz).date()

    @property
    def clock(self) -> Clock:
        return self.app.clock

    @property
    def region(self) -> str:
        row = repo.get_profile(self.db)
        if row is None:
            return default_region(self.app.config_path)
        return safety_copy.normalize_region(row["region"])

    def tasks(self) -> Tasks:
        """`Tasks` for this request. With no assistant configured the stand-in reports 'no usable reply', so the
        code safety gate still runs first and nothing is ever suggested."""
        llm = self.app.llm if self.app.llm is not None else _NoModel()
        return svc_profile.make_tasks(self.db, llm, backstop=self.app.backstop, now_utc=self.now_utc)


@contextmanager
def session(request: Request) -> Iterator[Req]:
    """One connection per request, opened and closed in the thread that serves it."""
    app: AppContext = request.app.state.ctx
    db = connection.connect(app.db_path)
    try:
        now = app.clock.now_utc()
        current = repo.get_setting(db, "current_tz", None)
        tz = current if isinstance(current, str) and current else app.default_tz
        yield Req(request, app, db, now, tz)
    finally:
        db.close()


class Form:
    """Submitted form values. `raw` keeps the exact text (labs are stored as printed); `text` trims and drops blanks."""

    def __init__(self, items: Sequence[tuple[str, Any]]) -> None:
        self.values: dict[str, list[str]] = {}
        self.files: dict[str, UploadFile] = {}
        for key, value in items:
            if isinstance(value, UploadFile):
                self.files[key] = value
            elif isinstance(value, str):
                self.values.setdefault(key, []).append(value)

    def raw(self, name: str) -> str | None:
        found = self.values.get(name)
        return found[0] if found and found[0] != "" else None

    def text(self, name: str) -> str | None:
        value = self.raw(name)
        return value.strip() or None if value is not None else None

    def need(self, name: str, what: str) -> str:
        value = self.text(name)
        if value is None:
            raise UserError(f"Please fill in {what}.")
        return value

    def all(self, name: str) -> list[str]:
        return [v.strip() for v in self.values.get(name, []) if v.strip()]

    def flag(self, name: str) -> bool:
        return name in self.values

    def integer(self, name: str, what: str) -> int | None:
        value = self.text(name)
        if value is None:
            return None
        if not value.lstrip("-").isdigit():
            raise UserError(f"{what} needs a whole number.")
        return int(value)


async def read_form(request: Request) -> Form:
    form = await request.form()
    return Form(list(form.multi_items()))


FormData = Annotated[Form, Depends(read_form)]


def safe_next(target: str | None, default: str) -> str:
    """Only same-site relative paths may be redirected to."""
    if (
        not target
        or not target.startswith("/")
        or target.startswith("//")
        or "\\" in target
        or "\n" in target
        or "\r" in target
        or len(target) > 300
        or "<" in target
        or ">" in target
        or '"' in target
    ):
        return default
    return target


def redirect(c: Req, url: str, text: str | None = None, kind: str = "info", **extra: Any) -> RedirectResponse:
    """303 to `url` (post, redirect, get). A message travels in the app's short-lived flash store."""
    if text is not None or extra:
        parts = urlsplit(url)
        query = [(k, v) for k, v in parse_qsl(parts.query) if k != "flash"]
        query.append(("flash", c.app.put_flash(kind, text or "", **extra)))
        url = urlunsplit(("", "", parts.path, urlencode(query), parts.fragment))
    return RedirectResponse(url, status_code=303)


def render(c: Req, template: str, title: str, status: int = 200, **ctx: Any) -> HTMLResponse:
    nav_path = c.request.url.path
    flash = ctx.pop("flash", None)
    if flash is None:
        flash = c.app.pop_flash(c.request.query_params.get("flash"))
    prefs = theme.load_prefs(c.db)
    ui = {
        "theme": prefs.theme,
        "density": prefs.density,
        "text": prefs.text,
        "motion": prefs.motion,
        "shortcuts": prefs.shortcuts,
        "scheme": {"light": "light", "dark": "dark", "contrast": "dark"}.get(prefs.theme, "light dark"),
        "version": theme.etag(theme.render_css(prefs)).strip('"'),
    }
    page = ENV.get_template(template).render(
        title=title,
        ui=ui,
        nav=[(href, label, href == nav_path or (href != "/" and nav_path.startswith(href))) for href, label in NAV],
        csrf_token=csrf_token(c.request),
        daemon_down=daemon_tick.daemon_down(c.db, c.app.clock),
        copy=web_copy.COPY,
        coverage=safety_copy.COVERAGE_STATEMENT,
        flash=flash,
        **ctx,
    )
    return HTMLResponse(page, status_code=status)
