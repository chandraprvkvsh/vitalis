"""Voice input: `POST /voice` takes one short recording and returns the words for the person to read and fix.

Adapted from Momentum's web/routes/voice.py (see REUSE.md), changed for health:
- the recording is the request body itself (not multipart), so the framework never spools audio to disk and the
  size cap is enforced while the body is read; the CSRF token travels in `X-CSRF-Token`; Host and Origin are checked
  by the security middleware before this code runs;
- the audio is never stored and never leaves this computer; nothing is stored at all at this step, and no model is
  called: the transcript is shown and editable BEFORE anything is parsed;
- the heard words pass the code safety gate straight away. A hold (crisis, red flag, medicine change or dosing
  question, minor signal, paused profile) returns the fixed cards ONLY: no transcript, no chips, nothing kept
  except the hash-only safety event, exactly as for typed text;
- `POST /voice/capture` is the submit step. It requires a tick for every number heard (dose, measurement, time),
  recomputed from the text actually submitted, then takes the exact typed-text path (`run_submit`: the services gate,
  the backstop, `parse_log`, proposals) with the capture source `voice`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.responses import Response

from vitalis.db.connection import write_tx
from vitalis.safety import run_gate
from vitalis.services import capture
from vitalis.services import profile as svc_profile
from vitalis.voice import audio
from vitalis.voice import review as voice_review
from vitalis.voice import service as voice_service
from vitalis.voice.types import AudioInvalid, VoiceError
from vitalis.web import views
from vitalis.web.core import FormData, Req, UserError, redirect, session
from vitalis.web.routes.log import run_submit

router = APIRouter()
MAX_BODY = audio.MAX_BYTES
EMPTY_MESSAGE = "Didn't catch anything; nothing was saved."
UNTICKED = "Tick each number, dose and time in the list under the words, then send. Nothing was saved."
TOO_LONG = f"That is too long. The limit is {capture.MAX_CAPTURE_CHARS:,} characters."


@dataclass(frozen=True)
class Screen:
    """What the code gate decided about heard words: held (fixed cards only) or passed (soft cards to show)."""

    held: bool
    cards: list[dict[str, Any]] = field(default_factory=list)


def _error(exc: VoiceError) -> JSONResponse:
    return JSONResponse({"status": "error", "code": exc.code, "message": exc.public}, status_code=exc.status)


def _gate(c: Req, text: str) -> Any:
    ctx = svc_profile.gate_context(c.db, c.now_utc)
    return run_gate(text, ctx, now_utc=datetime.fromtimestamp(c.now_utc, UTC))


def _would_hold(gate: Any) -> bool:
    return (not gate.llm_allowed) or any(card.blocking for card in gate.cards)


def screen_transcript(c: Req, text: str) -> Screen:
    """The code safety gate on the heard words. A hold stores only the hash-only events and sticky restrictions."""
    gate = _gate(c, text)
    cards = views.safety_cards(gate.cards, c.region)
    if not _would_hold(gate):
        return Screen(False, cards)
    with write_tx(c.db):
        svc_profile.apply_gate_state(c.db, gate, c.now_utc)
    return Screen(True, cards)


@router.get("/voice/status")
def voice_status(request: Request) -> JSONResponse:
    status = voice_service.service_for(request.app).transcriber.status()
    return JSONResponse(
        {
            "available": status.available,
            "message": None if status.available else status.message,
            "max_seconds": audio.MAX_SECONDS,
            "max_bytes": audio.MAX_BYTES,
        }
    )


async def _read_body(request: Request) -> bytes:
    """The body, counted as it arrives: reading stops as soon as the cap is passed."""
    too_large = AudioInvalid("too_large", 413, "That recording is too large (the limit is 5 MB).")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY:
        raise too_large
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY:
            raise too_large
    return bytes(body)


def _screen_in_session(request: Request, text: str) -> Screen:
    with session(request) as c:
        return screen_transcript(c, text)


@router.post("/voice")
async def upload(request: Request) -> JSONResponse:
    content_type = request.headers.get("content-type", "")
    if audio.kind_for_content_type(content_type) is None:
        return _error(AudioInvalid("wrong_type", 415, "That file type is not accepted. Send a short audio recording."))
    service = voice_service.service_for(request.app)
    status = service.transcriber.status()
    if not status.available:
        return JSONResponse({"status": "error", "code": "model_missing", "message": status.message}, status_code=503)
    try:
        body = await _read_body(request)
        transcript = await run_in_threadpool(service.transcribe, body, content_type)
    except VoiceError as exc:
        return _error(exc)
    raw = transcript.text
    if not raw.strip():
        return JSONResponse({"status": "empty", "message": EMPTY_MESSAGE})
    screen = await run_in_threadpool(_screen_in_session, request, raw)
    if screen.held:
        return JSONResponse({"status": "held", "cards": screen.cards})
    return JSONResponse(
        {
            "status": "ok",
            "text": raw,
            "chips": voice_review.build_chips(transcript.segments),
            "cards": screen.cards,
            "duration_s": round(transcript.duration_s, 1),
        }
    )


@router.post("/voice/chips")
def chips(form: FormData) -> JSONResponse:
    """The chips for the text as it stands now (the person may have edited it). Nothing is stored or sent anywhere."""
    text = form.raw("text") or ""
    if len(text) > capture.MAX_CAPTURE_CHARS:
        return JSONResponse({"status": "error", "message": TOO_LONG}, status_code=413)
    return JSONResponse(
        {"chips": voice_review.chips_for_text(text), "required": sorted(voice_review.required_keys(text))}
    )


@router.post("/voice/capture", response_class=HTMLResponse)
def capture_voice(request: Request, form: FormData) -> Response:
    """Submit the (possibly edited) words: ticks first, then the exact typed-text path with source `voice`."""
    with session(request) as c:
        text = form.raw("text") or ""
        try:
            if not text.strip():
                raise UserError("Write something first, or record again.")
            if len(text) > capture.MAX_CAPTURE_CHARS:
                raise UserError(TOO_LONG)
            missing = voice_review.missing_acks(text, form.all("ack"))
            # a held category is shown its fixed card even when a number is still unticked
            if missing and not _would_hold(_gate(c, text)):
                raise UserError(UNTICKED)
            return run_submit(c, text, intake=False, back="/log", source="voice")
        except (ValueError, UserError) as exc:
            return redirect(c, "/log", str(exc), "error")
