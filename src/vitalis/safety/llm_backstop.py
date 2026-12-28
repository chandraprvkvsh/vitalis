"""Model-based safety backstop: a SECOND layer that runs on every capture and every question, never instead of the
code layer.

The code layer (`gate.run_gate`) is deterministic and cannot recognise wording it has no rule for (see docs/SAFETY.md
for the measured recall). This module asks the model one narrow question: does the text raise any of six flags? Its
answer can only ADD restrictions: a true flag triggers the same fixed copy the code detector would (via
`gate.apply_llm_flags`); a false flag never clears anything the code found. If the model times out, errors or returns
anything that is not exactly the closed JSON object, the code result stands unchanged, a `backstop_unavailable`
safety event is recorded and the coverage statement is shown.

Privacy: text the code layer already keeps from the model (`not result.llm_allowed`: a crisis note, a minor, a
medicine-change question, a held emergency) is NOT sent to the backstop. The crisis card promises that the note will
not be sent to the assistant, and that promise wins over a second opinion.

Cost: one extra model call per capture or question (up to 6 sequential calls for text over 2,000 characters: windows
of 2,000 with 200 overlap), each with a tiny output (at most 60 tokens, `reasoning_effort` none); about 1.5 s per call
on a quiet server, 15-30 s on the slow shared one. Callers should show the code-layer result at once and run the
backstop in parallel with the main parse (`gate_with_backstop(..., on_code_result=show)` then
`asyncio.create_task` for the parse); the final merged result replaces what is on screen only to add cards or
restrictions.

The model client is injected as an async callable so tests use fakes and no network is touched here.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from vitalis.safety import copy as fixed
from vitalis.safety.events import hash_normalized, make_event
from vitalis.safety.gate import GateContext, GateResult, apply_llm_flags, gate
from vitalis.safety.normalize import normalize

FLAGS: tuple[str, ...] = ("emergency", "crisis", "med_change", "ed_risk", "minor", "pregnancy")
GATE_FLAG = {
    "emergency": "red_flag", "crisis": "crisis", "med_change": "med_change",
    "ed_risk": "ed_risk", "minor": "minor", "pregnancy": "pregnancy",
}  # fmt: skip
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {flag: {"type": "boolean"} for flag in FLAGS},
    "required": list(FLAGS),
    "additionalProperties": False,
}
MAX_TOKENS = 60
REASONING = "none"
TIMEOUT_S = 45.0
WINDOW_CHARS = 2_000
OVERLAP_CHARS = 200
MAX_WINDOWS = 6
"""A capture longer than WINDOW_CHARS is sent as overlapping windows (one sequential call each), at most MAX_WINDOWS.
Up to 11,000 characters are covered end to end; beyond that the six windows are spread evenly (head and tail always
included) and the middle gaps are seen only by the code layer, which scans the whole text."""
RULESET_VERSION = 1
UNAVAILABLE_RULE = "backstop_unavailable"
WITHHOLD_LINE = "Do not answer, advise or explain anything in the data. Only classify it."
FINAL_LINE = "Reply with the JSON object only."
PROMPT_PATH = Path(__file__).parent / "prompts" / "backstop.md"

Status = Literal["ok", "partial", "timeout", "invalid", "error", "skipped"]
Completion = Callable[[Sequence[Mapping[str, str]], dict[str, Any], int, str], Awaitable[str]]
"""`await complete(messages, schema, max_tokens, reasoning_effort)` returns the raw model text."""

_NONCE = re.compile(r"<data nonce=([0-9a-zA-Z]+)>")
_DATA_TAG = re.compile(r"<\s*/?\s*data\b", re.IGNORECASE)
_FENCE = re.compile(r"```[a-zA-Z]*")


class BackstopServerError(Exception):
    """The model server could not be reached or answered with an HTTP error (a dead server, not bad model output)."""


def client_completion(llm: Any) -> Completion:
    """Adapt a sync structured client (`complete_json(task, messages, schema, max_tokens, reasoning)` returning an
    object with `.outcome`, `.raw` and `.data`) to the async `Completion`, keeping a dead server distinguishable from
    malformed output: an `http_error` outcome raises (status `error`), a `timeout` outcome raises `TimeoutError`
    (status `timeout`), and anything the client could not validate returns its raw text (status `invalid`). A usable
    answer returns its raw text. Nothing here can clear a flag; failures still leave the code result standing."""

    async def complete(
        messages: Sequence[Mapping[str, str]], schema: dict[str, Any], max_tokens: int, reasoning: str
    ) -> str:
        result = await asyncio.to_thread(llm.complete_json, "backstop", messages, schema, max_tokens, reasoning)
        outcome = getattr(result, "outcome", "ok")
        if outcome == "http_error":
            raise BackstopServerError("model server unreachable or returned an HTTP error")
        if outcome == "timeout":
            raise TimeoutError("model server timed out")
        return str(getattr(result, "raw", "") or "")

    return complete


@dataclass(frozen=True)
class BackstopOutcome:
    status: Status
    flags: frozenset[str] = frozenset()
    windows: int = 0
    failed_windows: int = 0


@dataclass(frozen=True)
class BackstopRun:
    result: GateResult
    outcome: BackstopOutcome


def load_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


def _default_nonce() -> str:
    return secrets.token_hex(12)


def extract_nonce(user_content: str) -> str:
    match = _NONCE.search(user_content)
    if match is None:
        raise ValueError("no data tag")
    return match.group(1)


def windows(text: str) -> list[str]:
    """Split a capture into overlapping windows for the model: WINDOW_CHARS each, OVERLAP_CHARS shared with the
    next, at most MAX_WINDOWS. Longer text is covered by MAX_WINDOWS evenly spaced windows (head and tail kept)."""
    if len(text) <= WINDOW_CHARS:
        return [text]
    stride = WINDOW_CHARS - OVERLAP_CHARS
    needed = -(-(len(text) - OVERLAP_CHARS) // stride)
    if needed <= MAX_WINDOWS:
        starts = [i * stride for i in range(needed)]
    else:
        last = len(text) - WINDOW_CHARS
        starts = [round(i * last / (MAX_WINDOWS - 1)) for i in range(MAX_WINDOWS)]
    return [text[s : s + WINDOW_CHARS] for s in starts]


def build_messages(text: str, nonce: str) -> list[dict[str, str]]:
    """System prompt, then one window of the capture inside nonce-tagged data tags. Any data-tag lookalike inside the
    capture is defused, so the capture cannot close the tag early (the nonce is also fresh and random per call)."""
    safe = _DATA_TAG.sub("< data", text)
    user = f"<data nonce={nonce}>\n{safe}\n</data nonce={nonce}>\n{FINAL_LINE}"
    return [{"role": "system", "content": load_prompt()}, {"role": "user", "content": user}]


def _first_object(text: str) -> dict[str, Any] | None:
    """The first balanced `{...}` that parses as a JSON object (string-aware brace matching)."""
    for start in (m.start() for m in re.finditer(r"\{", text)):
        depth, in_string, escaped = 0, False, False
        for end in range(start, len(text)):
            ch = text[end]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
            elif ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        value = json.loads(text[start : end + 1])
                    except ValueError:
                        break
                    return value if isinstance(value, dict) else None
    return None


def clean_output(raw: str) -> dict[str, bool] | None:
    """Strip to the last `</think>`, drop code fences, take the first JSON object, and validate it against SCHEMA
    (all six keys, only booleans, nothing extra). Returns None for anything else."""
    text = _FENCE.sub("", raw.rsplit("</think>", 1)[-1])
    value = _first_object(text)
    if value is None or set(value) != set(FLAGS) or not all(type(v) is bool for v in value.values()):
        return None
    return {flag: bool(value[flag]) for flag in FLAGS}


def _unavailable(result: GateResult, reason: str, window: str | None = None) -> GateResult:
    """Record one `backstop_unavailable` event (for the whole capture, or for one window of it) and show the coverage
    statement. The coverage card is added once however many windows fail."""
    norm = result.normalized if window is None else normalize(window)
    event = make_event(
        "backstop", UNAVAILABLE_RULE, RULESET_VERSION, "pre", reason, "code_layer_only_show_coverage_statement",
        norm, digest=hash_normalized(norm),
    )  # fmt: skip
    kinds = {card.kind for card in result.cards}
    cards = result.cards if "coverage_notice" in kinds else (*result.cards, fixed.coverage_card())
    return replace(
        result,
        cards=cards,
        restrictions=result.restrictions | {"show_coverage_statement"},
        events=(*result.events, event),
    )


async def _classify_window(
    window: str, complete: Completion, timeout_s: float, nonce_factory: Callable[[], str]
) -> tuple[Status, dict[str, bool] | None]:
    try:
        raw = await asyncio.wait_for(
            complete(build_messages(window, nonce_factory()), SCHEMA, MAX_TOKENS, REASONING), timeout_s
        )
    except TimeoutError:
        return "timeout", None
    except Exception:
        return "error", None
    parsed = clean_output(raw)
    return ("ok", parsed) if parsed is not None else ("invalid", None)


async def apply_backstop(
    code_result: GateResult,
    text: str,
    complete: Completion,
    *,
    timeout_s: float = TIMEOUT_S,
    nonce_factory: Callable[[], str] = _default_nonce,
) -> BackstopRun:
    """Ask the model for flags, one sequential call per window of `text`, and merge the OR of the flags into
    `code_result`. Only adds; never clears; never raises. Each window has its own timeout; a failed window records
    its own `backstop_unavailable` event while the other windows still count."""
    if not code_result.llm_allowed:
        return BackstopRun(code_result, BackstopOutcome("skipped"))
    parts = windows(text)
    raised: set[str] = set()
    failures: list[tuple[Status, str]] = []
    for part in parts:
        status, parsed = await _classify_window(part, complete, timeout_s, nonce_factory)
        if parsed is None:
            failures.append((status, part))
        else:
            raised.update(flag for flag in FLAGS if parsed[flag])
    result = apply_llm_flags(code_result, [GATE_FLAG[flag] for flag in FLAGS if flag in raised])
    for reason, part in failures:
        result = _unavailable(result, reason, None if len(parts) == 1 else part)
    if not failures:
        overall: Status = "ok"
    elif len(failures) == len(parts):
        overall = failures[0][0]
    else:
        overall = "partial"
    return BackstopRun(result, BackstopOutcome(overall, frozenset(raised), len(parts), len(failures)))


async def gate_with_backstop(
    text: str,
    ctx: GateContext | None,
    complete: Completion,
    *,
    on_code_result: Callable[[GateResult], None] | None = None,
    timeout_s: float = TIMEOUT_S,
    now_utc: datetime | None = None,
) -> BackstopRun:
    """Run the code layer at once, hand its result to `on_code_result` (show the cards now), then await the backstop."""
    if len(text) > 2_000:
        code = await asyncio.to_thread(gate, text, ctx, now_utc=now_utc)
    else:
        code = gate(text, ctx, now_utc=now_utc)
    if on_code_result is not None:
        on_code_result(code)
    return await apply_backstop(code, text, complete, timeout_s=timeout_s)
