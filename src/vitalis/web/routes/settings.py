"""Settings: quiet hours, nudge budget, reminder label opt-in, the assistant endpoint (host masked, never the
key), search status, export and import, and forget everything (typed phrase)."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.responses import Response

from vitalis.config import LLMSettings
from vitalis.daemon import budget
from vitalis.db import repo, sticky
from vitalis.services import export as svc_export
from vitalis.services import profile as svc_profile
from vitalis.services import timeline as svc_timeline
from vitalis.web import writers
from vitalis.web.core import AppContext, FormData, Req, UserError, redirect, render, session
from vitalis.web.routes.ask import search_status
from vitalis.web.routes.common import guarded
from vitalis.web.routes.today import quiet_settings

router = APIRouter()
NUDGE_FLAGS = ("nudge_log_today", "nudge_weekly_summary", "nudge_daily_actions")
MAX_IMPORT_BYTES = 64 * 1024 * 1024


def mask_host(base_url: str | None) -> str:
    """`http://llm.internal.example:8080/v1` -> `http://l***.example:8080`. Never the full host, never a path or key."""
    if not base_url:
        return "not set"
    parts = urlsplit(base_url)
    host = parts.hostname or ""
    if not host:
        return "set (not shown)"
    last = host.rsplit(".", 1)[1] if "." in host else ""
    masked = f"{host[0]}***" + (f".{last}" if last else "")
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme or 'http'}://{masked}{port}"


def endpoint_status(app: AppContext) -> dict[str, str]:
    cfg: LLMSettings | None = app.llm_settings
    if cfg is None or not cfg.base_url:
        return {"host": "not set", "model": "not set", "key": "not set"}
    return {
        "host": mask_host(cfg.base_url),
        "model": cfg.model or "not set",
        "key": "set (never shown)" if cfg.api_key else "not set",
    }


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request) -> HTMLResponse:
    with session(request) as c:
        cfg = quiet_settings(c)
        flags = {k: repo.get_setting(c.db, k, False) is True for k in NUDGE_FLAGS}
        return render(
            c,
            "settings.html",
            "Settings",
            quiet_start=cfg.quiet_start,
            quiet_end=cfg.quiet_end,
            budget=budget.nudge_budget(c.db),
            budget_max=budget.NUDGE_BUDGET_MAX,
            flags=flags,
            show_label=repo.get_setting(c.db, "reminder_show_label", False) is True,
            endpoint=endpoint_status(c.app),
            search=search_status() if c.app.researcher is not None else "not set up",
            phrase=repo.FORGET_PHRASE,
            ed_caution=sticky.ed_active(c.db, c.now_utc),
            ed_clear_after=sticky.ed_state(c.db, c.now_utc).clear_after_utc,
            ed_phrase=svc_profile.ED_CLEAR_PHRASE,
            ed_days=svc_profile.ED_CLEAR_COOL_OFF_DAYS,
        )


@router.post("/settings/quiet-hours")
def quiet_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> None:
        try:
            writers.save_quiet_hours(
                c.app.config_path, form.need("start", "the start time"), form.need("end", "the end time")
            )
        except OSError as exc:
            raise UserError("The setting could not be saved.") from exc

    return guarded(request, form, "/settings", work)


@router.post("/settings/nudges")
def nudges_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> None:
        value = form.integer("budget", "The daily limit")
        if value is not None:
            if not 0 <= value <= budget.NUDGE_BUDGET_MAX:
                raise UserError(f"The daily limit is 0 to {budget.NUDGE_BUDGET_MAX}. It can be lowered, never raised.")
            writers.set_user_setting(c.db, c.now_utc, "nudge_budget", value)
        writers.set_user_setting(c.db, c.now_utc, "reminder_show_label", form.flag("show_label"))
        for key in NUDGE_FLAGS:
            writers.set_user_setting(c.db, c.now_utc, key, form.flag(key))

    return guarded(request, form, "/settings", work)


_TIMELINE = {"csv": ("text/csv; charset=utf-8", "vitalis-timeline.csv"), "md": ("text/markdown; charset=utf-8", "vitalis-timeline.md")}  # noqa: E501


@router.get("/settings/export/timeline.{ext}")
def export_timeline(request: Request, ext: str) -> Response:
    """Read-only download of the logged timeline (CSV is formula-safe). GET changes nothing."""
    if ext not in _TIMELINE:
        raise HTTPException(404)
    media, name = _TIMELINE[ext]
    with session(request) as c:
        body = svc_timeline.render(c.db, ext)
    return Response(
        body,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
    )


@router.post("/settings/export")
def export_post(request: Request, form: FormData) -> Response:
    with session(request) as c:
        tmp = Path(tempfile.mkdtemp(prefix="vitalis-export-"))
        try:
            path = svc_export.export_json(c.db, tmp / "export.json", now_utc=c.now_utc)
            data = path.read_bytes()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return Response(
            data,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="vitalis-export.json"', "Cache-Control": "no-store"},
        )


@router.post("/settings/import")
def import_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> RedirectResponse:
        upload = form.files.get("file")
        if upload is None:
            raise UserError("Choose an export file first.")
        data = upload.file.read(MAX_IMPORT_BYTES + 1)
        if len(data) > MAX_IMPORT_BYTES:
            raise UserError("That file is too large.")
        tmp = Path(tempfile.mkdtemp(prefix="vitalis-import-"))
        try:
            path = tmp / "import.json"
            path.write_bytes(data)
            path.chmod(0o600)
            try:
                payload: Any = svc_export.read_export(path)
                rows = svc_export.import_data(c.db, payload, now_utc=c.now_utc)
            except (svc_export.ExportError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                raise UserError(f"The file was not imported: {exc}") from exc
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return redirect(c, "/settings", f"Imported {rows} rows.", "info")

    return guarded(request, form, "/settings", work)


@router.post("/settings/ed-caution/request")
def ed_request_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> None:
        try:
            svc_profile.request_ed_caution_clear(c.db, c.now_utc, typed=form.raw("phrase") or "")
        except ValueError as exc:
            raise UserError(str(exc)) from exc

    return guarded(request, form, "/settings", work)


@router.post("/settings/ed-caution/confirm")
def ed_confirm_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> None:
        try:
            svc_profile.confirm_ed_caution_clear(c.db, c.now_utc, typed=form.raw("phrase") or "")
        except ValueError as exc:
            raise UserError(str(exc)) from exc

    return guarded(request, form, "/settings", work)


@router.post("/settings/forget")
def forget_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> None:
        phrase = form.raw("phrase") or ""
        if phrase != repo.FORGET_PHRASE:
            raise UserError(f"Nothing was deleted. Type {repo.FORGET_PHRASE} exactly to confirm.")
        svc_export.forget(c.db, confirm=phrase, backups_dir=c.app.backups_dir)

    return guarded(request, form, "/settings", work)
