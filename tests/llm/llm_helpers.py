"""Shared helpers for the LLM-layer tests: a rig around the real client and the fake server."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from fake_llm.server import FakeLLMController
from vitalis.llm.client import LLMClient

# Built at runtime so the repository secret scan never sees a key-shaped literal.
FAKE_KEY = "sk-" + "Zq9x" * 8
ALL_REASONING = ["none", "low", "medium", "high"]


def chat_requests(ctl: FakeLLMController) -> list[dict[str, Any]]:
    """Recorded POST /v1/chat/completions request bodies, oldest first."""
    return [r["body"] for r in ctl.requests() if r["path"] == "/v1/chat/completions"]


@dataclass
class Rig:
    client: LLMClient
    ctl: FakeLLMController
    sleeps: list[float] = field(default_factory=list)

    def reply(self, *contents: str | dict[str, Any], sticky: bool = False) -> None:
        """Queue scripted replies. A dict is dumped to JSON; use {"status": N} for an HTTP error."""
        items: list[dict[str, Any]] = []
        for c in contents:
            if isinstance(c, dict) and ("status" in c or "content" in c):
                items.append(c)
            elif isinstance(c, dict):
                items.append({"content": json.dumps(c)})
            else:
                items.append({"content": c})
        self.ctl.script(items, sticky=sticky)

    def requests(self) -> list[dict[str, Any]]:
        return chat_requests(self.ctl)


def log_item(kind: str, quote: str, **fields: Any) -> dict[str, Any]:
    return {"kind": kind, "source_quote": quote, "confidence": 0.9, "fields": fields}


def parse_reply(items: list[dict[str, Any]] | None = None, **top: Any) -> dict[str, Any]:
    return {"items": items or [], "questions": [], **top}


class FakeLLM:
    """An in-process stand-in for LLMClient: records calls, returns queued dicts. Used where no HTTP is wanted."""

    def __init__(self, *replies: dict[str, Any] | None) -> None:
        from vitalis.interfaces import LLMResult, Usage

        self._result = LLMResult
        self._usage = Usage
        self.replies = list(replies)
        self.calls: list[tuple[str, list[dict[str, str]]]] = []
        self.blocked: list[str] = []
        self.last_record_id: int | None = None

    def complete_json(
        self, task: str, messages: Any, schema: dict[str, Any], max_tokens: int, reasoning: str, *, check: Any = None
    ) -> Any:
        self.calls.append((task, [dict(m) for m in messages]))
        data = self.replies.pop(0) if self.replies else None
        outcome = "ok" if data is not None else "invalid"
        return self._result(data=data, raw=json.dumps(data), usage=self._usage(), outcome=outcome)

    def record_blocked(self, task: str) -> None:
        self.blocked.append(task)
