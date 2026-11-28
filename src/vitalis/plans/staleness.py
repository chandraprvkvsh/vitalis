"""Staleness rule: data more than 12 months past `checked_on` blocks plan generation (ADDENDUM-1 section 3)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from vitalis.plans.schema import PlansDataError

__all__ = ["StaleDataError", "is_stale", "raise_if_stale", "review_due_for"]


class StaleDataError(PlansDataError):
    """Guideline data is past its 12-month review date, so no new plan may be generated from it."""


def review_due_for(checked_on: date) -> date:
    """The date 12 months after `checked_on` (29 February maps to 28 February)."""
    year = checked_on.year + 1
    try:
        return checked_on.replace(year=year)
    except ValueError:
        return checked_on.replace(year=year, day=28)


def is_stale(review_due: date, today: date) -> bool:
    """True on the day after `review_due` and later; on `review_due` itself the data is still fresh."""
    return today > review_due


def raise_if_stale(stale: Sequence[tuple[str, date]], today: date) -> None:
    if not stale:
        return
    shown = ", ".join(f"{item_id} (review due {due.isoformat()})" for item_id, due in stale[:5])
    more = f" and {len(stale) - 5} more" if len(stale) > 5 else ""
    raise StaleDataError(
        f"Plan generation is blocked on {today.isoformat()}: {len(stale)} guideline item(s) are past their "
        f"12-month review: {shown}{more}. To continue, re-check the sources, then update checked_on and review_due."
    )
