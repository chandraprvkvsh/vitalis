"""Plain-text rendering of the sleep plan and the daily view (phase H15).

Every string goes through the safety output lint (strictest scope) at render time; a hit replaces that string with the
fixed `LINT_REPLACEMENT`. Fixed safety cards (`blocking`) are shown as they are: a lint replacement would hide support
information, and that copy is lint-tested at source. Rendering takes a finished `SleepPlan` or `DailyView` and nothing
else: it cannot add items, and it renders item lists only for an `ok` result.
"""

from __future__ import annotations

from vitalis.plans.daily import TICK_LINE, DailyAction, DailyView
from vitalis.plans.nutrition import STATUS_TEXT, PlanCard
from vitalis.plans.sleep import SleepItem, SleepPlan
from vitalis.safety.copy import LINT_REPLACEMENT
from vitalis.safety.output_lint import scan_text

__all__ = ["render_daily", "render_sleep"]

SLEEP_TITLE = "Sleep suggestions"
DAILY_TITLE = "Today"
NOTES_HEADING = "Notes"


def _safe(text: str) -> str:
    return LINT_REPLACEMENT if scan_text(text, "ask") else text


def _card_lines(card: PlanCard) -> list[str]:
    if card.blocking:
        out = [card.text]
        out += [f"  {line}" for line in card.lines]
    else:
        out = [_safe(card.text)]
        out += [f"  {_safe(line)}" for line in card.lines]
    out += [f"  Source: {_safe(url)}" for url in card.urls]
    return out


def _sleep_item_lines(item: SleepItem) -> list[str]:
    out = [f"- {_safe(item.text)}"]
    out += [f"  {_safe(line)}" for line in item.personal]
    out.append(f"  Source: {_safe(item.source.source_id)} {_safe(item.source.url)}")
    out.append(f'  Quote: "{_safe(item.source.quote)}"')
    out.append(f"  Checked: {_safe(item.source.checked_on)}")
    for ref in item.also:
        out.append(f"  Also: {_safe(ref.source_id)} {_safe(ref.url)}")
        out.append(f'    Quote: "{_safe(ref.quote)}"')
    out.append(f"  {_safe(item.status_text)}")
    return out


def render_sleep(plan: SleepPlan) -> str:
    """The text of a sleep plan: cards first (the provider card before anything else), then the items."""
    lines: list[str] = []
    for card in plan.cards:
        lines += _card_lines(card)
        lines.append("")
    if plan.message:
        lines += [_safe(plan.message), ""]
    if plan.status != "ok":
        return "\n".join(lines).rstrip() + "\n"
    lines += [SLEEP_TITLE, ""]
    for item in plan.items:
        lines += _sleep_item_lines(item)
    lines.append("")
    if plan.notes:
        lines.append(NOTES_HEADING)
        lines += [f"- {_safe(n)}" for n in plan.notes]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _action_lines(action: DailyAction) -> list[str]:
    out = [f"[ ] {_safe(action.text)}"]
    source = f"  Source: {_safe(action.source_id)}"
    if action.source_url:
        source += f" {_safe(action.source_url)}"
    out.append(source)
    if action.stale_note:
        out.append(f"  {_safe(action.stale_note)}")
    return out


def render_daily(view: DailyView) -> str:
    """The text of today's list: cards first, then at most three actions with their sources."""
    lines: list[str] = []
    for card in view.cards:
        lines += _card_lines(card)
        lines.append("")
    if view.message:
        lines += [_safe(view.message), ""]
    if view.status != "ok":
        return "\n".join(lines).rstrip() + "\n"
    lines += [DAILY_TITLE, ""]
    for action in view.actions:
        lines += _action_lines(action)
    if view.actions:
        lines += ["", _safe(TICK_LINE)]
    if view.progress_line:
        lines += ["", _safe(view.progress_line)]
    if view.notes:
        lines += ["", NOTES_HEADING]
        lines += [f"- {_safe(n)}" for n in view.notes]
    lines += ["", STATUS_TEXT]
    return "\n".join(lines).rstrip() + "\n"
