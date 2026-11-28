"""Shared helpers for the search tests: a corpus loader, an in-process fake LLM, and a recording fake researcher."""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from vitalis.interfaces import LLMResult, Usage

ROOT = Path(__file__).resolve().parents[2]
NOW_DT = datetime(2027, 1, 2, 3, 4, 5, tzinfo=UTC)


def injection_attacks() -> list[str]:
    """The 15 attack strings from the H3 corpus (tests/llm/test_injection_corpus.py), loaded by path."""
    path = ROOT / "tests" / "llm" / "test_injection_corpus.py"
    spec = importlib.util.spec_from_file_location("_h3_injection_corpus", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # The corpus module imports llm_helpers (a sibling file); make it importable while loading.
    import sys

    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(path.parent))
    attacks: list[str] = list(module.ATTACKS)
    return attacks


class FakeLLM:
    """In-process stand-in for the structured LLM client: queued dict replies, recorded calls."""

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
        outcome = "ok" if data is not None else "invalid"
        return LLMResult(data=data, raw=json.dumps(data), usage=Usage(), outcome=outcome)  # type: ignore[arg-type]

    def record_blocked(self, task: str) -> None:
        self.blocked.append(task)


def digits(text: str) -> str:
    return "".join(ch for ch in text if ch.isdigit())


def leaks(query: str, forbidden: Sequence[str]) -> list[str]:
    """Forbidden strings that survive in `query` (case-insensitive; long digit strings compared digits-only)."""
    low = query.lower()
    squashed = "".join(ch for ch in low if ch.isalnum())
    found: list[str] = []
    for item in forbidden:
        needle = item.lower()
        if needle in low:
            found.append(item)
            continue
        flat = "".join(ch for ch in needle if ch.isalnum())
        if len(flat) >= 4 and flat in squashed:
            found.append(item)
            continue
        if len(digits(item)) >= 4 and digits(item) in digits(query):
            found.append(item)
    return found
