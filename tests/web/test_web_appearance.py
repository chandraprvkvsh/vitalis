"""Appearance settings: saved in the logbook, applied through data attributes and /theme.css, no JavaScript needed,
and they never change what a safety rule shows or blocks."""

from __future__ import annotations

import re

import pytest
from webhelpers import PAGES, Site, epoch, visible_text

from vitalis.db import repo
from vitalis.web import theme

SAVE = "/settings/appearance"
FULL = {"theme": "dark", "accent": "teal", "accent_custom": "#1a5f8a", "density": "compact", "text": "large",
        "motion": "reduce"}  # fmt: skip


def html_tag(page: str) -> str:
    return re.search(r"<html[^>]*>", page).group(0)  # type: ignore[union-attr]


def test_defaults_and_attributes(site: Site) -> None:
    tag = html_tag(site.text("/"))
    for attr in ('data-theme="auto"', 'data-density="comfortable"', 'data-text="medium"', 'data-motion="system"'):
        assert attr in tag
    assert '<link rel="stylesheet" href="/theme.css?v=' in site.text("/")
    assert "shortcuts.js" not in site.text("/")


def test_saving_applies_everywhere_and_persists(site: Site) -> None:
    resp = site.web.post(SAVE, FULL)
    assert resp.status_code == 303
    stored = repo.get_setting(site.db, "ui_prefs")
    assert stored["theme"] == "dark" and stored["density"] == "compact" and stored["accent"] == "teal"
    for path in ("/", "/log", "/settings", "/safety", "/nope"):
        page = site.web.get(path).text
        assert 'data-theme="dark"' in html_tag(page) and 'data-text="large"' in html_tag(page), path
        assert '<meta name="color-scheme" content="dark">' in page


def test_theme_css_is_same_origin_cacheable_and_follows_the_accent(site: Site) -> None:
    first = site.web.get("/theme.css")
    assert first.status_code == 200 and first.headers["content-type"].startswith("text/css")
    assert first.headers["cache-control"] == "no-cache" and first.headers["etag"]
    assert site.web.get("/theme.css", headers={"If-None-Match": first.headers["etag"]}).status_code == 304
    site.web.post(SAVE, {**FULL, "accent": "custom", "accent_custom": "#8a4b0f"})
    second = site.web.get("/theme.css")
    assert second.headers["etag"] != first.headers["etag"] and "--accent: #8a4b0f" in second.text
    assert site.web.get("/theme.css", headers={"If-None-Match": first.headers["etag"]}).status_code == 200


def test_no_inline_style_or_script_anywhere(site: Site) -> None:
    site.web.post(SAVE, {**FULL, "shortcuts": "1"})
    for path in (*PAGES, SAVE, "/settings/notifications"):
        page = site.text(path)
        assert "<style" not in page and " style=" not in page, path
        assert not re.search(r"<script(?![^>]*\bsrc=)", page), path


def test_shortcuts_script_only_when_switched_on(site: Site) -> None:
    site.web.post(SAVE, {**FULL, "shortcuts": "1"})
    assert '<script src="/static/shortcuts.js" defer></script>' in site.text("/")
    site.web.post(SAVE, FULL)
    assert "shortcuts.js" not in site.text("/")
    script = site.web.get("/static/shortcuts.js")
    assert script.status_code == 200
    # Autofill can fire keydown events with no key; the handler must ignore them rather than throw.
    assert 'typeof event.key !== "string"' in script.text


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("theme", "neon", "Theme"),
        ("density", "tiny", "Density"),
        ("text", "huge", "Text size"),
        ("motion", "wobble", "Motion"),
        ("accent", "pink", "Accent colour"),
    ],
)
def test_a_bad_choice_names_the_field_and_keeps_what_was_typed(
    site: Site, field: str, value: str, message: str
) -> None:
    resp = site.web.post(SAVE, {**FULL, field: value})
    assert resp.status_code == 400 and message in resp.text
    assert repo.get_setting(site.db, "ui_prefs") is None  # nothing saved
    assert 'value="compact" selected' in resp.text or field == "density"


def test_custom_colour_errors_keep_the_typed_value(site: Site) -> None:
    resp = site.web.post(SAVE, {**FULL, "accent": "custom", "accent_custom": "#ffff00"})
    assert resp.status_code == 400 and "too light to read" in resp.text and 'value="#ffff00"' in resp.text
    resp = site.web.post(SAVE, {**FULL, "accent": "custom", "accent_custom": "teal"})
    assert resp.status_code == 400 and "Custom accent colour" in resp.text and 'value="teal"' in resp.text
    assert repo.get_setting(site.db, "ui_prefs") is None


def test_reset_restores_the_defaults(site: Site) -> None:
    site.web.post(SAVE, {**FULL, "shortcuts": "1"})
    site.web.post("/settings/appearance/cards", {"card": "log", "action": "hide"})
    assert site.web.post("/settings/appearance/reset", {}).status_code == 303
    assert theme.load_prefs(site.db) == theme.Prefs()
    assert 'data-theme="auto"' in html_tag(site.text("/"))


def test_every_page_renders_in_every_theme(site: Site) -> None:
    for name, _label in theme.THEMES:
        site.web.post(SAVE, {**FULL, "theme": name})
        for path in PAGES:
            assert site.web.get(path).status_code == 200, (name, path)


# ------------------------------------------------------------------ Today cards


def card_order(page: str) -> list[str]:
    return re.findall(r'<section aria-labelledby="(\w+)-h">', page)


def test_cards_can_be_hidden_and_reordered(site: Site) -> None:
    assert card_order(site.text("/")) == ["daily", "log", "rem", "quiet"]
    site.web.post("/settings/appearance/cards", {"card": "quiet", "action": "up"})
    site.web.post("/settings/appearance/cards", {"card": "quiet", "action": "up"})
    assert card_order(site.text("/")) == ["daily", "quiet", "log", "rem"]
    site.web.post("/settings/appearance/cards", {"card": "log", "action": "hide"})
    page = site.text("/")
    assert card_order(page) == ["daily", "quiet", "rem"] and "1 card hidden" in page
    site.web.post("/settings/appearance/cards", {"card": "log", "action": "show"})
    assert "log" in card_order(site.text("/"))


def test_first_card_cannot_move_up_and_unknown_cards_are_refused(site: Site) -> None:
    site.web.post("/settings/appearance/cards", {"card": "daily", "action": "up"})
    assert card_order(site.text("/"))[0] == "daily"
    resp = site.web.follow("/settings/appearance/cards", {"card": "nothing", "action": "up"})
    assert "not understood" in resp.text


def test_the_daily_card_that_explains_a_safety_switch_off_is_never_hidden(site: Site) -> None:
    repo.upsert_profile(site.db, epoch(site.clock.now_utc()), llm_paused_reason="possible_minor")
    site.web.post("/settings/appearance/cards", {"card": "daily", "action": "hide"})
    page = site.text("/")
    assert "daily" in card_order(page)


def test_appearance_page_lists_cards_and_shortcuts_without_javascript(site: Site) -> None:
    page = site.text(SAVE)
    for text in ("Daily actions", "Move down", "g then t", "Reset appearance"):
        assert text in page


# ------------------------------------------------------------------ safety is unchanged by looks


def test_looks_never_change_what_a_gate_shows_or_blocks(site: Site) -> None:
    site.web.post("/log/capture", {"text": "I only ate 400 calories today and made myself throw up after dinner."})
    pages = ("/plans/nutrition", "/plans/daily", "/plans", "/")
    asked = {"question": "How many hours of sleep do adults need?"}
    plain = {p: visible_text(site.text(p)) for p in pages}
    plain_ask = visible_text(site.web.post("/ask/preview", asked).text)
    assert "Nothing was sent." in plain_ask and "switched off" in plain_ask
    for name in ("contrast", "dark", "light"):
        site.web.post(SAVE, {**FULL, "theme": name, "density": "comfortable", "text": "medium"})
        for p in pages:
            assert visible_text(site.text(p)) == plain[p], (name, p)
        assert visible_text(site.web.post("/ask/preview", asked).text) == plain_ask
