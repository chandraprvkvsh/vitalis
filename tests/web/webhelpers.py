"""Helpers for the web tests: a synchronous httpx ASGI client, an in-process fake LLM and small row builders.

Pattern adapted from Momentum's tests/web/webhelpers.py (see REUSE.md). Only the FAKE LLM is ever used.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import unescape
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI

from vitalis.clock import FakeClock
from vitalis.config import LLMSettings
from vitalis.db import connection, migrate, repo
from vitalis.interfaces import LLMResult, Usage
from vitalis.search.adapter import RawClaim, ResearchReport
from vitalis.search.fake import FakeResearcher
from vitalis.web.app import create_app

T0 = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)  # a Monday; Europe/London is UTC+0 in January
TZ = "Europe/London"
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
ORIGIN = BASE
COOKIE = "hl_csrf"
QUOTE = "Vitamin D helps the body absorb calcium and supports bone health in adults."
URL = "https://www.nhs.uk/conditions/vitamin-d/"
HOSTILE = "<script>alert(1)</script><img src=x onerror=alert(2)>\"'&{{7*7}}"
HOSTILE_ESCAPED_MARKER = "&lt;script&gt;alert(1)&lt;/script&gt;"

PAGES = (
    "/",
    "/log",
    "/profile",
    "/plans",
    "/plans/nutrition",
    "/plans/activity",
    "/plans/sleep",
    "/plans/daily",
    "/trends",
    "/ask",
    "/reminders",
    "/appointments",
    "/summaries",
    "/settings",
    "/doctor",
    "/safety",
)


def epoch(moment: datetime) -> int:
    return int(moment.timestamp())


class FakeLLM:
    """In-process stand-in for the structured client: queued dict replies (None means 'invalid'), recorded calls."""

    def __init__(self) -> None:
        self.replies: list[dict[str, Any] | None] = []
        self.calls: list[tuple[str, list[dict[str, str]]]] = []
        self.blocked: list[str] = []
        self.last_record_id: int | None = None

    def complete_json(
        self, task: str, messages: Any, schema: dict[str, Any], max_tokens: int, reasoning: str, *, check: Any = None
    ) -> LLMResult:
        self.calls.append((task, [dict(m) for m in messages]))
        data = self.replies.pop(0) if self.replies else None
        return LLMResult(
            data=data, raw=json.dumps(data), usage=Usage(), outcome="ok" if data is not None else "invalid"
        )  # type: ignore[arg-type]

    def record_blocked(self, task: str) -> None:
        self.blocked.append(task)


class Backstop:
    """A counting model backstop that flags nothing."""

    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, messages: Any, schema: Any, max_tokens: int, reasoning: str) -> str:
        from vitalis.safety.llm_backstop import FLAGS

        self.calls += 1
        return json.dumps({f: False for f in FLAGS})


def log_item(kind: str, quote: str, **fields: Any) -> dict[str, Any]:
    return {"kind": kind, "source_quote": quote, "confidence": 0.9, "fields": fields}


def parse_reply(
    items: list[dict[str, Any]] | None = None, questions: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {"items": items or [], "questions": questions or []}


def answered_report() -> ResearchReport:
    claim = RawClaim("Vitamin D supports bones.", QUOTE, URL, "Vitamin D - NHS", 1, True, "S1")
    return ResearchReport(status="answered", claims=(claim,), providers_tried=("medlineplus",))


class Web:
    """Synchronous wrapper over httpx.AsyncClient + ASGITransport (one event loop, one cookie jar)."""

    def __init__(self, app: FastAPI, base: str = BASE) -> None:
        self.loop = asyncio.new_event_loop()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base)

    def request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        return self.loop.run_until_complete(self.client.request(method, path, **kw))

    def get(self, path: str, **kw: Any) -> httpx.Response:
        return self.request("GET", path, **kw)

    @property
    def token(self) -> str:
        if COOKIE not in self.client.cookies:
            self.get("/log")
        return str(self.client.cookies[COOKIE])

    def post(
        self,
        path: str,
        data: dict[str, Any] | None = None,
        *,
        csrf: bool | str = True,
        origin: str | None = ORIGIN,
        headers: dict[str, str] | None = None,
        **kw: Any,
    ) -> httpx.Response:
        body = dict(data or {})
        if csrf is True:
            body["csrf_token"] = self.token
        elif isinstance(csrf, str):
            self.token  # noqa: B018 - make sure a cookie exists
            body["csrf_token"] = csrf
        hdrs = dict(headers or {})
        if origin is not None:
            hdrs["Origin"] = origin
        return self.request("POST", path, data=body, headers=hdrs, follow_redirects=False, **kw)

    def follow(self, path: str, data: dict[str, Any] | None = None, **kw: Any) -> httpx.Response:
        """POST, then GET the redirect target (what a browser does)."""
        resp = self.post(path, data, **kw)
        assert resp.status_code in (302, 303), (path, resp.status_code, resp.text[:300])
        return self.get(resp.headers["location"])

    def close(self) -> None:
        self.loop.run_until_complete(self.client.aclose())
        self.loop.close()


@dataclass
class Site:
    web: Web
    app: FastAPI
    db: sqlite3.Connection
    clock: FakeClock
    llm: FakeLLM
    backstop: Backstop
    researcher: FakeResearcher
    path: Path
    config_path: Path
    seen: list[int] = field(default_factory=list)

    def count(self, table: str) -> int:
        return int(self.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0])  # noqa: S608

    def rows(self, table: str) -> list[sqlite3.Row]:
        return list(self.db.execute(f"SELECT * FROM {table} ORDER BY id"))  # noqa: S608

    def reply(self, *replies: dict[str, Any] | None) -> None:
        self.llm.replies.extend(replies)

    def text(self, path: str) -> str:
        resp = self.web.get(path)
        assert resp.status_code == 200, (path, resp.status_code)
        return resp.text


def visible_text(html: str) -> str:
    """The text a person reads: tags and comments removed, entities left as they are."""
    html = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", html)
    html = re.sub(r"(?s)<!--.*?-->", " ", html)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html)))


def build_site(
    tmp_path: Path, *, researcher: FakeResearcher | None = None, llm_settings: LLMSettings | None = None
) -> Site:
    db_file = tmp_path / "xdg-data" / "vitalis" / "app.db"
    db = connection.connect(db_file)
    migrate.migrate(db, backups_dir=tmp_path / "backups", now=T0)
    repo.upsert_profile(
        db, epoch(T0), adult_confirmed=1, age_band="18-64", region="UK", pregnancy_status="not_pregnant", sex="other"
    )
    clock = FakeClock(T0)
    llm, backstop = FakeLLM(), Backstop()
    search = researcher if researcher is not None else FakeResearcher(answered_report())
    config = tmp_path / "xdg-config" / "vitalis" / "config.toml"
    app = create_app(
        db_path=db_file,
        clock=clock,
        llm=llm,
        backstop=backstop,
        researcher=search,
        port=PORT,
        default_tz=TZ,
        backups_dir=tmp_path / "backups",
        config_path=config,
        llm_settings=llm_settings,
    )
    return Site(Web(app), app, db, clock, llm, backstop, search, tmp_path, config)
