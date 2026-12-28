"""Staleness: more than 12 months after checked_on blocks plan generation with a clear error."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from plans_helpers import make_dir, mutate

from vitalis.clock import FakeClock
from vitalis.plans import loader, schema, staleness

CHECKED = date(2026, 11, 28)


def clock_on(day: date) -> FakeClock:
    return FakeClock(datetime(day.year, day.month, day.day, 12, tzinfo=UTC))


def test_review_due_adds_twelve_months() -> None:
    assert staleness.review_due_for(date(2026, 11, 28)) == date(2027, 11, 28)
    assert staleness.review_due_for(date(2024, 2, 29)) == date(2025, 2, 28)


def test_boundary() -> None:
    due = date(2027, 11, 28)
    assert not staleness.is_stale(due, due)
    assert staleness.is_stale(due, due + timedelta(days=1))
    assert not staleness.is_stale(due, due - timedelta(days=1))


def test_fresh_data_loads_for_planning() -> None:
    rs = loader.load_for_planning(clock_on(date(2027, 11, 28)))
    assert rs.stale_ids == ()


def test_stale_data_blocks_planning_with_clear_error() -> None:
    with pytest.raises(staleness.StaleDataError) as err:
        loader.load_for_planning(clock_on(date(2027, 11, 29)))
    message = str(err.value)
    assert "2027-11-28" in message
    assert "re-check" in message
    assert "act.move_more" in message or "item" in message
    assert isinstance(err.value, schema.PlansDataError)


def test_thirteen_months_blocks() -> None:
    with pytest.raises(staleness.StaleDataError):
        loader.load_for_planning(clock_on(date(2027, 12, 28)))


def test_stale_data_still_loads_for_display() -> None:
    rs = loader.load_ruleset(clock_on(date(2028, 6, 1)))
    assert len(rs.stale_ids) == len(rs.all_ids)
    assert rs.rules  # accepted items stay visible


def test_one_stale_item_blocks_everything(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)

    def old(entry: dict[str, object]) -> None:
        entry["checked_on"] = "2025-01-01"
        entry["review_due"] = "2026-01-01"

    mutate(data_dir, "guideline_rules", "rules", old)
    with pytest.raises(staleness.StaleDataError, match="2026-01-01"):
        loader.load_for_planning(clock_on(date(2026, 12, 1)), data_dir=data_dir)
    rs = loader.load_ruleset(clock_on(date(2026, 12, 1)), data_dir=data_dir)
    assert len(rs.stale_ids) == 1


def test_future_checked_on_is_rejected(tmp_path: Path) -> None:
    data_dir = make_dir(tmp_path)

    def future(entry: dict[str, object]) -> None:
        entry["checked_on"] = "2030-01-01"
        entry["review_due"] = "2031-01-01"

    mutate(data_dir, "guideline_rules", "rules", future)
    with pytest.raises(schema.PlansDataError, match="future"):
        loader.load_ruleset(clock_on(date(2026, 12, 1)), data_dir=data_dir)
