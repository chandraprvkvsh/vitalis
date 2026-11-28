"""User text is inert everywhere: hostile markup typed into any field is escaped on every page that shows it."""

from __future__ import annotations

import re

import pytest
from webhelpers import HOSTILE, HOSTILE_ESCAPED_MARKER, PAGES, Site, log_item, parse_reply

from vitalis.services import proposals

FIELDS = [
    ("/log/food", {"meal": HOSTILE, "items": HOSTILE}),
    ("/log/symptom", {"symptom": HOSTILE, "body_site": HOSTILE, "notes": HOSTILE}),
    ("/log/activity", {"activity": HOSTILE, "effort": HOSTILE}),
    ("/log/sleep", {"night_of": "2027-01-03", "awakenings": HOSTILE, "notes": HOSTILE}),
    ("/log/mood", {"mood": HOSTILE, "notes": HOSTILE}),
    ("/log/measurement", {"kind": "other", "value": HOSTILE, "unit": HOSTILE, "context": HOSTILE}),
    (
        "/log/lab",
        {"analyte": HOSTILE, "value": HOSTILE, "unit": HOSTILE, "range": HOSTILE, "flag": HOSTILE, "lab_name": HOSTILE},
    ),
    ("/profile/answers", {"display_name": HOSTILE}),
    ("/profile/goal", {"statement": HOSTILE, "why": HOSTILE}),
    ("/profile/condition", {"name": HOSTILE, "since": HOSTILE, "status": "active"}),
    ("/profile/medication", {"name": HOSTILE, "kind": "otc", "dose": HOSTILE, "schedule": HOSTILE, "purpose": HOSTILE}),
    ("/profile/diet-note", {"kind": "note", "body": HOSTILE}),
    ("/profile/activity-inputs", {"injuries": HOSTILE}),
    ("/reminders/add", {"title": HOSTILE, "body": HOSTILE, "when": "2027-01-05T18:00"}),
    ("/appointments/add", {"title": HOSTILE, "when": "2027-02-01T10:30"}),
    ("/appointments/question", {"text": HOSTILE[:100]}),
]


@pytest.mark.parametrize(("path", "data"), FIELDS, ids=[f[0] for f in FIELDS])
def test_hostile_text_in_every_field_is_escaped_everywhere(site: Site, path: str, data: dict[str, str]) -> None:
    resp = site.web.post(path, data)
    assert resp.status_code in (303, 200), (path, resp.status_code, resp.text[:300])
    shown_somewhere = False
    for page_path in PAGES:
        page = site.text(page_path)
        assert "<script>alert(1)</script>" not in page, (path, page_path)
        assert not re.search(r"<img[^>]*onerror", page, flags=re.I), (path, page_path)
        if HOSTILE_ESCAPED_MARKER in page:
            shown_somewhere = True
            assert "{{7*7}}" in page, "template syntax in user text stays literal"
    if resp.status_code == 303 and path not in ("/profile/answers", "/profile/activity-inputs"):
        assert shown_somewhere, f"{path} text was stored but never shown (or shown unescaped)"


def test_hostile_text_in_a_capture_and_its_proposal_is_inert(site: Site) -> None:
    quote = "<script>alert(1)</script>"
    site.reply(parse_reply([log_item("symptom", quote, symptom_as_stated=quote)]))
    resp = site.web.post("/log/capture", {"text": f"Headache {quote} since lunch."})
    assert resp.status_code in (303, 200)
    if resp.status_code == 303:
        page = site.text(resp.headers["location"])
        assert "<script>alert(1)</script>" not in page
        assert HOSTILE_ESCAPED_MARKER in page
        pid = site.rows("proposals")[0]["id"]
        site.web.post(f"/proposals/{pid}/accept", {"next": "/log"})
        assert "<script>alert(1)</script>" not in site.text("/log")
        assert proposals.unconfirmed_llm_rows(site.db) == 0


def test_hostile_ask_question_and_query_preview_are_inert(site: Site) -> None:
    page = site.web.post("/ask/preview", {"question": f"Does {HOSTILE} help bones?"}).text
    assert "<script>alert(1)</script>" not in page and not re.search(r"<img[^>]*onerror", page, flags=re.I)


def test_hostile_text_in_attribute_positions_cannot_break_out(site: Site) -> None:
    site.web.post("/profile/goal", {"statement": '" autofocus onfocus="alert(1)'})
    site.web.post("/log/capture", {"text": "x"})
    for page_path in ("/profile", "/log", "/"):
        page = site.text(page_path)
        assert not re.search(r'"\s+autofocus\s+onfocus="', page), page_path


def test_next_parameter_values_are_not_reflected_unescaped(site: Site) -> None:
    resp = site.web.post("/log/symptom", {"symptom": "tired", "next": '"><script>alert(1)</script>'})
    assert resp.status_code == 303 and "<script>" not in resp.headers["location"]
    assert "<script>alert(1)</script>" not in site.web.get(resp.headers["location"]).text
