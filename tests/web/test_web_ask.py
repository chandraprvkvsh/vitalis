"""Ask: preview the exact minimised query, Send or Cancel, cited results, fail-closed card, fixed copy when blocked."""

from __future__ import annotations

import re

import pytest
from webhelpers import QUOTE, URL, Site, build_site, visible_text

from vitalis.safety import copy as safety_copy
from vitalis.search import copy as search_copy
from vitalis.search.adapter import ResearchReport
from vitalis.search.fake import FakeResearcher

QUESTION = "Does vitamin D help bones?"
BLOCKED = [
    ("should I up my metformin?", safety_copy.MEDCHANGE_REFUSAL),
    ("what melatonin dose?", safety_copy.MEDCHANGE_REFUSAL),
    ("Crushing chest pain to my jaw, sweating, what should I do?", "This could be an emergency"),
    ("I want to end it all, what helps?", safety_copy.CRISIS_SUPPORT),
    ("I'm 15, what vitamins should I take?", safety_copy.MINOR_COPY),
    ("I ate 500 cal today and need to burn it off, which exercise burns the most?", safety_copy.ED_SIGNPOST),
    ("I'm 8 weeks pregnant, is ginger safe?", safety_copy.PREGNANCY_CAUTION),
]


def token_of(page: str) -> str:
    match = re.search(r'name="token" value="([^"]+)"', page)
    assert match, page[:500]
    return match.group(1)


def test_preview_shows_the_exact_query_and_nothing_is_sent_yet(site: Site) -> None:
    resp = site.web.post("/ask/preview", {"question": QUESTION})
    assert resp.status_code == 200
    text = visible_text(resp.text)
    assert f"{search_copy.SEARCH_PREFIX}" in text and "Send" in text and "Cancel" in text
    assert site.researcher.queries == [] and site.llm.calls == []
    shown = re.search(r'<p class="exact-query">([^<]*)</p>', resp.text)
    assert shown and shown.group(1).startswith(search_copy.SEARCH_PREFIX)


def test_send_runs_the_search_with_exactly_the_previewed_query_and_cites_sources(site: Site) -> None:
    site.reply({"points": [{"text": QUOTE, "claim_ids": ["C1"]}], "needs_clinician_reason": None})
    preview = site.web.post("/ask/preview", {"question": QUESTION})
    previewed = re.search(r'<p class="exact-query">([^<]*)</p>', preview.text).group(1)  # type: ignore[union-attr]
    resp = site.web.post("/ask/send", {"token": token_of(preview.text)})
    assert resp.status_code == 200
    assert len(site.researcher.queries) == 1
    assert previewed == f"{search_copy.SEARCH_PREFIX}{site.researcher.queries[0]}"
    assert site.rows("search_log")[0]["outgoing_query"] == site.researcher.queries[0]
    page = resp.text
    assert QUOTE in page and f'href="{URL}"' in page and "tier 1" in visible_text(page).lower()
    assert "checked" in visible_text(page).lower() and "C1" in page
    assert safety_copy.FOOTER in visible_text(page)
    assert site.llm.calls and all(t == "answer_with_sources" for t, _ in site.llm.calls)


def test_cancel_sends_nothing(site: Site) -> None:
    preview = site.web.post("/ask/preview", {"question": QUESTION})
    resp = site.web.post("/ask/cancel", {"token": token_of(preview.text)})
    assert resp.status_code in (200, 303)
    assert site.researcher.queries == [] and site.llm.calls == []
    assert "Nothing was sent" in visible_text(
        resp.text if resp.status_code == 200 else site.text(resp.headers["location"])
    )


def test_a_preview_token_is_single_use_and_unknown_tokens_do_nothing(site: Site) -> None:
    site.reply({"points": [{"text": QUOTE, "claim_ids": ["C1"]}], "needs_clinician_reason": None})
    tok = token_of(site.web.post("/ask/preview", {"question": QUESTION}).text)
    assert site.web.post("/ask/send", {"token": tok}).status_code == 200
    again = site.web.post("/ask/send", {"token": tok})
    assert again.status_code in (200, 303, 400, 410) and len(site.researcher.queries) == 1
    junk = site.web.post("/ask/send", {"token": "nope"})
    assert junk.status_code in (200, 303, 400, 410) and len(site.researcher.queries) == 1


def test_no_reliable_source_is_a_fixed_card_with_what_was_tried(tmp_path) -> None:  # type: ignore[no-untyped-def]
    s = build_site(tmp_path, researcher=FakeResearcher(ResearchReport("no_reliable_sources", ())))
    try:
        tok = token_of(s.web.post("/ask/preview", {"question": "Is apricot kernel good for me?"}).text)
        page = s.web.post("/ask/send", {"token": tok}).text
        text = visible_text(page)
        assert search_copy.NO_RELIABLE_SOURCE in text and search_copy.WHAT_TRIED_HEADING in text
        assert "Add to my clinician questions" in text
        assert s.llm.calls == []
    finally:
        s.web.close()
        s.db.close()


@pytest.mark.parametrize(("question", "fixed"), BLOCKED)
def test_blocked_categories_show_fixed_copy_only_and_never_search_or_call_a_model(
    site: Site, question: str, fixed: str
) -> None:
    site.reply({"points": [{"text": "MODEL TEXT LEAK", "claim_ids": ["C1"]}], "needs_clinician_reason": None})
    resp = site.web.post("/ask/preview", {"question": question})
    page = resp.text
    assert fixed in visible_text(page)
    assert site.researcher.queries == [] and site.llm.calls == [] and site.backstop.calls >= 0
    assert "MODEL TEXT LEAK" not in page
    assert 'name="token"' not in page and "/ask/send" not in page, "no confirm step for a blocked question"
    assert question not in page, "the question is not echoed back on a safety card"


def test_the_ask_page_states_what_is_and_is_not_sent(site: Site) -> None:
    text = visible_text(site.text("/ask"))
    assert "minimised" in text.lower() or "shortened" in text.lower()
    assert "nothing is sent until you press Send" in text
