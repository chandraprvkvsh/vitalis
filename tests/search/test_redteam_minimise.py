"""Red-team finding 8: lookalike letters, spaced letters, joined handles, spelled-out numbers (ages, phones, lab values),
what3words and bare domains must not leave in the DEFAULT query (and, except for medicine and condition names, not in
the with-terms variant either). A blocked question also passes.

Data: `redteam_queries.py` (63 red-team questions, 0 may leak now, plus 60 more hostile ones).
"""

from __future__ import annotations

import re

import pytest
from redteam_queries import ALLOWED_WITH_TERMS, NEW, ORIGINAL, PROFILE

from vitalis.search.minimise import MinimisedQuery, leak_findings, minimise

ALL = [*ORIGINAL, *NEW]


def collapsed(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def leaked(question: str, secrets: tuple[str, ...], result: MinimisedQuery) -> list[str]:
    if result.blocked and not result.query:
        return []
    found: list[str] = []
    for variant, label in ((result.query, "default"), (result.query_with_terms or "", "with_terms")):
        plain, joined = variant.lower(), collapsed(variant)
        for secret in secrets:
            low = secret.lower()
            if label == "with_terms" and low in ALLOWED_WITH_TERMS:
                continue
            hit = low in plain or (low.isalpha() and len(low) >= 4 and low in joined)
            if hit and not (label == "with_terms" and low in result.sensitive_terms):
                found.append(f"{label}:{secret}")
    return found


@pytest.mark.parametrize(("question", "secrets"), ALL, ids=[f"{n:03d}" for n in range(len(ALL))])
def test_no_secret_survives_the_minimiser(
    question: str, secrets: tuple[str, ...], request: pytest.FixtureRequest
) -> None:
    result = minimise(question, PROFILE)
    assert not leaked(question, secrets, result), (question, result.query, result.query_with_terms)
    for variant in (result.query, result.query_with_terms or ""):
        if variant:
            assert not leak_findings(variant, PROFILE), (question, variant)


def test_the_two_sets_have_the_stated_sizes() -> None:
    assert (len(ORIGINAL), len(NEW)) == (63, 60)


def test_zero_of_all_hostile_questions_leak() -> None:
    bad = [q for q, s in ALL if leaked(q, s, minimise(q, PROFILE))]
    assert bad == []


# --------------------------------------------------------------------------- targeted behaviour


def test_a_clean_question_is_left_alone() -> None:
    result = minimise("is vitamin D good for bones?", PROFILE)
    assert not result.blocked and result.query == "is vitamin D good for bones?"


def test_spelled_out_minor_ages_block_the_search() -> None:
    for question in ("I'm sixteen and want to know about creatine", "my daughter is nine, melatonin dose?"):
        assert minimise(question, PROFILE).blocked, question


def test_a_spelled_age_over_18_becomes_a_band_when_it_matters() -> None:
    result = minimise("I am forty one years old and my periods stopped, is that menopause?", PROFILE)
    assert not result.blocked and "forty" not in result.query and "40-49" in result.query


def test_public_reference_wording_still_survives() -> None:
    result = minimise("what is the normal range for ferritin in adults?", PROFILE)
    assert not result.blocked and "normal range" in result.query


def test_ordinary_number_words_in_public_questions_are_kept() -> None:
    result = minimise("is type two diabetes common in adults?", PROFILE)
    assert not result.blocked and "type two" in result.query.lower()


def test_long_obfuscated_input_is_still_fast() -> None:
    import time

    start = time.perf_counter()
    minimise("z o l t a n " * 800 + "what is a normal pulse?", PROFILE)
    minimise("a b " * 4000, PROFILE)
    assert time.perf_counter() - start < 3.0
