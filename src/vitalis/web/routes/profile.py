"""Profile: goals, current issues, conditions and medicines as typed, allergies, preferences, the pregnancy question,
age band confirmation, and free-text intake (which only ever makes proposals)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from starlette.responses import Response

from vitalis.plans.activity import STRENGTH_STYLES, WINDOW_ORDER
from vitalis.services import logs
from vitalis.services import profile as svc_profile
from vitalis.web import queries
from vitalis.web.core import FormData, Req, UserError, render, session
from vitalis.web.routes.common import guarded
from vitalis.web.routes.log import run_submit

router = APIRouter()
REGIONS = ("US", "UK", "IE", "EU", "CA", "AU", "IN", "OTHER")
PREGNANCY = (
    ("not_set", "Not answered"),
    ("not_pregnant", "Not pregnant"),
    ("pregnant", "Pregnant"),
    ("trying", "Trying to become pregnant"),
    ("planning", "Planning a pregnancy"),
    ("postpartum", "Recently gave birth"),
    ("breastfeeding", "Breastfeeding"),
    ("prefer_not", "I prefer not to say"),
)
SEX = (
    ("female", "Female"),
    ("male", "Male"),
    ("other", "Other"),
    ("prefer_not_to_say", "I prefer not to say"),
    ("unknown", "Not answered"),
)
AGE_BANDS = (("18-64", "18-64"), ("65+", "65+"), ("prefer_not", "I prefer not to say"))


@router.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request) -> HTMLResponse:
    with session(request) as c:
        data = queries.profile_lists(c.db)
        return render(
            c,
            "profile.html",
            "Profile",
            regions=[(r, r) for r in REGIONS],
            default_region=c.region,
            pregnancy=PREGNANCY,
            sex=SEX,
            age_bands=AGE_BANDS,
            equipment=STRENGTH_STYLES,
            windows=WINDOW_ORDER,
            **data,
        )


@router.post("/profile/answers")
def answers_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> None:
        fields: dict[str, object] = {
            "region": form.text("region"),
            "pregnancy_status": form.text("pregnancy_status"),
            "sex": form.text("sex"),
            "age_band": form.text("age_band"),
            "adult_confirmed": form.flag("adult_confirmed"),
            "weight_logging": form.flag("weight_logging"),
        }
        chosen = {k: v for k, v in fields.items() if v is not None}
        name = form.text("display_name")
        if name is not None:
            chosen["display_name"] = name
        svc_profile.save_profile(c.db, c.now_utc, **chosen)

    return guarded(request, form, "/profile", work)


@router.post("/profile/goal")
def goal_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> HTMLResponse | None:
        from vitalis.web.routes.common import result_page

        r = logs.add_goal(c.db, c.now_utc, c.tz, statement=form.need("statement", "your goal"), why=form.text("why"))
        return result_page(c, r.cards, "/profile") if r.cards else None

    return guarded(request, form, "/profile#goals", work)


@router.post("/profile/condition")
def condition_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> HTMLResponse | None:
        from vitalis.web.routes.common import result_page

        r = logs.add_condition(
            c.db,
            c.now_utc,
            c.tz,
            name_as_stated=form.need("name", "the condition"),
            told_by_clinician=form.text("told_by"),
            since_text=form.text("since"),
            status=form.text("status") or "active",
        )
        return result_page(c, r.cards, "/profile") if r.cards else None

    return guarded(request, form, "/profile#conditions", work)


@router.post("/profile/medication")
def medication_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> None:
        logs.add_medication(
            c.db,
            c.now_utc,
            c.tz,
            name_as_stated=form.need("name", "the medicine"),
            kind=form.text("kind") or "",
            dose_as_stated=form.text("dose"),
            schedule_as_stated=form.text("schedule"),
            purpose_as_stated=form.text("purpose"),
        )

    return guarded(request, form, "/profile#medications", work)


@router.post("/profile/diet-note")
def diet_note_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> HTMLResponse | None:
        from vitalis.web.routes.common import result_page

        r = logs.add_diet_note(
            c.db, c.now_utc, c.tz, kind=form.text("kind") or "note", body=form.need("body", "the note")
        )
        return result_page(c, r.cards, "/profile") if r.cards else None

    return guarded(request, form, "/profile#diet", work)


@router.post("/profile/activity-inputs")
def activity_inputs_post(request: Request, form: FormData) -> Response:
    def work(c: Req) -> None:
        try:
            days = [int(d) for d in form.all("days")]
        except ValueError as exc:
            raise UserError("Days need whole numbers.") from exc
        injuries = [line.strip() for line in (form.raw("injuries") or "").splitlines() if line.strip()]
        svc_profile.save_activity_inputs(
            c.db,
            c.now_utc,
            equipment=form.all("equipment"),
            windows=form.all("windows"),
            available_days=days,
            shift_worker=form.flag("shift_worker"),
            injuries=injuries,
        )

    return guarded(request, form, "/profile#activity", work)


@router.post("/profile/intake")
def intake_post(request: Request, form: FormData) -> Response:
    with session(request) as c:
        try:
            return run_submit(c, form.raw("text") or "", intake=True, back="/profile")
        except (ValueError, UserError) as exc:
            from vitalis.web.core import redirect

            return redirect(c, "/profile", str(exc), "error")
