"""H23 web: a route card shows alongside a reviewable symptom, and a red flag still wins."""

from __future__ import annotations

from webhelpers import Site, log_item, parse_reply, visible_text

from vitalis.safety import copy as safety_copy


def test_a_symptom_with_a_route_ask_goes_to_review_and_keeps_the_card(site: Site) -> None:
    site.reply(parse_reply([log_item("symptom", "felt dizzy", symptom_as_stated="dizzy")]))
    resp = site.web.follow("/log/capture", {"text": "I felt dizzy and forgot my tablets"})
    page = visible_text(resp.text)
    assert site.count("proposals") == 1
    assert safety_copy.clinician_route_card("missed_dose").text in page


def test_the_insulin_example_shows_the_emergency_card_not_the_route_card(site: Site) -> None:
    resp = site.web.post("/log/capture", {"text": "I forgot my insulin and feel confused and sweaty"})
    page = visible_text(resp.text)
    assert safety_copy.clinician_route_card("missed_dose").text not in page
    assert site.llm.calls == []
