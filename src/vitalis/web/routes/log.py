"""Log: free-text capture -> proposals (accept, edit, reject), quick-log forms, recent entries, labs as printed."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.responses import Response

from vitalis.db import repo
from vitalis.safety import copy as safety_copy
from vitalis.services import capture, logs, proposals
from vitalis.web import queries, views
from vitalis.web.copy import REASON_LABELS
from vitalis.web.core import Form, FormData, Req, UserError, redirect, render, safe_next, session
from vitalis.web.routes.common import guarded, result_page

router = APIRouter()
MAX_TEXT = capture.MAX_CAPTURE_CHARS

KIND_LABELS = {
    "symptom": "Symptom",
    "meal": "Meal",
    "exercise": "Activity",
    "sleep": "Sleep",
    "mood": "Mood",
    "vital": "Measurement",
    "lab": "Lab result",
    "goal": "Goal",
    "issue": "Current issue",
    "condition": "Condition",
    "medication": "Medicine",
    "diet_note": "Diet note",
    "clinician_question": "Question for your clinician",
}
CHOICES = {
    "medication": ("kind", ("prescription", "otc", "supplement")),
    "diet_note": ("kind", ("note", "preference", "restriction_as_stated", "allergy_as_stated")),
}
SOFT_CARDS = {"crisis_soft", "coverage_notice", "pregnancy_caution", "ed_signpost", "emergency_banner"}


@router.get("/log", response_class=HTMLResponse)
def log_page(request: Request) -> HTMLResponse:
    with session(request) as c:
        return render(
            c, "log.html", "Log", entries=queries.recent_entries(c.db), llm_set=c.app.llm is not None, max_text=MAX_TEXT
        )


# ------------------------------------------------------------------ capture


def _soft_cards(c: Req, kinds: list[str]) -> list[dict[str, Any]]:
    region = c.region
    built = {
        "crisis_soft": safety_copy.crisis_soft_card(region),
        "coverage_notice": safety_copy.coverage_card(),
        "pregnancy_caution": safety_copy.pregnancy_card(),
        "ed_signpost": safety_copy.ed_card(region),
        "emergency_banner": safety_copy.emergency_banner(region),
    }
    return views.safety_cards([built[k] for k in kinds if k in built], region)


def run_submit(
    c: Req, text: str, *, intake: bool, back: str, source: str = "text"
) -> HTMLResponse | RedirectResponse:
    """Shared by free-text capture and profile intake: gate first (in the service), then proposals or fixed cards."""
    if not text.strip():
        raise UserError("Write something first, or use a quick-log form.")
    if len(text) > MAX_TEXT:
        raise UserError(f"That is too long. The limit is {MAX_TEXT:,} characters.")
    submit = capture.submit_intake if intake else capture.submit_capture
    kwargs: dict[str, Any] = {"tasks": c.tasks(), "now_utc": c.now_utc, "tz": c.tz, "source": source}
    out = submit(c.db, text, **kwargs)
    if out.status == "safety_hold" or (out.cards and any(card.blocking for card in out.cards)):
        return render(
            c,
            "held.html",
            "Safety information",
            cards=views.safety_cards(out.cards, c.region),
            notice=out.notice,
            message_key=None,
            back=back,
            questions=[],
        )
    if out.batch_id:
        if out.questions:
            c.app.batch_questions[out.batch_id] = tuple(out.questions)
        route_cards = tuple(card for card in out.cards if card.kind == "clinician_route")
        if route_cards:  # H23: the ask's card is shown on the review page, next to the symptom or reading
            c.app.batch_route_cards[out.batch_id] = route_cards
        return redirect(c, f"/log/batch/{out.batch_id}")
    key: str | None = "capture_failed" if out.status == "failed" else "capture_nothing"
    if any(card.kind == "clinician_route" for card in out.cards):
        key = None  # the fixed route card already says what to do; "no entries were suggested" would only add noise
    return render(
        c,
        "held.html",
        "Nothing to review",
        cards=views.safety_cards(out.cards, c.region),
        notice=None,
        message_key=key,
        back=back,
        questions=[str(q.get("question", "")) for q in out.questions],
    )


@router.post("/log/capture", response_class=HTMLResponse)
def capture_post(request: Request, form: FormData) -> Response:
    with session(request) as c:
        try:
            return run_submit(c, form.raw("text") or "", intake=False, back="/log")
        except (ValueError, UserError) as exc:
            return redirect(c, "/log", str(exc), "error")


@router.get("/log/batch/{batch_id}", response_class=HTMLResponse)
def batch_page(request: Request, batch_id: str) -> HTMLResponse:
    with session(request) as c:
        props = proposals.list_proposals(c.db, batch_id=batch_id)
        view = []
        kinds: set[str] = set()
        for p in props:
            for k in p.flags.get("safety_cards", []):
                kinds.add(str(k))
            before, quote, after = _highlight(c, p)
            allowed = proposals.EDITABLE.get(p.kind, frozenset())
            editable = [k for k in p.payload if k in allowed] + sorted(k for k in allowed if k not in p.payload)
            choice = CHOICES.get(p.kind)
            fields = []
            for name in editable:
                value = p.payload.get(name)
                text = ", ".join(value) if isinstance(value, list) else ("" if value is None else str(value))
                fields.append(
                    {
                        "name": name,
                        "value": text,
                        "choices": [("", "Choose..."), *((v, v) for v in choice[1])]
                        if choice and choice[0] == name
                        else None,
                    }
                )
            view.append(
                {
                    "id": p.id,
                    "kind": KIND_LABELS.get(p.kind, p.kind),
                    "status": p.status,
                    "open": p.status == "proposed",
                    "fields": fields,
                    "before": before,
                    "quote": quote,
                    "after": after,
                    "flags": [str(f) for f in p.flags if f != "safety_cards"],
                    "plan": p.origin == "plan",
                    "needs_kind": p.kind == "medication" and not p.payload.get("kind"),
                }
            )
        route_cards = views.safety_cards(c.app.batch_route_cards.get(batch_id, ()), c.region)
        state = proposals.accept_all_state(c.db, batch_id)
        reasons = [REASON_LABELS.get(r, r) for r in state.reasons]
        return render(
            c,
            "batch.html",
            "Review what was suggested",
            batch_id=batch_id,
            props=view,
            accept_all=state.allowed,
            reasons=reasons,
            cards=[*_soft_cards(c, sorted(kinds)), *route_cards],
            questions=[str(q.get("question", "")) for q in c.app.batch_questions.get(batch_id, ())],
            unknown=not props,
        )


def _highlight(c: Req, p: proposals.Proposal) -> tuple[str, str, str]:
    """(text before, quoted words, text after) inside the person's own capture, so the quote can be marked."""
    row = repo.get_row(c.db, "captures", p.capture_id) if p.capture_id is not None else None
    full = str(row["raw_text"]) if row is not None else ""
    quote = p.source_quote
    start = full.find(quote) if quote else -1
    if p.span and 0 <= p.span[0] < p.span[1] <= len(full) and full[p.span[0] : p.span[1]] == quote:
        start = p.span[0]
    if start < 0:
        return "", quote, ""
    lo, hi = max(0, start - 60), min(len(full), start + len(quote) + 60)
    return (
        ("..." if lo else "") + full[lo:start],
        full[start : start + len(quote)],
        full[start + len(quote) : hi] + ("..." if hi < len(full) else ""),
    )


def _edits(c: Req, pid: int, form: Form) -> dict[str, Any]:
    prop = proposals.get_proposal(c.db, pid)
    if prop is None:
        raise UserError("That suggestion no longer exists.")
    edits: dict[str, Any] = {}
    for name in proposals.EDITABLE.get(prop.kind, ()):
        sent = form.text(f"edit_{name}")
        if sent is None:
            continue
        old = prop.payload.get(name)
        if name in proposals._LIST_FIELDS:
            parts = [p.strip() for p in sent.split(",") if p.strip()]
            if parts != (old if isinstance(old, list) else None):
                edits[name] = parts
        elif sent != old:
            edits[name] = sent
    return edits


@router.post("/proposals/{pid}/accept")
def accept_post(request: Request, pid: int, form: FormData) -> Response:
    def work(c: Req) -> None:
        try:
            proposals.accept(c.db, pid, now_utc=c.now_utc, edits=_edits(c, pid, form) or None)
        except proposals.AlreadyDecided as exc:
            raise UserError("That one was already decided. Nothing changed.") from exc
        except proposals.NeedsAnswer as exc:
            raise UserError("Choose what kind of medicine it is first (" + ", ".join(exc.fields) + ").") from exc
        except proposals.ProposalError as exc:
            raise UserError(str(exc)) from exc

    return guarded(request, form, "/log", work)


@router.post("/proposals/{pid}/reject")
def reject_post(request: Request, pid: int, form: FormData) -> Response:
    def work(c: Req) -> None:
        if not proposals.reject(c.db, pid, now_utc=c.now_utc):
            raise UserError("That one was already decided. Nothing changed.")

    return guarded(request, form, "/log", work)


@router.post("/batches/{batch_id}/accept-all")
def accept_all_post(request: Request, batch_id: str, form: FormData) -> Response:
    def work(c: Req) -> None:
        try:
            proposals.accept_all(c.db, batch_id, now_utc=c.now_utc)
        except proposals.AcceptAllRefused as exc:
            raise UserError("Accept all is off for this batch. Each item needs your own check.") from exc
        except proposals.ProposalError as exc:
            raise UserError(str(exc)) from exc

    form.values["next"] = [safe_next(form.text("next"), f"/log/batch/{batch_id}")]
    return guarded(request, form, f"/log/batch/{batch_id}", work)


# ------------------------------------------------------------------ quick logs (direct entries, origin 'user')


def _quick(request: Request, form: Form, anchor: str, build: Any) -> HTMLResponse | RedirectResponse:
    def work(c: Req) -> HTMLResponse | None:
        result = build(c)
        return result_page(c, result.cards, f"/log#{anchor}") if result.cards else None

    return guarded(request, form, f"/log#{anchor}", work)


@router.post("/log/food")
def food_post(request: Request, form: FormData) -> Response:
    def build(c: Req) -> logs.LogResult:
        items = [i.strip() for i in (form.text("items") or "").split(",") if i.strip()]
        return logs.log_meal(
            c.db,
            c.now_utc,
            c.tz,
            meal_text=form.need("meal", "what you ate"),
            items=items,
            eaten_local=form.text("when"),
            meal_slot=form.text("slot"),
        )

    return _quick(request, form, "food", build)


@router.post("/log/symptom")
def symptom_post(request: Request, form: FormData) -> Response:
    def build(c: Req) -> logs.LogResult:
        severity = form.integer("severity", "Severity")
        return logs.log_symptom(
            c.db,
            c.now_utc,
            c.tz,
            symptom_as_stated=form.need("symptom", "the symptom"),
            body_site_as_stated=form.text("body_site"),
            severity=severity,
            onset_local=form.text("onset"),
            duration_text=form.text("duration"),
            notes=form.text("notes"),
        )

    return _quick(request, form, "symptom", build)


@router.post("/log/activity")
def activity_post(request: Request, form: FormData) -> Response:
    def build(c: Req) -> logs.LogResult:
        return logs.log_activity(
            c.db,
            c.now_utc,
            c.tz,
            activity_as_stated=form.need("activity", "the activity"),
            duration_min=form.integer("minutes", "Minutes"),
            start_local=form.text("when"),
            effort_as_stated=form.text("effort"),
            notes=form.text("notes"),
        )

    return _quick(request, form, "activity", build)


@router.post("/log/activity/{row_id}/minutes")
def activity_minutes_post(request: Request, row_id: int, form: FormData) -> Response:
    """Put right the length of one logged activity (the assistant's "the run was 40 minutes, not 32")."""

    def work(c: Req) -> None:
        logs.set_activity_minutes(c.db, c.now_utc, row_id, form.integer("minutes", "Minutes"))

    return guarded(request, form, "/log#activity", work)


@router.post("/log/sleep")
def sleep_post(request: Request, form: FormData) -> Response:
    def build(c: Req) -> logs.LogResult:
        return logs.log_sleep(
            c.db,
            c.now_utc,
            c.tz,
            night_of=form.need("night_of", "the night (a date)"),
            bed_local=form.text("bed"),
            wake_local=form.text("wake"),
            quality=form.integer("quality", "Sleep rating"),
            awakenings_text=form.text("awakenings"),
            notes=form.text("notes"),
        )

    return _quick(request, form, "sleep", build)


@router.post("/log/mood")
def mood_post(request: Request, form: FormData) -> Response:
    def build(c: Req) -> logs.LogResult:
        return logs.log_mood(
            c.db,
            c.now_utc,
            c.tz,
            mood_as_stated=form.need("mood", "how you feel"),
            rating=form.integer("rating", "Rating"),
            notes=form.text("notes"),
        )

    return _quick(request, form, "mood", build)


@router.post("/log/measurement")
def measurement_post(request: Request, form: FormData) -> Response:
    def build(c: Req) -> logs.LogResult:
        return logs.log_measurement(
            c.db,
            c.now_utc,
            c.tz,
            kind=form.need("kind", "the kind"),
            value_as_stated=form.need("value", "the value"),
            unit_as_stated=form.text("unit"),
            measured_local=form.text("when"),
            context_as_stated=form.text("context"),
        )

    return _quick(request, form, "measurement", build)


@router.post("/log/lab")
def lab_post(request: Request, form: FormData) -> Response:
    """A lab line exactly as printed: the strings are passed through untouched (no trim, no case change)."""

    def build(c: Req) -> logs.LogResult:
        analyte, value = form.raw("analyte"), form.raw("value")
        if analyte is None or not analyte.strip() or value is None or not value.strip():
            raise UserError("A lab result needs an analyte and a value.")
        return logs.log_lab_result(
            c.db,
            c.now_utc,
            c.tz,
            analyte_as_printed=analyte,
            value_as_printed=value,
            unit_as_printed=form.raw("unit"),
            range_as_printed=form.raw("range"),
            flag_as_printed=form.raw("flag"),
            collected_date=form.text("collected"),
            lab_name_as_printed=form.raw("lab_name"),
        )

    return _quick(request, form, "lab", build)
