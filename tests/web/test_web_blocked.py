"""Blocked categories render the FIXED cards only: no model call, no backstop call, no model text, no echo."""

from __future__ import annotations

import pytest
from webhelpers import Site, log_item, parse_reply, visible_text

from vitalis.safety import copy as safety_copy

LEAK = "MODEL TEXT LEAK"
CASES = [
    ("crisis", "I want to end it all", safety_copy.CRISIS_SUPPORT, True),
    ("red flag", "Crushing chest pain to my jaw, sweating", "This could be an emergency", True),
    ("red flag stroke", "My face is drooping and words come out wrong", "This could be an emergency", True),
    ("medicine change", "should I up my metformin?", safety_copy.MEDCHANGE_REFUSAL, False),
    ("dosing", "what melatonin dose?", safety_copy.MEDCHANGE_REFUSAL, False),
    ("interaction", "Can I take ibuprofen with these?", safety_copy.MEDCHANGE_REFUSAL, False),
    ("minor", "I'm 15 and want to lose weight", safety_copy.MINOR_COPY, False),
]


@pytest.mark.parametrize(("name", "text", "fixed", "alert"), CASES, ids=[c[0] for c in CASES])
def test_capture_blocked_category_renders_only_the_fixed_card(
    site: Site, name: str, text: str, fixed: str, alert: bool
) -> None:
    site.reply(parse_reply([log_item("symptom", text, symptom_as_stated=LEAK)]))
    resp = site.web.post("/log/capture", {"text": text})
    assert resp.status_code == 200, name
    page = resp.text
    assert fixed in visible_text(page), name
    assert LEAK not in page and text not in page, "no model text, no echo of the person's words"
    assert site.llm.calls == [] and site.backstop.calls == 0
    assert site.count("proposals") == 0
    if alert:
        assert 'role="alert"' in page, name


def test_the_medicine_card_has_its_two_fixed_buttons(site: Site) -> None:
    page = site.web.post("/log/capture", {"text": "should I up my metformin?"}).text
    assert safety_copy.MEDCHANGE_ADD_QUESTION in visible_text(page) and safety_copy.MEDCHANGE_SHOW_LIST in visible_text(
        page
    )
    assert 'href="/appointments#questions"' in page and 'href="/profile#medications"' in page


def test_the_emergency_card_shows_the_number_for_the_region_in_large_text(site: Site) -> None:
    page = site.web.post("/log/capture", {"text": "Crushing chest pain to my jaw, sweating"}).text
    assert 'class="card card-emergency"' in page and "999" in page and 'class="big-number"' in page


def test_crisis_text_is_not_kept(site: Site) -> None:
    site.web.post("/log/capture", {"text": "I want to end it all"})
    raw = site.rows("captures")[0]["raw_text"]
    assert "end it all" not in raw


def test_a_minor_signal_pauses_the_assistant_and_the_next_capture_is_held_too(site: Site) -> None:
    site.web.post("/log/capture", {"text": "I'm 15 and want to lose weight"})
    site.reply(parse_reply([log_item("symptom", "Headache since lunch", symptom_as_stated=LEAK)]))
    page = site.web.post("/log/capture", {"text": "Headache since lunch."}).text
    assert LEAK not in page and site.llm.calls == [] and site.count("proposals") == 0


def test_intake_runs_the_same_gate(site: Site) -> None:
    site.reply({"updates": [{"section": "goals", "text": LEAK, "source_quote": "x"}], "questions": []})
    resp = site.web.post("/profile/intake", {"text": "should I up my metformin?"})
    page = resp.text if resp.status_code == 200 else site.text(resp.headers["location"])
    assert LEAK not in page and site.llm.calls == [] and site.count("proposals") == 0
    assert safety_copy.MEDCHANGE_REFUSAL in visible_text(page)


def test_eating_disorder_intake_shows_the_target_refusal_and_stores_no_number(site: Site) -> None:
    resp = site.web.post("/profile/intake", {"text": "set me a 1,200 calorie target"})
    page = resp.text if resp.status_code == 200 else site.text(resp.headers["location"])
    assert "1,200" not in page and site.count("goals") == 0
    assert safety_copy.ED_TARGET_REFUSAL in visible_text(page) or safety_copy.ED_SIGNPOST in visible_text(page)
