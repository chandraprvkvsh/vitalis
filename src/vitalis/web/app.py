"""The FastAPI app factory. Bound to 127.0.0.1 by `serve`; every request passes the security middleware first.

Pattern adapted from Momentum's web/app.py (see REUSE.md).
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from vitalis import paths
from vitalis.clock import SystemClock
from vitalis.config import ConfigError, LLMSettings, load_llm_settings
from vitalis.db import connection, migrate
from vitalis.interfaces import Clock, Notifier
from vitalis.llm.client import LLMClient, db_recorder
from vitalis.llm.tasks import backstop_completion
from vitalis.safety.llm_backstop import Completion
from vitalis.search.adapter import Researcher
from vitalis.timeutil.zones import current_zone
from vitalis.web.bodycap import BodyCap
from vitalis.web.core import HERE, AppContext, render, session
from vitalis.web.routes import (
    appearance,
    appointments,
    ask,
    doctor,
    health,
    log,
    notifications,
    plans,
    profile,
    reminders,
    safety_check,
    safety_page,
    settings,
    summaries,
    today,
    trends,
    voice,
)
from vitalis.web.security import SecurityMiddleware, csrf_guard

__all__ = ["DEFAULT_PORT", "create_app"]

DEFAULT_PORT = 8765
IMPORT_CAP = 65 * 1024 * 1024
FORM_CAP = 2 * 1024 * 1024


def _build_llm(db_path: Path, llm_settings: LLMSettings | None) -> Any | None:
    if llm_settings is None or not llm_settings.base_url or not llm_settings.model:
        return None
    local = threading.local()

    def conn() -> sqlite3.Connection:
        if getattr(local, "db", None) is None:
            local.db = connection.connect(db_path)
        db: sqlite3.Connection = local.db
        return db

    return LLMClient.from_settings(llm_settings, recorder=db_recorder(conn))


def _build_researcher() -> Researcher | None:
    from vitalis.search.adapter import VerifiedSearchResearcher, verified_search_available
    from vitalis.search.native import build_researcher

    return build_researcher() or (VerifiedSearchResearcher() if verified_search_available() else None)


def create_app(
    *,
    db_path: Path | None = None,
    clock: Clock | None = None,
    llm: Any | None = None,
    backstop: Completion | None = None,
    researcher: Researcher | None = None,
    port: int = DEFAULT_PORT,
    default_tz: str | None = None,
    backups_dir: Path | None = None,
    config_path: Path | None = None,
    llm_settings: LLMSettings | None = None,
    notifiers: Sequence[Notifier] | None = None,
    production: bool = False,
) -> FastAPI:
    """Create the app. Tests pass a FakeClock, an in-process fake LLM and a fake researcher.

    With `production=True` (what `vitalis serve` uses) the LLM client, the second-layer backstop and the search
    adapter are built from the environment; otherwise only what the caller passes is used.
    """
    target = db_path or paths.db_path()
    backups = backups_dir or paths.backups_dir()
    if production and llm_settings is None:
        try:
            llm_settings = load_llm_settings()
        except ConfigError:
            llm_settings = LLMSettings()
    if production and llm is None:
        llm = _build_llm(target, llm_settings)
    if production and llm is not None and backstop is None:
        backstop = backstop_completion(llm)
    if production and researcher is None:
        researcher = _build_researcher()
    if notifiers is None:  # tests get none, so the test button never reaches a real desktop
        from vitalis.daemon.loop import default_notifiers

        notifiers = default_notifiers() if production else ()
    boot = connection.connect(target, harden_dir=production)
    try:
        migrate.migrate(boot, backups_dir=backups)
    finally:
        boot.close()
    ctx = AppContext(
        db_path=target,
        clock=clock or SystemClock(),
        port=port,
        default_tz=default_tz or current_zone(),
        backups_dir=backups,
        config_path=config_path or paths.config_file(),
        llm=llm,
        backstop=backstop,
        researcher=researcher,
        llm_settings=llm_settings,
        notifiers=notifiers,
    )
    app = FastAPI(title="Vitalis", docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(csrf_guard)])
    app.state.ctx = ctx
    app.add_middleware(
        BodyCap,
        rules={
            "/settings/import": IMPORT_CAP,
            "/log/capture": FORM_CAP,
            "/profile/intake": FORM_CAP,
            "/voice/chips": FORM_CAP,
            "/voice/capture": FORM_CAP,
            safety_check.PATH: safety_check.BODY_CAP,
        },  # /voice itself counts its own bytes (5 MB) while it streams the body
    )
    app.add_middleware(SecurityMiddleware, port=port)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    for module in (
        today,
        log,
        profile,
        plans,
        trends,
        ask,
        reminders,
        appointments,
        summaries,
        settings,
        appearance,
        notifications,
        doctor,
        health,
        safety_page,
        safety_check,
        voice,
    ):
        app.include_router(module.router)

    @app.exception_handler(StarletteHTTPException)
    async def errors(request: Request, exc: StarletteHTTPException) -> HTMLResponse | PlainTextResponse:
        if exc.status_code == 404:
            with session(request) as c:
                return render(c, "error.html", "Not found", status=404)
        return PlainTextResponse(str(exc.detail), status_code=exc.status_code)

    return app
