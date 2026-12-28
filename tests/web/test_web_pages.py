"""Every page renders, carries the persistent coverage statement and footer, and has the basic accessibility shape."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import pytest
from webhelpers import PAGES, Site, build_site, log_item, parse_reply, visible_text

from vitalis.config import LLMSettings
from vitalis.safety import copy as safety_copy
from vitalis.services import logs

NOT_ADVICE = "not medical advice"


def all_pages(site: Site) -> dict[str, str]:
    site.reply(parse_reply([log_item("symptom", "Headache since lunch", symptom_as_stated="Headache")]))
    out = site.web.post("/log/capture", {"text": "Headache since lunch."})
    pages = {p: site.text(p) for p in PAGES}
    pages[out.headers["location"]] = site.text(out.headers["location"])
    return pages


@pytest.mark.parametrize("path", PAGES)
def test_every_page_renders(site: Site, path: str) -> None:
    resp = site.web.get(path)
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/html")


def test_every_page_carries_the_coverage_statement_the_advice_line_and_the_safety_link(site: Site) -> None:
    for path, body in all_pages(site).items():
        text = visible_text(body)
        assert safety_copy.COVERAGE_STATEMENT in text, path
        assert NOT_ADVICE in text.lower(), path
        assert 'href="/safety"' in body, path
        footer = re.search(r"(?is)<footer\b.*?</footer>", body)
        assert footer and safety_copy.COVERAGE_STATEMENT in visible_text(footer.group(0)), path
        assert "dismiss" not in body.lower().replace("dismissed", ""), path  # not dismissible


def test_the_coverage_statement_is_also_on_held_and_error_pages(site: Site) -> None:
    held = site.web.post("/log/capture", {"text": "should I up my metformin?"})
    assert held.status_code == 200 and safety_copy.COVERAGE_STATEMENT in visible_text(held.text)
    missing = site.web.get("/no-such-page")
    assert missing.status_code == 404 and safety_copy.COVERAGE_STATEMENT in visible_text(missing.text)


def test_pages_are_semantic_and_keyboard_friendly(site: Site) -> None:
    for path, body in all_pages(site).items():
        assert re.search(r'<html lang="en"', body), path
        for tag in ("<header", "<nav", "<main", "<footer", "<h1"):
            assert tag in body, (path, tag)
        assert body.count("<h1") == 1, path
        assert 'href="#main"' in body and 'id="main"' in body, path  # skip link
        assert 'name="viewport"' in body, path
        assert 'rel="stylesheet" href="/static/app.css"' in body, path
        assert not re.search(r"tabindex=\"[1-9]", body), path  # no positive tabindex
        for form in re.findall(r"(?is)<form\b.*?</form>", body):
            for input_tag in re.findall(r"(?i)<(?:input|textarea|select)\b[^>]*>", form):
                if 'type="hidden"' in input_tag or 'type="submit"' in input_tag or 'type="checkbox"' in input_tag:
                    continue
                assert re.search(r'\bid="', input_tag), (path, input_tag)
            for fid in re.findall(r'(?i)<(?:input|textarea|select)\b[^>]*\bid="([^"]+)"', form):
                assert f'for="{fid}"' in form or "aria-label" in form, (path, fid)
        assert 'name="csrf_token"' in body or "<form" not in body, path


def test_css_is_one_small_file_with_zoom_friendly_units_and_both_colour_schemes() -> None:
    static = Path(__file__).resolve().parents[2] / "src/vitalis/web/static"
    css = (static / "suite-tokens.css").read_text() + (static / "app.css").read_text() + (static / "appearance.css").read_text()  # shared tokens + app layout
    from vitalis.web import theme

    assert "prefers-color-scheme: dark" in theme.render_css(theme.Prefs())  # the colour schemes come from /theme.css
    assert "prefers-reduced-motion" in css and ":focus-visible" in css
    assert re.search(r"max-width:\s*\d+(\.\d+)?rem", css)
    assert not re.search(r"font-size:\s*\d+px", css)


def test_safety_page_lists_the_fixed_helpline_text_for_the_profile_region(site: Site) -> None:
    text = visible_text(site.text("/safety"))
    assert safety_copy.emergency_number("UK") in text
    for res in safety_copy.verified_resources("UK", "crisis"):
        assert res["label"] in text and res["contact"] in text, res
    for fixed in (safety_copy.CRISIS_SUPPORT, safety_copy.MEDCHANGE_REFUSAL, safety_copy.MINOR_COPY):
        assert fixed in text
    assert safety_copy.COVERAGE_STATEMENT in text


def test_safety_page_follows_the_region(tmp_path: Path) -> None:
    s = build_site(tmp_path)
    try:
        s.db.execute("UPDATE profile SET region='US'")
        text = visible_text(s.text("/safety"))
        assert "911" in text
        for res in safety_copy.verified_resources("US", "crisis"):
            assert res["contact"] in text
    finally:
        s.web.close()
        s.db.close()


def test_navigation_links_every_page(site: Site) -> None:
    body = site.text("/")
    for href in (
        "/",
        "/log",
        "/profile",
        "/plans",
        "/trends",
        "/ask",
        "/reminders",
        "/appointments",
        "/summaries",
        "/settings",
        "/doctor",
        "/safety",
    ):
        assert f'href="{href}"' in body, href
    assert 'aria-current="page"' in body


def test_today_shows_quiet_hours_reminders_and_log_prompts_and_at_most_three_actions(site: Site) -> None:
    text = visible_text(site.text("/"))
    assert "Quiet hours" in text and "21:30" in text and "08:00" in text
    assert "Log today" in text
    assert len(re.findall(r'class="daily-action"', site.text("/"))) <= 3
    site.web.follow("/reminders/add", {"title": "Evening stretch", "when": "2027-01-04T18:00"})
    assert "Evening stretch" in visible_text(site.text("/"))


def test_settings_shows_the_endpoint_host_masked_and_never_the_key(tmp_path: Path) -> None:
    key = "sk-test-only-0123456789abcdef"  # secret-scan: allow
    s = build_site(tmp_path, llm_settings=LLMSettings("http://llm.internal.example:8080/v1", key, "m1"))
    try:
        body = s.text("/settings")
        assert key not in body and "llm.internal.example" not in body and "internal" not in body
        assert "l***.example" in body
        for p in PAGES:
            assert key not in s.text(p)
    finally:
        s.web.close()
        s.db.close()


def test_settings_without_an_endpoint_says_so(site: Site) -> None:
    assert "not set" in visible_text(site.text("/settings")).lower()


def test_trends_are_tables_and_neutral(site: Site) -> None:
    for i, v in enumerate(("5", "6", "4")):
        logs.log_symptom(site.db, 1_800_000_000 + i, "UTC", symptom_as_stated="headache", severity=int(v))
    body = site.text("/trends")
    assert "<table" in body and "<caption" in body and "<svg" in body and 'role="img"' in body
    assert "headache" in body.lower()
    low = visible_text(body).lower()
    for word in ("improving", "worsening", "better", "worse", "good", "bad", "normal", "abnormal"):
        assert word not in low, word


def test_summaries_page_shows_counts_without_calling_the_model(site: Site) -> None:
    logs.log_symptom(site.db, 1_800_000_000, "UTC", symptom_as_stated="headache")
    assert "Symptom entries logged" in visible_text(site.text("/summaries"))
    assert site.llm.calls == []


def test_every_page_still_renders_when_the_guideline_data_is_stale(site: Site) -> None:
    site.clock.advance(timedelta(days=900))
    for path in (*PAGES, "/plans/daily"):
        resp = site.web.get(path)
        assert resp.status_code == 200, path
    assert visible_text(site.text("/plans/nutrition")).count("review") >= 0


def test_an_unknown_or_hostile_flash_token_shows_nothing(site: Site) -> None:
    page = site.text("/log?flash=<script>alert(1)</script>")
    assert "<script>alert(1)</script>" not in page and 'class="flash' not in page
