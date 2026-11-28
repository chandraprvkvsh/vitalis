"""Shared builders for the `plan_reword` tests (phase H17): items, allergen profiles, replies, and plan decisions."""

from __future__ import annotations

from typing import Any

from vitalis.llm import validate
from vitalis.plans.gates import Action, AllergenProfile, AreaDecision, Known, build_allergen_profile

# id, fixed text. Texts are written out on purpose (independent of the plan data files).
BASE: dict[str, tuple[str, str]] = {
    "veg": ("nut.veg", "Vegetables or fruit at most meals"),
    "grains": ("nut.grains", "Whole grains in place of refined grains"),
    "sugary": ("nut.sugar", "Sugary drinks and sweets"),
    "active": ("act.some", "Some activity is better than none"),
    "bed": ("sleep.times", "Going to bed and getting up at about the same time"),
    "hours": ("sleep.hours", "Public guidance says adults generally need 7 or more hours."),
    "caffeine": ("sleep.caf", "Caffeine earlier in the day rather than afternoon or evening"),
    "pain": (
        "act.pain",
        "If pain during or after activity doesn't settle, stop that activity and check with a clinician.",
    ),
    "gentle": ("act.start", "Start with lighter activity and build up gradually"),
}

ALLOW = AreaDecision("nutrition", Action.ALLOW)
BLOCK = AreaDecision("nutrition", Action.BLOCK, reasons=("test",))


def item(key: str) -> validate.RewordInput:
    ident, text = BASE[key]
    return validate.RewordInput(ident, text, "src.test")


def profile(*allergies: str) -> AllergenProfile:
    """No allergies stated as 'none' (so examples are not hidden); otherwise the person's notes."""
    if not allergies:
        return build_allergen_profile(Known.none_stated())
    return build_allergen_profile(Known.provided(tuple(allergies)))


NONE = profile()


def reply(*pairs: tuple[str, str], **top: Any) -> dict[str, Any]:
    return {"items": [{"id": i, "text": t} for i, t in pairs], **top}


def check_one(
    key: str,
    text: Any,
    prefs: tuple[str, ...] = (),
    allergens: AllergenProfile | None = NONE,
) -> tuple[validate.RewordValidation, str]:
    """Validate one reworded text against one base item. Returns the result and the item id."""
    inp = item(key)
    data = {"items": [{"id": inp.id, "text": text}]}
    return validate.validate_plan_reword(data, [inp], prefs, allergens), inp.id
