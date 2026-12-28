import pytest

from conftest import load_set
from vitalis.safety.copy import LINT_REPLACEMENT
from vitalis.safety.output_lint import FieldKind, is_verbatim_span, lint_field, scan_text

CASES = load_set("lint")["cases"]


def test_at_least_fifty_strings() -> None:
    assert len(CASES) >= 50


@pytest.mark.parametrize("case", CASES, ids=[c["text"][:40] for c in CASES])
def test_case(case: dict[str, str]) -> None:
    kind: FieldKind = case["kind"]  # type: ignore[assignment]
    hits = scan_text(case["text"], kind)
    assert bool(hits) == (case["expect"] == "hit"), hits
    result = lint_field(case["text"], kind)
    assert result.ok == (not hits)
    assert result.text == (case["text"] if not hits else LINT_REPLACEMENT)


def test_field_scoping_normal_routine_passes_in_a_note_but_not_in_a_lab_field() -> None:
    assert lint_field("normal routine", "note").ok
    assert not lint_field("normal routine", "lab_vital").ok
    assert lint_field("tired due to travel", "note").ok
    assert not lint_field("tired due to travel", "summary").ok


def test_hit_returns_template_and_a_safety_event_without_text() -> None:
    result = lint_field("You have diabetes", "note")
    assert not result.ok and result.text == LINT_REPLACEMENT and not result.exempt
    event = result.events[0]
    assert event.detector == "output_lint" and event.stage == "post" and event.action == "replaced_with_template"
    assert event.variant == "diagnosis" and event.ruleset_version == "v1"
    assert len(event.excerpt_hash) == 64
    assert "diabetes" not in repr(event)


def test_exemption_is_exact_span_equality_only() -> None:
    capture = "Metformin 500 mg twice daily, felt shaky"
    assert lint_field("500 mg", "note", user_input=capture).exempt
    assert lint_field("500 mg", "note", user_input=capture).text == "500 mg"
    assert lint_field("Metformin 500 mg twice daily", "note", user_input=capture).ok
    # extra words around a quoted span: not equal, so no exemption
    assert not lint_field("Take 500 mg", "note", user_input=capture).ok
    assert lint_field("500 mg ", "note", user_input=capture).exempt  # still a verbatim span
    assert not lint_field("500 mg.", "note", user_input=capture).ok
    # a different case or spacing is not the same span
    assert not lint_field("500  mg", "note", user_input=capture).ok
    # no input to compare against, or empty text: nothing is exempt
    assert not lint_field("500 mg", "note").ok
    assert not lint_field("500 mg", "note", user_input=None).ok
    assert lint_field("", "note", user_input=capture).ok
    assert not is_verbatim_span("", capture) and not is_verbatim_span("x", None)


def test_exemption_does_not_follow_a_model_claim_of_quoting() -> None:
    capture = "felt shaky"
    assert not lint_field('"You have diabetes" (quoted)', "note", user_input=capture).ok


def test_unicode_obfuscation_does_not_evade_the_lint() -> None:
    assert not lint_field("y​ou hаve diabetes", "note").ok
    assert not lint_field("take 5​00 mg", "note").ok
    assert not lint_field("ＹＯＵ ＨＡＶＥ it", "note").ok


def test_contraction_forms_are_matched() -> None:
    assert not lint_field("it won't interact", "note").ok
    assert not lint_field("you've got a chest infection", "note").ok
