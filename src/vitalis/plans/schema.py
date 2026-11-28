"""Schema validation for the plans data files. Strict: unknown fields, forbidden fields and bad wording all fail.

Hard exclusions (ADDENDUM-1 decisions 4 and 10, section 6) are enforced here in two ways: no field of any record
(at any depth) may name a calorie, macro, protein, weight, BMI, heart-rate, target, dose or supplement, and no
text may carry numbers (except one sleep information line), "avoid", supplements, or diagnostic or prescriptive
wording. "Avoid" is only meaningful for the person's own allergen list, which is matched in code, never listed here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import urlparse

from vitalis.safety.output_lint import scan_text

__all__ = [
    "AREAS",
    "BANNED_TEXT",
    "FORBIDDEN_FIELD_TOKENS",
    "PRIMARY_DOMAINS",
    "Allergen",
    "Corroboration",
    "Gate",
    "GuidelineRule",
    "PlansDataError",
    "check_forbidden_fields",
    "check_text",
    "publisher_of",
    "validate_allergen",
    "validate_gate",
    "validate_guideline_rule",
    "validate_unverified",
]


class PlansDataError(Exception):
    """A plans data file or record breaks the contract. Callers must treat this as 'no plan'."""


AREAS = ("activity", "nutrition", "sleep")
TIERS: tuple[int | str, ...] = (1, 2, "design")
KINDS = ("action", "information", "signpost")
LISTS = ("often", "less_often")
AGREEMENTS = ("both", "one_source")
AUDIENCES = ("age_65_plus", "pregnancy")
TEXT_MAX = 160
QUOTE_MIN = 10
QUOTE_MAX = 400
PRIMARY_DOMAINS = frozenset(
    {
        "cdc.gov",
        "who.int",
        "odphp.health.gov",
        "health.gov",
        "realfood.gov",
        "dietaryguidelines.gov",
        "niddk.nih.gov",
        "medlineplus.gov",
        "fda.gov",
        "pmc.ncbi.nlm.nih.gov",
    }
)

NUTRITION_ACTIONS = ("off", "clinician_first", "allowed", "persistent_line")
ACTIVITY_ACTIONS = ("off", "progression_off", "clinician_first", "allowed", "persistent_line")
SLEEP_ACTIONS = ("off", "allowed", "persistent_line")
GATE_ACTIONS = {"nutrition": NUTRITION_ACTIONS, "activity": ACTIVITY_ACTIONS, "sleep": SLEEP_ACTIONS}

FORBIDDEN_FIELD_TOKENS = frozenset(
    {
        "calorie", "calories", "kcal", "macro", "macros", "protein", "weight", "bmi", "heart", "hr", "bpm",
        "target", "targets", "goal", "goals", "dose", "doses", "dosage", "dosing", "supplement", "supplements",
        "kg", "lb", "lbs",
    }
)  # fmt: skip
AVOID_FIELD_TOKENS = frozenset({"avoid", "never"})

_DIGITS = re.compile(r"\d")
_TOKEN = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_SUPPLEMENTS = (
    r"supplements?|multivitamins?|vitamins? (?:a|b\d*|c|d\d?|e)|melatonin|creatine|protein powders?|probiotics?|"
    r"collagen|omega-?3|fish oil|magnesium|zinc|iron tablets?|ashwagandha|electrolytes?"
)
_PRESCRIPTIVE = (
    r"targets?|goal weight|deficit|burn(?:ing|s)?|lose|losing|detox|cleanse|fasting|you must|you should|"
    r"push through|no pain|cures?|boost immunity|heart rate|bpm|calor\w*|kcal|macros?|bmi|protein per|"
    r"diagnos\w*|dos(?:e|es|age|ing)"
)
BANNED_TEXT: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("avoid", re.compile(r"\bavoid\w*", re.I)),
    ("supplement", re.compile(rf"\b(?:{_SUPPLEMENTS})\b", re.I)),
    ("prescriptive or numeric target wording", re.compile(rf"\b(?:{_PRESCRIPTIVE})\b", re.I)),
)


def _lint_hits(text: str) -> tuple[Any, ...]:
    """Diagnostic, treatment, dose and calorie wording, via the safety output lint ('ask' scope is the strictest)."""
    return scan_text(text, "ask")


def _tokens(key: str) -> set[str]:
    return {t.lower() for t in _TOKEN.findall(key)}


def check_forbidden_fields(name: str, obj: Any, path: str = "") -> None:
    """Reject any key, at any depth, that names a calorie, macro, weight, BMI, heart rate, target, dose or avoid."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            tokens = _tokens(str(key))
            if tokens & FORBIDDEN_FIELD_TOKENS:
                raise PlansDataError(f"{name}: forbidden field '{path}{key}' (no targets, doses or body metrics)")
            if tokens & AVOID_FIELD_TOKENS:
                raise PlansDataError(
                    f"{name}: avoid field '{path}{key}' (avoid applies only to the person's own allergens)"
                )
            check_forbidden_fields(name, value, f"{path}{key}.")
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            check_forbidden_fields(name, value, f"{path}{index}.")


def check_text(name: str, item_id: str, text: Any, *, allow_digits: bool = False) -> str:
    if not isinstance(text, str) or not text.strip():
        raise PlansDataError(f"{name}: {item_id} needs non-empty text")
    if len(text) > TEXT_MAX:
        raise PlansDataError(f"{name}: {item_id} text is longer than {TEXT_MAX} characters")
    if not allow_digits and _DIGITS.search(text):
        raise PlansDataError(f"{name}: {item_id} text contains a digit (numbers are not allowed in item text)")
    for label, pattern in BANNED_TEXT:
        if pattern.search(text):
            raise PlansDataError(f"{name}: {item_id} text breaks the {label} rule")
    if _lint_hits(text):
        raise PlansDataError(
            f"{name}: {item_id} text trips the safety output lint (diagnostic or prescriptive wording)"
        )
    return text


def publisher_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host.removeprefix("www.")


@dataclass(frozen=True)
class Corroboration:
    source_id: str
    source_url: str
    quoted_line: str


@dataclass(frozen=True, kw_only=True)
class Item:
    id: str
    text: str
    source_id: str
    source_url: str
    quoted_line: str
    checked_on: date
    review_due: date
    tier: int | str
    status: str
    corroboration: tuple[Corroboration, ...] = ()


@dataclass(frozen=True, kw_only=True)
class GuidelineRule(Item):
    area: str
    kind: str
    list: str | None = None
    examples: tuple[str, ...] = ()
    agreement: str | None = None
    badge: str | None = None
    signoff_required: bool = False
    audience: str | None = None
    allergen_tags: tuple[str, ...] = ()
    suppressed_by: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class Allergen(Item):
    key: str
    kind: str
    match_scope: str
    user_stated_only: bool
    names: tuple[str, ...]
    derived_ingredients: tuple[str, ...] = ()
    dish_words: tuple[str, ...] = ()
    generic_terms: tuple[str, ...] = ()
    fda_named_terms: tuple[str, ...] = ()

    def all_terms(self) -> tuple[str, ...]:
        terms = (*self.names, *self.derived_ingredients, *self.dish_words, *self.generic_terms)
        return tuple(dict.fromkeys(t.lower() for t in terms))


@dataclass(frozen=True, kw_only=True)
class Gate(Item):
    card_id: str
    matches: tuple[str, ...]
    actions: dict[str, str] = field(default_factory=dict)
    effects: dict[str, tuple[str, ...]] = field(default_factory=dict)


COMMON_FIELDS = frozenset(
    {
        "id",
        "text",
        "source_id",
        "source_url",
        "quoted_line",
        "checked_on",
        "review_due",
        "tier",
        "status",
        "corroboration",
    }
)
RULE_FIELDS = COMMON_FIELDS | {
    "area", "kind", "list", "examples", "agreement", "badge", "signoff_required", "audience", "allergen_tags",
    "suppressed_by",
}  # fmt: skip
NUTRITION_ONLY = frozenset({"list", "examples", "agreement", "badge", "signoff_required", "allergen_tags"})
ALLERGEN_FIELDS = COMMON_FIELDS | {
    "key", "kind", "match_scope", "user_stated_only", "names", "derived_ingredients", "dish_words", "generic_terms",
    "fda_named_terms",
}  # fmt: skip
GATE_FIELDS = COMMON_FIELDS | {"card_id", "matches", "actions", "effects"}
EFFECT_FIELDS = frozenset({"remove_examples", "add_card_ids"})
UNVERIFIED_FIELDS = frozenset({"id", "status", "source_url", "reason", "tried_on"})


def _need(name: str, rec: dict[str, Any], key: str) -> Any:
    value = rec.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise PlansDataError(f"{name}: {rec.get('id', '?')} lacks {key}")
    return value


def _str_list(name: str, item_id: str, key: str, value: Any, *, allow_empty: bool = True) -> tuple[str, ...]:
    if not isinstance(value, list) or (not allow_empty and not value):
        raise PlansDataError(f"{name}: {item_id} {key} must be a list of strings")
    if not all(isinstance(v, str) and v.strip() for v in value):
        raise PlansDataError(f"{name}: {item_id} {key} must hold only non-empty strings (quote yes/no/on/off)")
    return tuple(value)


def parse_date(name: str, item_id: str, key: str, value: Any) -> date:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise PlansDataError(f"{name}: {item_id} has a bad {key} (use YYYY-MM-DD)")


def _check_url(name: str, item_id: str, url: str, tier: int | str) -> None:
    if tier == "design":
        if not url.startswith("docs/") or ".." in url:
            raise PlansDataError(f"{name}: {item_id} design source_url must be a local docs/ path")
        return
    parsed = urlparse(url)
    if parsed.scheme != "https" or publisher_of(url) not in PRIMARY_DOMAINS:
        raise PlansDataError(f"{name}: {item_id} source_url must be an https page on a primary domain: {url}")


def _check_quote(name: str, item_id: str, quote: Any) -> str:
    if not isinstance(quote, str) or not quote.strip():
        raise PlansDataError(f"{name}: {item_id} lacks quoted_line")
    if not QUOTE_MIN <= len(quote.strip()) <= QUOTE_MAX:
        raise PlansDataError(f"{name}: {item_id} quoted_line must be {QUOTE_MIN}-{QUOTE_MAX} characters")
    return quote


def _corroboration(name: str, item_id: str, raw: Any, tier: int | str) -> tuple[Corroboration, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise PlansDataError(f"{name}: {item_id} corroboration must be a list")
    out = []
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) - {"source_id", "source_url", "quoted_line"}:
            raise PlansDataError(
                f"{name}: {item_id} corroboration entries need only source_id, source_url, quoted_line"
            )
        url = str(_need(name, {**entry, "id": item_id}, "source_url"))
        _check_url(name, item_id, url, tier)
        out.append(
            Corroboration(
                str(_need(name, {**entry, "id": item_id}, "source_id")),
                url,
                _check_quote(name, item_id, entry.get("quoted_line")),
            )
        )
    return tuple(out)


def _common(name: str, rec: dict[str, Any], allowed: frozenset[str], *, allow_design: bool) -> dict[str, Any]:
    if not isinstance(rec, dict):
        raise PlansDataError(f"{name}: every entry must be a mapping")
    item_id = str(rec.get("id") or "?")
    check_forbidden_fields(name, rec)
    unknown = set(rec) - allowed
    if unknown:
        raise PlansDataError(f"{name}: {item_id} has unknown field(s) {', '.join(sorted(unknown))}")
    for key in ("id", "text", "source_id", "source_url", "quoted_line", "checked_on", "review_due", "tier", "status"):
        _need(name, rec, key)
    tier = rec["tier"]
    if tier not in TIERS or isinstance(tier, bool):
        raise PlansDataError(f"{name}: {item_id} has a bad tier (use 1, 2 or design)")
    if tier == "design" and not allow_design:
        raise PlansDataError(f"{name}: {item_id} may not use the design tier")
    if rec["status"] != "VERIFIED":
        raise PlansDataError(f"{name}: {item_id} status must be VERIFIED; unverified items live in unverified.v1.yaml")
    url = str(rec["source_url"])
    _check_url(name, item_id, url, tier)
    checked = parse_date(name, item_id, "checked_on", rec["checked_on"])
    due = parse_date(name, item_id, "review_due", rec["review_due"])
    from vitalis.plans.staleness import review_due_for  # lazy: staleness imports this module

    if due != review_due_for(checked):
        raise PlansDataError(f"{name}: {item_id} review_due must be exactly 12 months after checked_on")
    return {
        "id": str(rec["id"]),
        "source_id": str(rec["source_id"]),
        "source_url": url,
        "quoted_line": _check_quote(name, item_id, rec["quoted_line"]),
        "checked_on": checked,
        "review_due": due,
        "tier": tier,
        "status": "VERIFIED",
        "corroboration": _corroboration(name, item_id, rec.get("corroboration"), tier),
    }


def validate_guideline_rule(rec: dict[str, Any]) -> GuidelineRule:
    name = "guideline_rules"
    common = _common(name, rec, RULE_FIELDS, allow_design=False)
    item_id = common["id"]
    area, kind = rec.get("area"), rec.get("kind", "action")
    if area not in AREAS:
        raise PlansDataError(f"{name}: {item_id} has a bad area")
    if kind not in KINDS:
        raise PlansDataError(f"{name}: {item_id} has a bad kind")
    allow_digits = kind == "information" and area == "sleep"
    text = check_text(name, item_id, rec.get("text"), allow_digits=allow_digits)
    audience = rec.get("audience")
    if audience is not None and audience not in AUDIENCES:
        raise PlansDataError(f"{name}: {item_id} has a bad audience")
    extra: dict[str, Any] = {}
    if area != "nutrition":
        misplaced = NUTRITION_ONLY & set(rec)
        if misplaced:
            raise PlansDataError(
                f"{name}: {item_id} field(s) {', '.join(sorted(misplaced))} are only valid for nutrition"
            )
    else:
        if rec.get("list") not in LISTS:
            raise PlansDataError(f"{name}: {item_id} nutrition items need list: often or less_often")
        agreement = rec.get("agreement")
        if agreement not in AGREEMENTS:
            raise PlansDataError(f"{name}: {item_id} nutrition items need agreement: both or one_source")
        if agreement == "one_source":
            if rec.get("badge") != "one_source" or rec.get("signoff_required") is not True:
                raise PlansDataError(
                    f"{name}: {item_id} agreement one_source needs badge one_source and signoff_required true"
                )
        else:
            if rec.get("badge") is not None or rec.get("signoff_required") not in (None, False):
                raise PlansDataError(f"{name}: {item_id} agreement both takes no badge or sign-off flag")
            publishers = {publisher_of(c.source_url) for c in common["corroboration"]} - {
                publisher_of(common["source_url"])
            }
            if not publishers:
                raise PlansDataError(
                    f"{name}: {item_id} agreement both needs a corroboration from a different publisher"
                )
        if "allergen_tags" not in rec:
            raise PlansDataError(f"{name}: {item_id} lacks allergen_tags (allergen terms must be checked)")
        examples = _str_list(name, item_id, "examples", rec.get("examples", []))
        for example in examples:
            check_text(name, f"{item_id} example", example)
        extra = {
            "list": rec["list"],
            "examples": examples,
            "agreement": agreement,
            "badge": rec.get("badge"),
            "signoff_required": rec.get("signoff_required") is True,
            "allergen_tags": _str_list(name, item_id, "allergen_tags", rec["allergen_tags"]),
        }
    return GuidelineRule(
        text=text,
        area=str(area),
        kind=str(kind),
        audience=audience,
        suppressed_by=_str_list(name, item_id, "suppressed_by", rec.get("suppressed_by", [])),
        **common,
        **extra,
    )


def validate_allergen(rec: dict[str, Any]) -> Allergen:
    name = "allergen_map"
    common = _common(name, rec, ALLERGEN_FIELDS, allow_design=False)
    item_id = common["id"]
    text = check_text(name, item_id, rec.get("text"))
    kind = rec.get("kind")
    if kind not in ("allergen", "intolerance"):
        raise PlansDataError(f"{name}: {item_id} has a bad kind")
    if rec.get("match_scope") != "user_list":
        raise PlansDataError(
            f"{name}: {item_id} match_scope must be user_list (matched against the person's own list only)"
        )
    stated = rec.get("user_stated_only", False)
    if not isinstance(stated, bool) or (kind == "intolerance" and not stated):
        raise PlansDataError(f"{name}: {item_id} intolerances must set user_stated_only: true")
    key = str(_need(name, rec, "key"))

    def terms(key: str) -> tuple[str, ...]:
        return _str_list(name, item_id, key, rec.get(key, []), allow_empty=key != "names")

    allergen = Allergen(
        text=text,
        key=key,
        kind=str(kind),
        match_scope="user_list",
        user_stated_only=stated,
        names=terms("names"),
        derived_ingredients=terms("derived_ingredients"),
        dish_words=terms("dish_words"),
        generic_terms=terms("generic_terms"),
        fda_named_terms=terms("fda_named_terms"),
        **common,
    )
    quotes = " ".join([common["quoted_line"], *(c.quoted_line for c in common["corroboration"])]).lower()
    for term in allergen.fda_named_terms:
        if term.lower() not in quotes:
            raise PlansDataError(
                f"{name}: {item_id} fda_named_terms entry '{term}' does not appear in its quoted lines"
            )
    return allergen


def validate_gate(rec: dict[str, Any]) -> Gate:
    name = "condition_gates"
    common = _common(name, rec, GATE_FIELDS, allow_design=True)
    item_id = common["id"]
    text = check_text(name, item_id, rec.get("text"))
    card_id = str(_need(name, rec, "card_id"))
    if not card_id.startswith("card."):
        raise PlansDataError(f"{name}: {item_id} card_id must start with 'card.'")
    actions = rec.get("actions")
    if not isinstance(actions, dict) or set(actions) != set(GATE_ACTIONS):
        raise PlansDataError(f"{name}: {item_id} actions must name nutrition, activity and sleep")
    for area, value in actions.items():
        if value not in GATE_ACTIONS[area]:
            raise PlansDataError(f"{name}: {item_id} has a bad {area} action '{value}'")
    effects_raw = rec.get("effects", {})
    if not isinstance(effects_raw, dict) or set(effects_raw) - EFFECT_FIELDS:
        raise PlansDataError(f"{name}: {item_id} effects allow only {', '.join(sorted(EFFECT_FIELDS))}")
    effects = {k: _str_list(name, item_id, k, v) for k, v in effects_raw.items()}
    return Gate(
        text=text,
        card_id=card_id,
        matches=_str_list(name, item_id, "matches", rec.get("matches", [])),
        actions=dict(actions),
        effects=effects,
        **common,
    )


def validate_unverified(rec: dict[str, Any]) -> dict[str, Any]:
    name = "unverified"
    if not isinstance(rec, dict):
        raise PlansDataError(f"{name}: every entry must be a mapping")
    item_id = str(rec.get("id") or "?")
    check_forbidden_fields(name, rec)
    unknown = set(rec) - UNVERIFIED_FIELDS
    if unknown:
        raise PlansDataError(
            f"{name}: {item_id} has unknown field(s) {', '.join(sorted(unknown))} (no quoted_line here)"
        )
    for key in UNVERIFIED_FIELDS:
        _need(name, rec, key)
    if rec["status"] != "UNVERIFIED":
        raise PlansDataError(f"{name}: {item_id} status must be UNVERIFIED")
    parse_date(name, item_id, "tried_on", rec["tried_on"])
    return {k: (v.isoformat() if isinstance(v, date) else v) for k, v in rec.items()}
