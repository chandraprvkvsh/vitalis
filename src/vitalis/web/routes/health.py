"""`GET /api/health`: is the app up and is its database reachable. The version and two words, nothing personal.

It sits behind the same Host check as every other route, reads no table, and never repeats an error message
(a database path or an exception text could name the person's home directory).
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from vitalis import __version__
from vitalis.web.core import session

router = APIRouter()
NO_STORE = {"Cache-Control": "no-store"}


def ping(request: Request) -> None:
    with session(request) as c:
        c.db.execute("SELECT 1").fetchone()


@router.get("/api/health")
def health(request: Request) -> JSONResponse:
    try:
        ping(request)
    except Exception:  # any failure means "not reachable"; the reason stays out of the response
        return JSONResponse(
            {"status": "degraded", "version": __version__, "db": "unreachable"}, status_code=503, headers=NO_STORE
        )
    return JSONResponse({"status": "ok", "version": __version__, "db": "ok"}, headers=NO_STORE)
