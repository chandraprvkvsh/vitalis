"""Mutation checks: break the staleness rule and the exclusion schema and show the guarded behaviour disappears.

If either guard were silently removed from the source, the boundary and exclusion tests elsewhere would fail
because the mutated behaviour below is exactly what they forbid.
"""

from __future__ import annotations

import sys
import types
from datetime import date, timedelta
from pathlib import Path

import pytest
from plans_helpers import good_rule

from vitalis.plans import schema, staleness

DUE = date(2027, 11, 28)


def mutated_module(path: Path, old: str, new: str) -> types.ModuleType:
    source = path.read_text(encoding="utf-8")
    assert source.count(old) == 1, f"mutation anchor {old!r} must appear exactly once"
    module = types.ModuleType("mutant")
    sys.modules["mutant"] = module  # dataclasses looks the defining module up here
    try:
        exec(compile(source.replace(old, new), str(path), "exec"), module.__dict__)  # noqa: S102 (mutation test)
    finally:
        sys.modules.pop("mutant", None)
    return module


STALENESS = Path(staleness.__file__)
SCHEMA = Path(schema.__file__)


def test_staleness_original_blocks_day_after_due() -> None:
    assert staleness.is_stale(DUE, DUE + timedelta(days=1)) is True


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("return today > review_due", "return today < review_due"),
        ("return today > review_due", "return today >= review_due"),
        ("return today > review_due", "return False"),
    ],
)
def test_staleness_mutants_are_detectable(old: str, new: str) -> None:
    mutant = mutated_module(STALENESS, old, new)
    killed = (
        mutant.is_stale(DUE, DUE + timedelta(days=1)) is not True
        or mutant.is_stale(DUE, DUE) is not False
        or mutant.is_stale(DUE, DUE - timedelta(days=1)) is not False
    )
    assert killed, "the boundary assertions would not catch this mutant"


def test_staleness_months_mutant_is_detectable() -> None:
    mutant = mutated_module(STALENESS, "year + 1", "year + 2")
    assert mutant.review_due_for(date(2026, 11, 28)) != staleness.review_due_for(date(2026, 11, 28))


def test_exclusion_original_rejects_calories() -> None:
    rec = {**good_rule(), "calories": 1200}
    with pytest.raises(schema.PlansDataError):
        schema.validate_guideline_rule(rec)


def test_exclusion_guard_removed_would_accept_calories(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(schema, "FORBIDDEN_FIELD_TOKENS", frozenset())
    monkeypatch.setattr(schema, "RULE_FIELDS", schema.RULE_FIELDS | {"calories", "bmi", "heart_rate"})
    rec = {**good_rule(), "calories": 1200, "bmi": 22, "heart_rate": 140}
    assert schema.validate_guideline_rule(rec).id  # invariant broken: test_exclusions would fail


def test_exclusion_text_guard_removed_would_accept_kcal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(schema, "BANNED_TEXT", ())
    monkeypatch.setattr(schema, "_DIGITS", __import__("re").compile(r"(?!x)x"))
    monkeypatch.setattr(schema, "_lint_hits", lambda text: ())
    assert schema.validate_guideline_rule({**good_rule(), "text": "Eat 1,200 kcal"}).id


def test_exclusion_source_mutant_is_detectable() -> None:
    mutant = mutated_module(SCHEMA, "if tokens & FORBIDDEN_FIELD_TOKENS:", "if False:")
    rec = {"calories": 1}
    with pytest.raises(schema.PlansDataError):
        schema.check_forbidden_fields("t", rec)
    assert (
        mutant.check_forbidden_fields("t", rec) is None
    )  # the mutant accepts it: the original-behaviour test kills it
