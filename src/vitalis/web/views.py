"""View models: plan outcomes and trend series turned into plain dicts for the templates.

Every string that comes from plan code is passed through the safety output lint (strictest scope) before it is
shown; a hit is replaced by the fixed `LINT_REPLACEMENT`. Fixed safety cards (`blocking`) are shown as they are,
as in the plan renderers.
Links are only ever `https://` (anything else is shown as text).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

from vitalis.db import plan_repo
from vitalis.plans import loader
from vitalis.plans.nutrition import STATUS_TEXT
from vitalis.safety.copy import LINT_REPLACEMENT
from vitalis.safety.output_lint import scan_text

__all__ = ["accepted_view", "chart", "daily_view", "plan_view", "safe_url", "step_offer_view"]


def safe(text: Any) -> str:
    value = "" if text is None else str(text)
    return LINT_REPLACEMENT if scan_text(value, "ask") else value


def safe_url(url: Any) -> str | None:
    value = str(url or "")
    return value if value.startswith("https://") and " " not in value and "<" not in value else None


def _source(ref: Any) -> dict[str, Any]:
    return {
        "id": safe(ref.source_id),
        "url": safe_url(ref.url),
        "url_text": safe(ref.url),
        "quote": safe(ref.quote),
        "checked_on": safe(ref.checked_on),
    }


def card_view(card: Any) -> dict[str, Any]:
    blocking = bool(getattr(card, "blocking", False))
    fix: Callable[[Any], str] = str if blocking else safe
    return {
        "id": getattr(card, "card_id", None) or getattr(card, "kind", "card"),
        "text": fix(card.text),
        "lines": [fix(x) for x in card.lines],
        "urls": [{"href": safe_url(u), "text": safe(u)} for u in card.urls],
        "blocking": blocking,
    }


def item_view(item: Any, status_text: str) -> dict[str, Any]:
    return {
        "text": safe(item.text),
        "examples": [safe(x) for x in getattr(item, "examples", ())],
        "hints": [safe(x) for x in getattr(item, "hints", ())],
        "personal": [safe(x) for x in getattr(item, "personal", ())],
        "source": _source(item.source),
        "also": [_source(r) for r in getattr(item, "also", ())],
        "badge": safe(item.badge) if getattr(item, "badge", None) else None,
        "status_text": safe(getattr(item, "status_text", None) or status_text),
        "read_only": bool(getattr(item, "read_only", False)),
    }


def _structure(plan: Any) -> list[tuple[str, str]]:
    s = getattr(plan, "structure", None)
    if s is None:
        return []
    rows = [("Minutes of movement per week", str(s.minutes_per_week)), ("Strength days per week", str(s.strength_days))]
    for label, value in (
        ("Move on", s.move_days),
        ("Strength on", s.strength_weekdays),
        ("Rest on", s.rest_days),
        ("Activities you chose", s.activities),
    ):
        if value:
            rows.append((label, ", ".join(value)))
    if s.window:
        rows.append(("Time of day", s.window))
    return [(safe(a), safe(b)) for a, b in rows]


def plan_view(outcome: Any) -> dict[str, Any]:
    """A `services.plans.PlanOutcome` for the plan template (cards first, then items, then topics)."""
    plan = outcome.plan
    items_src = getattr(plan, "items", ())
    items = [item_view(i, STATUS_TEXT) for i in items_src]
    views_ = [card_view(c) for c in outcome.cards]
    footer = outcome.status in ("ok", "card_first")
    return {
        "area": outcome.area,
        "status": outcome.status,
        "proposal_id": outcome.proposal_id,
        "cards": [c for c in views_ if not (footer and c["id"] == "card.stop_rules")],
        "footer_cards": [c for c in views_ if footer and c["id"] == "card.stop_rules"],
        "message": safe(plan.message) if getattr(plan, "message", None) else None,
        "items": [i for i in items if not i["read_only"]] if outcome.status == "ok" else [],
        "topics": [i for i in items if i["read_only"]] if outcome.status in ("ok", "card_first") else [],
        "notes": [safe(n) for n in getattr(plan, "notes", ())],
        "allergy_lines": [safe(n) for n in getattr(plan, "allergy_lines", ())],
        "structure": _structure(plan),
        "trends": [safe(t) for t in getattr(plan, "trends", ())],
        "reworded": outcome.reworded,
        "frozen": bool(getattr(plan, "frozen", False)),
    }


def step_offer_view(step: Any) -> dict[str, Any] | None:
    offer = getattr(step, "offer", None)
    if step is None or offer is None or step.proposal_id is None:
        return None
    return {
        "proposal_id": step.proposal_id,
        "text": safe(offer.text),
        "direction": safe(offer.direction),
        "from_minutes": offer.base.minutes_per_week,
        "from_strength": offer.base.strength_days,
        "to_minutes": offer.to.minutes_per_week,
        "to_strength": offer.to.strength_days,
    }


def accepted_view(plan: plan_repo.StoredPlan) -> dict[str, Any]:
    """An accepted plan from storage: the saved texts with the saved source, quote and check date."""
    return {
        "week_start": plan.week_start,
        "items": [
            {
                "id": i.id,
                "text": safe(i.text),
                "state": i.user_state,
                "source": {
                    "id": safe(i.source_id),
                    "url": safe_url(i.source_url),
                    "url_text": safe(i.source_url),
                    "quote": safe(i.quoted_line),
                    "checked_on": safe(i.checked_on),
                },
                "status_text": STATUS_TEXT,
            }
            for i in plan.items
        ],
    }


def daily_view(view: Any, clock: Any) -> dict[str, Any]:
    """The daily view (read-only list of at most three actions). Quotes come from the guideline rule by id."""
    quotes: dict[str, tuple[str, str]] = {}
    try:
        quotes = {r.id: (r.quoted_line, r.checked_on.isoformat()) for r in loader.load_ruleset(clock).rules}
    except Exception:
        quotes = {}
    actions = []
    for a in view.actions:
        quote, checked = quotes.get(a.rule_id, ("", ""))
        actions.append(
            {
                "text": safe(a.text),
                "kind": a.kind,
                "area": safe(a.area),
                "source_id": safe(a.source_id),
                "url": safe_url(a.source_url),
                "url_text": safe(a.source_url),
                "quote": safe(quote),
                "checked_on": safe(checked),
                "stale_note": safe(a.stale_note) if a.stale_note else None,
                "status_text": STATUS_TEXT if a.kind == "plan_item" else None,
            }
        )
    return {
        "status": view.status,
        "actions": actions,
        "cards": [card_view(c) for c in view.cards],
        "notes": [safe(n) for n in view.notes],
        "progress_line": safe(view.progress_line) if view.progress_line else None,
        "message": safe(view.message) if view.message else None,
    }


def chart(points: Sequence[tuple[str, float]], width: int = 320, height: int = 110, pad: int = 12) -> dict[str, Any]:
    """Coordinates for an inline SVG chart (numbers only, so the template never builds markup from text)."""
    values = [v for _, v in points]
    low, high = min(values), max(values)
    span = (high - low) or 1.0
    n = len(points)
    dots = []
    for i, (label, value) in enumerate(points):
        x = pad + (width - 2 * pad) * (i / (n - 1) if n > 1 else 0.5)
        y = height - pad - (height - 2 * pad) * ((value - low) / span if high != low else 0.5)
        dots.append({"x": round(x, 1), "y": round(y, 1), "label": label, "value": _num(value)})
    return {
        "width": width,
        "height": height,
        "dots": dots,
        "line": " ".join(f"{d['x']},{d['y']}" for d in dots),
        "low": _num(low),
        "high": _num(high),
    }


def _num(value: float) -> str:
    return str(int(value)) if value == int(value) else f"{value:g}"


def series_views(raw: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    units: dict[str, set[str]] = {}
    for s in raw:
        base = s["name"]
        units.setdefault(base, set()).add(s["unit"])
    for s in raw:
        pts = list(s["points"])
        out.append(
            {
                "name": safe(s["name"]),
                "unit": safe(s["unit"]),
                "printed_range": safe(s["printed_range"]) if s["printed_range"] else None,
                "separate_units": len(units[s["name"]]) > 1,
                "rows": [(d, _num(v)) for d, v in pts],
                "chart": None if s.get("table_only") else chart(pts),
            }
        )
    return out


def week_label(week_start: str) -> str:
    return datetime.fromisoformat(week_start).strftime("%d %b %Y")


def asdict(obj: Any) -> dict[str, Any]:
    return dataclasses.asdict(obj)


ALERT_KINDS = frozenset({"emergency", "crisis"})
BUTTON_LINKS = {"add_question": "/appointments#questions", "show_medications": "/profile#medications"}


def safety_card_view(card: Any, region: str | None) -> dict[str, Any]:
    """A fixed `safety.copy.Card` for the template. The text is the card's own fixed copy, never model text."""
    from vitalis.safety import copy as safety_copy

    number = safety_copy.emergency_number(region) if card.kind in ALERT_KINDS else None
    if number == safety_copy.LOCAL_NUMBER:
        number = None
    return {
        "kind": card.kind,
        "text": card.text,
        "lines": list(card.lines),
        "urls": [{"href": safe_url(u), "text": u} for u in card.source_urls],
        "buttons": [{"label": b.label, "href": BUTTON_LINKS.get(b.id, "/")} for b in card.buttons],
        "alert": card.kind in ALERT_KINDS,
        "number": number,
    }


def safety_cards(cards: Sequence[Any], region: str | None) -> list[dict[str, Any]]:
    return [safety_card_view(c, region) for c in cards]
