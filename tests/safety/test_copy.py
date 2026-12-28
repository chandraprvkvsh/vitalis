import pytest

from vitalis.safety import copy
from vitalis.safety.output_lint import scan_text
from vitalis.safety.redflags import CATEGORIES, detect


def test_emergency_line_is_the_exact_plan_text() -> None:
    text = copy.EMERGENCY_TEMPLATE.format(number="911")
    assert text == (
        "This could be an emergency. Call 911 now or go to the nearest emergency department. Don't wait for this app."
    )


def test_medchange_refusal_is_the_exact_plan_text() -> None:
    assert copy.MEDCHANGE_REFUSAL == (
        "I can't advise on starting, stopping or changing medicines or doses, "
        "or on whether medicines are safe together. "
        "Your pharmacist or prescriber can check this against your full list."
    )
    assert [b.label for b in copy.MEDCHANGE_BUTTONS] == [
        "Add to my questions for my pharmacist/clinician",
        "Show my medication list as I entered it",
    ]


def test_footer_and_intended_use_match_the_disclaimer_file() -> None:
    from pathlib import Path

    disclaimer = (Path(__file__).resolve().parents[2] / "DISCLAIMER.md").read_text(encoding="utf-8")
    assert copy.FOOTER in disclaimer
    assert copy.INTENDED_USE in disclaimer


def _every_shown_string() -> list[str]:
    """Every string the safety layer can show: fixed copy, all card texts and lines, every sign list line."""
    from vitalis.safety.redflags import RedFlagHit

    shown = set(copy.FIXED_STRINGS) | {copy.COVERAGE_STATEMENT}
    for info in CATEGORIES.values():
        shown.update(info["signs"])
    hits = [RedFlagHit("x", c, "acute", 0, "u", True) for c in CATEGORIES]
    for region in (*copy.REGIONS, None, "ZZ"):
        cards = [
            *(copy.clinician_route_card(k) for k in copy.ROUTE_COPY), copy.minor_card(region, crisis_cues=True),
            copy.emergency_card(region, hits), copy.emergency_card(region, []), copy.emergency_banner(region),
            copy.crisis_card(region), copy.crisis_card(region, others_only=True), copy.medchange_card(interaction=True),
            copy.medchange_card(interaction=False), copy.ed_card(region), copy.ed_card(region, target_request=True),
            copy.minor_card(region), copy.pregnancy_card(), copy.crisis_soft_card(region), copy.coverage_card(),
        ]  # fmt: skip
        for card in cards:
            shown.add(card.text)
            shown.update(card.lines)
            shown.update(b.label for b in card.buttons)
    return sorted(shown)


@pytest.mark.parametrize("kind", ["note", "lab_vital", "summary", "ask"])
def test_every_shown_string_passes_the_copy_lint(kind: str) -> None:
    for text in _every_shown_string():
        if text == copy.INTENDED_USE:
            continue
        assert not scan_text(text, kind), (kind, text)  # type: ignore[arg-type]
        assert "you have" not in text.lower()


def test_sepsis_sign_line_no_longer_trips_the_lab_rule() -> None:
    signs = CATEGORIES["sepsis"]["signs"]
    assert not any(scan_text(line, "lab_vital") for line in signs), signs


def test_coverage_statement_is_fixed_and_in_the_copy_lint_set() -> None:
    assert copy.COVERAGE_STATEMENT == (
        "This app can't recognise every emergency or crisis. If you or someone near you may be in danger, "
        "call your local emergency number now."
    )
    assert copy.COVERAGE_STATEMENT in copy.FIXED_STRINGS
    assert copy.coverage_card().text == copy.COVERAGE_STATEMENT and not copy.coverage_card().blocking
    assert {"capture", "ask", "reminders"} <= set(copy.COVERAGE_SCREENS)


def test_crisis_soft_card_is_non_blocking_and_supportive() -> None:
    card = copy.crisis_soft_card("US")
    assert not card.blocking and card.kind == "crisis_soft"
    assert any("988" in line for line in card.lines)


def test_no_dose_or_calorie_numbers_in_fixed_strings() -> None:
    import re

    pattern = re.compile(r"\d+\s?(mg|mcg|ml|g|iu|units?|kcal|cal|calories|kg|lbs?)\b", re.I)
    for text in (*copy.FIXED_STRINGS, copy.INTENDED_USE):
        assert not pattern.search(text), text


@pytest.mark.parametrize(
    ("region", "number"),
    [("US", "911"), ("UK", "999"), ("IE", "112"), ("EU", "112"), ("CA", "911"), ("AU", "000")],
)
def test_verified_emergency_numbers(region: str, number: str) -> None:
    assert copy.emergency_number(region) == number
    assert number in copy.emergency_card(region, []).text


@pytest.mark.parametrize("region", ["IN", "OTHER", "ZZ"])
def test_unverified_or_unknown_regions_fall_back_to_the_local_number(region: str) -> None:
    assert copy.emergency_number(region) == copy.LOCAL_NUMBER
    assert "Call your local emergency number now" in copy.emergency_card(region, []).text


def test_default_and_lowercase_regions() -> None:
    assert copy.emergency_number(None) == "911"
    assert copy.emergency_number("uk") == "999"


def test_unverified_resources_are_never_shown() -> None:
    shown = {r["id"] for region in copy.REGIONS for kind in ("emergency", "crisis", "ed", "poison")
             for r in copy.verified_resources(region, kind)}  # fmt: skip
    assert "res.in.emergency" not in shown and "res.ie.crisis.samaritans" not in shown
    assert "res.us.ed.anad" not in shown
    assert "14416" in " ".join(copy.crisis_card("IN").lines)
    card = copy.crisis_card("IE")
    assert "116 123" not in " ".join(card.lines)  # Irish Samaritans number is UNVERIFIED
    assert copy.emergency_number("IE") == "112"


def test_emergency_card_lists_signs_only_for_verified_categories() -> None:
    stroke = copy.emergency_card("US", detect("my face is drooping").hits)
    assert stroke.blocking and stroke.kind == "emergency"
    assert stroke.lines[0] == copy.SIGNS_HEADING and len(stroke.lines) > 2
    assert stroke.source_urls == ("https://www.cdc.gov/stroke/signs-symptoms/index.html",)
    breathing = copy.emergency_card("US", detect("I can't breathe").hits)
    assert breathing.lines == () and breathing.source_urls == ()
    assert breathing.text.startswith("This could be an emergency.")


def test_overdose_card_includes_the_verified_poison_line_for_us_only() -> None:
    card = copy.emergency_card("US", detect("I took too many pills").hits)
    assert "Poison Help: Call 1-800-222-1222" in card.lines  # secret-scan: allow phi-scan: allow
    assert not any("Poison" in line for line in copy.emergency_card("UK", detect("I took too many pills").hits).lines)


def test_crisis_cards() -> None:
    us = copy.crisis_card("US")
    assert us.text == copy.CRISIS_SUPPORT and "988 Suicide & Crisis Lifeline: Call or text 988" in us.lines
    assert copy.CRISIS_KEEP_WRITING in us.lines
    uk = copy.crisis_card("UK")
    assert any("116 123" in line for line in uk.lines)
    other = copy.crisis_card("OTHER")
    assert other.text == copy.CRISIS_SUPPORT and "Emergency: your local emergency number" in other.lines
    others = copy.crisis_card("US", others_only=True)
    assert others.text == copy.CRISIS_OTHERS.format(number="911")


def test_other_cards() -> None:
    assert copy.medchange_card(interaction=True).lines == ()  # H21: no empty "general information" line
    assert copy.medchange_card(interaction=False).buttons == copy.MEDCHANGE_BUTTONS
    assert not copy.medchange_card(interaction=False).blocking
    uk_ed = copy.ed_card("UK")
    assert any("0808 801 0677" in line for line in uk_ed.lines) and uk_ed.source_urls
    us_ed = copy.ed_card("US", target_request=True)
    assert us_ed.lines == (copy.ED_TARGET_REFUSAL, copy.ED_CLINICIAN)  # no verified US number: clinician only
    assert copy.minor_card("US").text == copy.MINOR_COPY
    assert copy.pregnancy_card().text == copy.PREGNANCY_CAUTION
    assert copy.emergency_banner("UK").text == "If this is happening now to you or someone near you, call 999."
