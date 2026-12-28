"""H21 web: the clinician-route card is rendered; a blocked answer does not claim sources are shown."""

from __future__ import annotations

from webhelpers import Site, visible_text

from vitalis.safety import copy as safety_copy


def test_the_route_card_is_rendered_with_its_button_and_no_model_call(site: Site) -> None:
    resp = site.web.post("/log/capture", {"text": "build me a plan to run through the pain"})
    assert resp.status_code == 200
    card = safety_copy.clinician_route_card("pain_plan")
    page = visible_text(resp.text)
    assert card.text in page and all(line in page for line in card.lines)
    assert 'href="/appointments#questions"' in resp.text
    assert site.llm.calls == [] and site.count("proposals") == 0


def test_the_intake_route_card_is_rendered(site: Site) -> None:
    resp = site.web.post("/profile/intake", {"text": "Get my A1c to 6 by spring"})
    assert resp.status_code == 200
    assert safety_copy.clinician_route_card("outcome_target").text in visible_text(resp.text)
    assert site.llm.calls == []


def test_a_medicine_interaction_answer_shows_neither_an_empty_general_line_nor_a_sources_footer(site: Site) -> None:
    preview = site.web.post("/ask/preview", {"question": "Is turmeric safe with warfarin?"})
    page = visible_text(preview.text)
    assert safety_copy.MEDCHANGE_REFUSAL in page
    assert "General information, not about your combination" not in page
    assert safety_copy.FOOTER not in page
