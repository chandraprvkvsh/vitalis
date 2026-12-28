# ruff: noqa: E501
"""Helpers for the plan reword wrapper tests (phase H17): a stand-in LLM and small builders."""

from __future__ import annotations

import json
from typing import Any

from vitalis.interfaces import LLMResult, Usage
from vitalis.llm.tasks import Tasks
from vitalis.plans.gates import AllergenProfile, Known, build_allergen_profile


class FakeLLM:
    """Records calls and returns queued dicts (None means 'model unavailable')."""

    def __init__(self, *replies: dict[str, Any] | None) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, list[dict[str, str]]]] = []
        self.blocked: list[str] = []
        self.last_record_id: int | None = None

    def complete_json(
        self, task: str, messages: Any, schema: dict[str, Any], max_tokens: int, reasoning: str, *, check: Any = None
    ) -> LLMResult:
        self.calls.append((task, [dict(m) for m in messages]))
        data = self.replies.pop(0) if self.replies else None
        return LLMResult(data=data, raw=json.dumps(data), usage=Usage(), outcome="ok" if data is not None else "invalid")

    def record_blocked(self, task: str) -> None:
        self.blocked.append(task)


def tasks_for(llm: FakeLLM) -> Tasks:
    return Tasks(llm)  # type: ignore[arg-type]


def reply(pairs: list[tuple[str, str]], **top: Any) -> dict[str, Any]:
    return {"items": [{"id": i, "text": t} for i, t in pairs], **top}


def identity(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    return reply(pairs)


def allergens(*notes: str) -> AllergenProfile:
    if not notes:
        return build_allergen_profile(Known.none_stated())
    return build_allergen_profile(Known.provided(tuple(notes)))
