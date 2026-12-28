"""Shared helpers for the services integration tests: dates, an in-process fake LLM, scripted parse replies."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from vitalis.clock import FakeClock
from vitalis.db import connection, migrate, repo
from vitalis.interfaces import LLMResult, Usage
from vitalis.llm.tasks import Tasks
from vitalis.safety.llm_backstop import FLAGS

T0 = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)  # a Monday; Europe/London is UTC+0 in January
TZ = "Europe/London"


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
    """A counting model backstop. `Backstop(crisis=True)` raises that flag on every text it is shown."""

    def __init__(self, **flags: bool) -> None:
        self.flags = {f: False for f in FLAGS} | flags
        self.calls = 0

    async def __call__(self, messages: Any, schema: Any, max_tokens: int, reasoning: str) -> str:
        self.calls += 1
        return json.dumps(self.flags)


def log_item(kind: str, quote: str, **fields: Any) -> dict[str, Any]:
    return {"kind": kind, "source_quote": quote, "confidence": 0.9, "fields": fields}


def parse_reply(items: list[dict[str, Any]] | None = None, questions: list[dict[str, Any]] | None = None,
                **top: Any) -> dict[str, Any]:  # fmt: skip
    return {"items": items or [], "questions": questions or [], **top}


@dataclass
class Env:
    conn: sqlite3.Connection
    clock: FakeClock
    llm: FakeLLM
    tasks: Tasks
    backstop: Backstop | None = None
    seen: list[int] = field(default_factory=list)

    @property
    def now_utc(self) -> int:
        return epoch(self.clock.now_utc())

    def reply(self, *replies: dict[str, Any] | None) -> None:
        self.llm.replies.extend(replies)

    def count(self, table: str) -> int:
        return int(self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])  # noqa: S608

    def rows(self, table: str, **where: Any) -> list[sqlite3.Row]:
        return repo.list_rows(self.conn, table, where=where)

    def dump(self, *tables: str) -> list[tuple[Any, ...]]:
        out: list[tuple[Any, ...]] = []
        for t in tables:
            out.extend(tuple(r) for r in self.conn.execute(f"SELECT * FROM {t} ORDER BY 1"))  # noqa: S608
        return out


def build_env(tmp_path: Path, *, backstop: Backstop | None = None) -> Env:
    from vitalis.services import profile as svc_profile

    conn = connection.connect(tmp_path / "data" / "app.db")
    migrate.migrate(conn, backups_dir=tmp_path / "data" / "backups", now=T0)
    repo.upsert_profile(conn, epoch(T0), adult_confirmed=1, region="UK", pregnancy_status="not_pregnant")
    llm = FakeLLM()
    tasks = svc_profile.make_tasks(conn, llm, backstop=backstop)  # type: ignore[arg-type]
    return Env(conn, FakeClock(T0), llm, tasks, backstop)
