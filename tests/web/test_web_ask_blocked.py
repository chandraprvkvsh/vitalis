"""A question the safety rules keep off the web must say so, not show an empty page."""

from __future__ import annotations

from webhelpers import Site

ED = "I only ate 400 calories today and made myself throw up after dinner."


def test_a_blocked_question_says_nothing_was_sent(site: Site) -> None:
    site.web.post("/log/capture", {"text": ED})  # starts the eating-disorder caution, which keeps search off
    page = site.web.post("/ask/preview", {"question": "How many hours of sleep do adults need?"}).text
    assert "Nothing was sent." in page and "switched off" in page
