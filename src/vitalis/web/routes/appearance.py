"""Settings > Appearance: theme, accent colour, density, text size, motion, Today cards, shortcuts and reset.

Every control is a plain form post followed by a redirect, so the page works without JavaScript and the change is
visible straight away. `/theme.css` is the per-person stylesheet (same origin, cacheable by ETag, no inline style).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response
from starlette.responses import RedirectResponse

from vitalis.web import theme
from vitalis.web.core import FormData, Req, UserError, redirect, render, session
from vitalis.web.routes.common import guarded

router = APIRouter()
SHORTCUTS = (
    ("g then t", "Today", "/"),
    ("g then l", "Log", "/log"),
    ("g then p", "Plans", "/plans"),
    ("g then r", "Reminders", "/reminders"),
    ("g then s", "Settings", "/settings"),
    ("g then a", "Appearance settings", "/settings/appearance"),
    ("g then n", "Notification settings", "/settings/notifications"),
)


def parse_form(form: Any, current: theme.Prefs) -> theme.Prefs:
    """New prefs from the submitted form, or ValueError naming the field. The Today cards are kept as they are."""
    p = theme.Prefs(cards=current.cards)
    for name, label, options in (
        ("theme", "Theme", theme.THEMES),
        ("density", "Density", theme.DENSITIES),
        ("text", "Text size", theme.TEXT_SIZES),
        ("motion", "Motion", theme.MOTIONS),
    ):
        value = form.text(name) or ""
        if value not in dict(options):
            raise ValueError(f"{label}: choose one of the listed options.")
        setattr(p, name, value)
    p.accent = form.text("accent") or ""
    p.accent_custom = (form.text("accent_custom") or current.accent_custom).strip()
    theme.parse_accent(p.accent, p.accent_custom)  # raises ValueError with a message naming the accent field
    p.accent_custom = p.accent_custom.lower() if theme.HEX.match(p.accent_custom) else current.accent_custom
    p.shortcuts = form.flag("shortcuts")
    return p


def _page(
    c: Req, prefs: theme.Prefs, *, status: int = 200, typed: Any = None, error: str | None = None
) -> HTMLResponse:
    chosen = prefs.accent_hex()
    ratios = {t: theme.accent_for(t, chosen)[0] for t in ("light", "dark")}
    return render(
        c,
        "appearance.html",
        "Appearance",
        status=status,
        prefs=prefs,
        form=typed or prefs,
        error=error,
        themes=theme.THEMES,
        accents=theme.ACCENT_PRESETS,
        densities=theme.DENSITIES,
        sizes=theme.TEXT_SIZES,
        motions=theme.MOTIONS,
        cards=prefs.card_order(),
        shortcuts=SHORTCUTS,
        contrast_light=f"{theme.contrast(ratios['light'], theme.PALETTES['light']['bg']):.1f}",
        contrast_dark=f"{theme.contrast(ratios['dark'], theme.PALETTES['dark']['bg']):.1f}",
    )


@router.get("/settings/appearance", response_class=HTMLResponse)
def appearance_page(request: Request) -> HTMLResponse:
    with session(request) as c:
        return _page(c, theme.load_prefs(c.db))


@router.post("/settings/appearance")
def appearance_post(request: Request, form: FormData) -> Response:
    with session(request) as c:
        current = theme.load_prefs(c.db)
        try:
            new = parse_form(form, current)
        except ValueError as exc:
            # Keep what was typed: show the page again with the message, nothing saved.
            typed = theme.Prefs(
                theme=form.text("theme") or current.theme,
                accent=form.text("accent") or current.accent,
                accent_custom=form.text("accent_custom") or current.accent_custom,
                density=form.text("density") or current.density,
                text=form.text("text") or current.text,
                motion=form.text("motion") or current.motion,
                shortcuts=form.flag("shortcuts"),
                cards=current.cards,
            )
            return _page(c, current, status=400, typed=typed, error=str(exc))
        theme.save_prefs(c.db, c.now_utc, new)
        return redirect(c, "/settings/appearance", "Appearance saved.", "info")


@router.post("/settings/appearance/reset")
def appearance_reset(request: Request, form: FormData) -> Response:
    def work(c: Req) -> RedirectResponse:
        theme.save_prefs(c.db, c.now_utc, theme.Prefs())
        return redirect(c, "/settings/appearance", "Appearance reset to the defaults.", "info")

    return guarded(request, form, "/settings/appearance", work)


@router.post("/settings/appearance/cards")
def appearance_cards(request: Request, form: FormData) -> Response:
    def work(c: Req) -> None:
        prefs = theme.load_prefs(c.db)
        card, action = form.text("card") or "", form.text("action") or ""
        ids = [item["id"] for item in prefs.cards]
        if card not in ids or action not in ("up", "down", "show", "hide"):
            raise UserError("Today cards: that change was not understood.")
        i = ids.index(card)
        if action in ("show", "hide"):
            prefs.cards[i]["show"] = action == "show"
        else:
            j = i - 1 if action == "up" else i + 1
            if 0 <= j < len(prefs.cards):
                prefs.cards[i], prefs.cards[j] = prefs.cards[j], prefs.cards[i]
        theme.save_prefs(c.db, c.now_utc, prefs)

    return guarded(request, form, "/settings/appearance", work)


@router.get("/theme.css")
def theme_css(request: Request) -> Response:
    with session(request) as c:
        css = theme.render_css(theme.load_prefs(c.db))
    tag = theme.etag(css)
    headers = {"ETag": tag, "Cache-Control": "no-cache"}
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers=headers)
    return Response(css, media_type="text/css", headers=headers)
