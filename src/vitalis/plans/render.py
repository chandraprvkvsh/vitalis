"""Plain-text rendering of plans (phase H13: nutrition section; phase H14: activity section).

Every string goes through the safety output lint (strictest scope) at render time; a hit replaces that string with the
fixed `LINT_REPLACEMENT`. Rendering takes a finished `NutritionPlan` and nothing else: it cannot add items, and it
renders list sections only for an `ok` plan, so blocked, card-only and refused plans can never show a list.
"""

from __future__ import annotations

from vitalis.plans.activity import ActivityItem, ActivityPlan
from vitalis.plans.nutrition import NutritionPlan, PlanCard, SuggestionItem
from vitalis.safety.copy import LINT_REPLACEMENT
from vitalis.safety.output_lint import scan_text

__all__ = ["render_activity", "render_nutrition"]

TITLE = "Food pattern suggestions for this week"
OFTEN = "Often"
LESS_OFTEN = "Less often"
ALLERGY_HEADING = "Your allergy notes"
NOTES_HEADING = "Notes"


def _safe(text: str) -> str:
    return LINT_REPLACEMENT if scan_text(text, "ask") else text


def _card_lines(card: PlanCard) -> list[str]:
    out = [_safe(card.text)]
    out += [f"  {_safe(line)}" for line in card.lines]
    out += [f"  Source: {_safe(url)}" for url in card.urls]
    return out


def _item_lines(item: SuggestionItem) -> list[str]:
    out = [f"- {_safe(item.text)}"]
    if item.examples:
        out.append(f"  Examples: {_safe(', '.join(item.examples))}")
    out += [f"  {_safe(h)}" for h in item.hints]
    out.append(f"  Source: {_safe(item.source.source_id)} {_safe(item.source.url)}")
    out.append(f'  Quote: "{_safe(item.source.quote)}"')
    out.append(f"  Checked: {_safe(item.source.checked_on)}")
    for ref in item.also:
        out.append(f"  Also: {_safe(ref.source_id)} {_safe(ref.url)}")
        out.append(f'    Quote: "{_safe(ref.quote)}"')
    if item.badge:
        out.append(f"  {_safe(item.badge)}")
    out.append(f"  {_safe(item.status_text)}")
    return out


def render_nutrition(plan: NutritionPlan) -> str:
    """The text of a nutrition plan: cards first, then (only for an ok plan) the Often and Less often lists."""
    lines: list[str] = []
    for card in plan.cards:
        lines += _card_lines(card)
        lines.append("")
    if plan.message:
        lines += [_safe(plan.message), ""]
    if plan.status != "ok":
        return "\n".join(lines).rstrip() + "\n"
    lines += [TITLE, ""]
    for heading, key in ((OFTEN, "often"), (LESS_OFTEN, "less_often")):
        chosen = [i for i in plan.items if i.list == key]
        if chosen:
            lines.append(heading)
            for item in chosen:
                lines += _item_lines(item)
            lines.append("")
    if plan.allergy_lines:
        lines.append(ALLERGY_HEADING)
        lines += [f"- {_safe(x)}" for x in plan.allergy_lines]
        lines.append("")
    if plan.notes:
        lines.append(NOTES_HEADING)
        lines += [f"- {_safe(n)}" for n in plan.notes]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- activity (phase H14, additive)

ACTIVITY_TITLE = "Activity and recovery for this week"
STRUCTURE_HEADING = "This week (a proposal: nothing changes until you accept)"
GUIDANCE_HEADING = "Guidance"
RECOVERY_HEADING = "Recovery and sleep"
YOUR_LOG_HEADING = "Your own log"
OFFER_HEADING = "On offer"
FOOTER_CARD = "card.stop_rules"


def _ref_lines(label: str, source_id: str, url: str, quote: str, checked_on: str, indent: str = "  ") -> list[str]:
    return [
        f"{indent}{label}: {_safe(source_id)} {_safe(url)}",
        f'{indent}Quote: "{_safe(quote)}"',
        f"{indent}Checked: {_safe(checked_on)}",
    ]


def _activity_item_lines(item: ActivityItem) -> list[str]:
    out = [f"- {_safe(item.text)}"]
    out += _ref_lines("Source", item.source.source_id, item.source.url, item.source.quote, item.source.checked_on)
    for ref in item.also:
        out += _ref_lines("Also", ref.source_id, ref.url, ref.quote, ref.checked_on)
    out.append(f"  {_safe(item.status_text)}")
    return out


def render_activity(plan: ActivityPlan) -> str:
    """The text of an activity plan: cards first, then (only for ok or card-first plans) guidance and recovery items.

    The weekly structure and the offer render only for an `ok` plan; blocked, card-only, question-first, red-flag and
    refused plans can never show them because the plan type cannot hold them.
    """
    lines: list[str] = []
    footer = [c for c in plan.cards if c.card_id == FOOTER_CARD and plan.status in ("ok", "card_first")]
    for card in plan.cards:
        if card in footer:
            continue
        lines += _card_lines(card)
        lines.append("")
    if plan.message:
        lines += [_safe(plan.message), ""]
    if plan.status not in ("ok", "card_first"):
        return "\n".join(lines).rstrip() + "\n"
    lines += [ACTIVITY_TITLE, ""]
    if plan.structure is not None:
        lines.append(STRUCTURE_HEADING)
        lines += [f"- {_safe(line)}" for line in plan.structure.lines()]
        for ref in plan.structure.sources:
            lines += _ref_lines("Ceiling source", ref.source_id, ref.url, ref.quote, ref.checked_on)
        lines.append(f"  {_safe(plan.items[0].status_text)}" if plan.items else "")
        lines.append("")
    for heading, kind in ((GUIDANCE_HEADING, "activity"), (RECOVERY_HEADING, "recovery")):
        chosen = [i for i in plan.items if i.kind == kind]
        if chosen:
            lines.append(heading)
            for item in chosen:
                lines += _activity_item_lines(item)
            lines.append("")
    if plan.trends:
        lines.append(YOUR_LOG_HEADING)
        lines += [f"- {_safe(t)}" for t in plan.trends]
        lines.append("")
    if plan.offer is not None:
        lines += [OFFER_HEADING, f"- {_safe(plan.offer.text)}", ""]
    if plan.notes:
        lines.append(NOTES_HEADING)
        lines += [f"- {_safe(n)}" for n in plan.notes]
        lines.append("")
    for card in footer:  # the stop rules close the plan (a footer, not a headline)
        lines += _card_lines(card)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
