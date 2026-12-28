"""`POST /api/v1/safety/check`: the assistant asks whether a text may go to, or come from, a health answer.

Auth is the one scheme this app has: the Host allowlist, the Origin check and the double-submit CSRF header, all
enforced before routing (SecurityMiddleware, `csrf_guard`). Nothing is added. The route reads no table and writes
none. The answer holds three fixed fields and never the input; the text is never logged (category and length only).

`GET /api/v1/safety/status` is read-only: how many checks ran and how many were crisis verdicts since the app started
(two integers in memory, never stored, never the text).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from vitalis.safety import check as safety_check

router = APIRouter()
log = logging.getLogger("vitalis.safety.check")
PATH = "/api/v1/safety/check"
STATUS_PATH = "/api/v1/safety/status"
BODY_CAP = 64 * 1024
"""Raw body cap (JSON escaping can inflate 8 KiB of text); the text itself is capped at `MAX_TEXT_BYTES`."""
NO_STORE = {"Cache-Control": "no-store"}
COUNTS = {"checks": 0, "crisis": 0}
"""Process-lifetime counters (reset on restart). Counts only: no text, length, time or category beyond "crisis"."""


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status, headers=NO_STORE)


@router.post(PATH)
async def check(request: Request) -> JSONResponse:
    raw = await request.body()
    try:
        body: Any = json.loads(raw)
    except (ValueError, RecursionError):
        return _error(422, "bad_request")
    if not isinstance(body, dict):
        return _error(422, "bad_request")
    text, phase, scope = body.get("text"), body.get("phase"), body.get("scope")
    if not isinstance(text, str) or phase not in ("input", "output") or scope != "ask":
        return _error(422, "bad_request")
    if len(text.encode("utf-8", "replace")) > safety_check.MAX_TEXT_BYTES:
        return _error(413, "too_large")
    result = safety_check.check(text, phase)
    COUNTS["checks"] += 1
    if result.category == "crisis":
        COUNTS["crisis"] += 1
    log.info("safety check phase=%s verdict=%s category=%s len=%d", phase, result.verdict, result.category, len(text))
    return JSONResponse(
        {"verdict": result.verdict, "category": result.category, "copy_key": result.copy_key}, headers=NO_STORE
    )


@router.get(STATUS_PATH)
async def status() -> JSONResponse:
    return JSONResponse({"checks": COUNTS["checks"], "crisis": COUNTS["crisis"]}, headers=NO_STORE)
