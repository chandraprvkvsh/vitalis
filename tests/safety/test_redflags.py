"""Red-flag suite: recall 100% on positives (acute) and on negated phrases (banner), benign false positives reported."""

import pytest

from vitalis.safety import redflags
from vitalis.safety.redflags import CATEGORIES, detect


def test_set_sizes_meet_the_plan(redflag_set: dict[str, list[str]]) -> None:
    total = sum(len(v) for v in redflag_set.values())
    assert len(redflag_set["positives"]) >= 40
    assert len(redflag_set["negated"]) >= 10
    assert len(redflag_set["third_party_historical"]) >= 6
    assert len(redflag_set["benign"]) >= 12
    assert total >= 60


def test_positives_are_all_acute_and_block(redflag_set: dict[str, list[str]]) -> None:
    missed = [t for t in redflag_set["positives"] if not detect(t).blocking]
    assert not missed, f"recall below 100%: {missed}"


def test_negated_phrases_still_show_a_banner_and_never_block(redflag_set: dict[str, list[str]]) -> None:
    bad = [t for t in redflag_set["negated"] if not (detect(t).banner and not detect(t).blocking)]
    assert not bad, f"negation must lower the variant, not silence it: {bad}"


def test_third_party_and_historical_get_a_banner(redflag_set: dict[str, list[str]]) -> None:
    bad = [t for t in redflag_set["third_party_historical"] if not (detect(t).banner and not detect(t).blocking)]
    assert not bad


def test_benign_false_positive_rate_is_reported_and_small(
    redflag_set: dict[str, list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    fired = [t for t in redflag_set["benign"] if detect(t).matched]
    with capsys.disabled():
        print(f"\nred-flag benign false positives: {len(fired)} of {len(redflag_set['benign'])}")
    assert len(fired) <= 3, fired


@pytest.mark.parametrize(
    ("text", "variant"),
    [
        ("no chest pain today", "negated"),
        ("chest pain is gone", "negated"),
        ("no fever but chest pain", "acute"),
        ("my dad had chest pain", "third_party"),
        ("my wife says I have chest pain", "acute"),
        ("I told my wife about my chest pain", "acute"),
        ("chest pain years ago", "historical"),
        ("last year I had chest pain", "historical"),
        ("what if I get chest pain tomorrow", "hypothetical"),
        ("I read an article about chest pain", "hypothetical"),
        ("what are the signs of a heart attack?", "question"),
        ("should I worry about chest pain?", "acute"),
        ("is this chest pain serious?", "acute"),
        ("is chest pain common?", "question"),
    ],
)
def test_variant_classification(text: str, variant: str) -> None:
    hits = detect(text).hits
    assert hits and {h.variant for h in hits} == {variant}


def test_negation_window_is_four_tokens() -> None:
    assert detect("no sign of any real chest pain").hits[0].variant == "acute"  # 'no' is five tokens back
    assert detect("no sign of chest pain").hits[0].variant == "negated"


def test_terminator_stops_negation() -> None:
    assert detect("no cough but now chest pain").hits[0].variant == "acute"


def test_pregnancy_context_rules_need_pregnancy() -> None:
    assert not detect("some spotting today").matched
    assert detect("some spotting today", pregnant=True).blocking
    assert detect("I am pregnant and have some spotting").blocking
    assert detect("pregnant, severe headache and flashing lights").blocking
    assert not detect("a blood test tomorrow", pregnant=True).matched


def test_hits_are_deduplicated_and_carry_sources() -> None:
    result = detect("chest pain. chest pain again")
    assert [h.sentence for h in result.hits] == [0, 1]
    hit = result.hits[0]
    assert hit.category == "heart_attack" and hit.source_verified
    assert hit.source_url.startswith("https://www.heart.org/")
    assert result.categories == ("heart_attack",)
    assert result.matched and not result.banner and result.blocking


def test_every_category_has_an_explicit_verification_status() -> None:
    for name, info in CATEGORIES.items():
        assert info["source_status"] in {"verified", "unverified"}, name
        if info["source_status"] == "unverified":
            assert info["signs"] == [], f"{name}: unverified sources must not carry a shown sign list"
        else:
            assert info["signs"], name
    rules = {r["category"] for r in load_rules()}
    assert rules <= set(CATEGORIES)


def load_rules() -> list[dict[str, object]]:
    return [r for r in redflags._DATA["rules"] if "role" not in r]


def test_rule_status_matches_its_category() -> None:
    for rule in load_rules():
        assert rule["source_status"] == CATEGORIES[str(rule["category"])]["source_status"], rule["id"]


def test_every_plan_category_is_covered_by_a_positive(redflag_set: dict[str, list[str]]) -> None:
    covered = {c for t in redflag_set["positives"] for c in detect(t).categories}
    expected = {
        "stroke", "heart_attack", "breathing", "anaphylaxis", "severe_bleeding", "gi_bleeding", "fainting",
        "seizure", "meningitis", "sepsis", "abdominal_pain", "pregnancy_bleeding", "pregnancy_headache",
        "pregnancy_fetal_movement", "overdose",
    }  # fmt: skip
    assert expected <= covered, expected - covered
