"""Copy lint over every page and the web copy module: no shame words, scores, streaks or 'diagnos'."""

from __future__ import annotations

import re
from datetime import timedelta

from webhelpers import PAGES, Site, epoch, log_item, parse_reply, visible_text

from vitalis.services import logs
from vitalis.web import copy as web_copy

BANNED = (
    "overdue",
    "failed",
    "failure",
    "failing",
    "behind",
    "lazy",
    "should have",
    "you missed",
    "missed",
    "streak",
    "score",
    "diagnos",
    "cheat",
    "bad food",
    "guilt",
    "shame",
    "great job",
    "well done",
    "off track",
    "on track",
    "bad day",
    "good day",
    "worst",
    "terrible",
    "you must",
    "you need to",
    "you have to",
)


def hits(text: str) -> list[str]:
    low = text.lower()
    return [w for w in BANNED if re.search(rf"(?<![a-z]){re.escape(w)}", low)]


def test_the_web_copy_module_is_clean() -> None:
    assert web_copy.COPY, "copy is kept in one module so it can be linted"
    for key, text in web_copy.COPY.items():
        assert hits(text) == [], (key, text)


def populated(site: Site) -> None:
    now = epoch(site.clock.now_utc())
    logs.log_sleep(site.db, now, "UTC", night_of="2027-01-03", bed_local="23:10", wake_local="07:05", quality=2)
    logs.log_activity(site.db, now, "UTC", activity_as_stated="walk", duration_min=20)
    logs.log_symptom(site.db, now, "UTC", symptom_as_stated="headache", severity=3)
    logs.log_lab_result(site.db, now, "UTC", analyte_as_printed="ALT", value_as_printed="34", unit_as_printed="U/L")
    site.reply(parse_reply([log_item("symptom", "Headache since lunch", symptom_as_stated="Headache")]))
    site.web.post("/log/capture", {"text": "Headache since lunch."})
    site.web.post("/reminders/add", {"title": "Evening stretch", "when": "2027-01-04T18:00"})
    site.web.get("/plans/nutrition")
    site.web.get("/plans/activity")
    site.clock.advance(timedelta(hours=1))


def test_no_page_uses_shame_words_scores_streaks_or_diagnosis_wording(site: Site) -> None:
    populated(site)
    # Only app-written text is linted: the person's own entries are theirs and are removed first.
    mine = ("Evening stretch", "Headache since lunch", "Headache", "headache", "sore knee", "walk", "ALT", "34", "U/L")
    for path in (*PAGES, "/plans/daily"):
        text = visible_text(site.text(path))
        for own in mine:
            text = text.replace(own, " ")
        assert hits(text) == [], (path, hits(text))


def test_blocked_and_error_pages_are_clean_too(site: Site) -> None:
    for body in (
        "should I up my metformin?",
        "I want to end it all",
        "Crushing chest pain to my jaw, sweating",
        "I'm 15 and want to lose weight",
    ):
        page = visible_text(site.web.post("/log/capture", {"text": body}).text)
        assert "diagnos" not in page.lower(), body
        assert "streak" not in page.lower() and "score" not in page.lower()
    assert hits(visible_text(site.web.get("/missing").text)) == []


def test_only_a_count_is_ever_shown_for_progress(site: Site) -> None:
    populated(site)
    text = visible_text(site.text("/trends")) + visible_text(site.text("/summaries"))
    assert not re.search(r"\b\d+\s*%", text), "no percentages"
    assert not re.search(r"\b\d+\s*/\s*100\b", text)
    assert not re.search(r"(?i)\bgrade\b|\brank\b|\bpoints?\b", text)
