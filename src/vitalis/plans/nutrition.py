"""Nutrition plan generator (ADDENDUM-1 section 6, phase H13): weekly "food pattern suggestions" as a PROPOSAL.

Code selects, code filters, code writes the words. There is no model here (the optional rewording task is phase H17).

Flow, in this order (nothing earlier may be skipped or reordered)
1. `evaluate_gates` (phase H12, public function only) decides for the nutrition area. BLOCK returns the fixed card(s)
   and no items. ED caution or history, a possible minor and an unconfirmed adult are BLOCK. The item-building code
   (`_assemble_items`) is called only after this check, so no path renders a plan for those people.
2. The guideline data must be fresh (`staleness.raise_if_stale` raises `StaleDataError`); a stale ruleset gives a
   refused plan with a fixed message, never a plan.
3. Candidates are the loaded nutrition rules. A suggestion needs the agreement rule: WHO plus a national guideline
   (`agreement: both` with a corroborating second source). A one-source item is used only if the caller names it in
   `signed_off` (clinician sign-off recorded elsewhere); it then carries the "one source" badge.
4. Personalisation is only by the person's own stated allergies and intolerances, diet preferences, dislikes,
   schedule and cooking habits. Preferences only remove examples. Free text is never copied into the output.
5. The allergen filter (fail closed) runs on every candidate string BEFORE assembly and again on every assembled
   string AFTER assembly. Output lint (safety `output_lint`, strictest scope) and the banned-term and number checks
   run on both passes too. Any failure drops the item (or the example); nothing is "fixed up".

The words "avoid", calorie, macro, protein, weight, BMI, target and the like never appear. The only exception is the
person's own allergy line: "You listed X as an allergy; this plan leaves it out."
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from vitalis.interfaces import Clock
from vitalis.plans import gates, loader, staleness
from vitalis.plans.context import Known, PlanContext
from vitalis.plans.gates import Action, AllergenProfile, GateResult
from vitalis.plans.loader import Ruleset
from vitalis.plans.schema import BANNED_TEXT, GuidelineRule, PlansDataError
from vitalis.safety import copy as safety_copy
from vitalis.safety.normalize import tokenize
from vitalis.safety.output_lint import scan_text

__all__ = [
    "ADULT_CARD_TEXT",
    "ERROR_MESSAGE",
    "FIXED_STRINGS",
    "STALE_MESSAGE",
    "STATUS_TEXT",
    "NutritionPlan",
    "PlanCard",
    "PlanProposal",
    "SourceRef",
    "SuggestionItem",
    "build_nutrition_plan",
    "monday_of",
]

STATUS_TEXT = "General guidance from public health sources, not medical advice for you."
ONE_SOURCE_BADGE = "Single-source suggestion: it rests on a public guideline from a single body."
TOPICS_LABEL = "Topics to discuss with your care team before you use them."
STALE_MESSAGE = (
    "Food suggestions are paused: the guideline data behind them is overdue for its yearly re-check. "
    "Nothing is shown until it has been updated."
)
ERROR_MESSAGE = "Food suggestions are not available right now. Nothing was generated."
ADULT_CARD_TEXT = "Food suggestions are for adults. Confirm in your profile that you are an adult to see them."
GENERIC_CARD_TEXT = "Check food and diet changes with your clinician or pharmacist first."
VITAMIN_K_CARD_TEXT = (
    "Some foods and drinks that contain vitamin K can affect how warfarin works. "
    "Keep them steady and talk to your doctor before changing your diet."
)
GRAPEFRUIT_CARD_TEXT = "Ask your doctor or pharmacist about grapefruit and grapefruit juice with your medicine."
ALLERGY_UNKNOWN_NOTE = "Examples are hidden until you add your food allergies, or note that there are none."
ALLERGY_UNMATCHED_NOTE = "We couldn't match your allergy note to our list; examples are hidden."
EMPTY_NOTE = "No suggestions could be made from your notes this week."
ALLERGY_LINE = "You listed {name} as an {kind}; this plan leaves it out."

HINTS: dict[str, str] = {
    "shift": "On shift days, pick the meal or snack time that suits your rota.",
    "busy": "On busy days, choose whichever meal or snack time is easiest to fit in.",
    "no_cook": "Pick the examples from the list that need the least cooking.",
    "quick": "When time is short, pick the quickest example from the list.",
    "batch": "Something you cook once can cover several days; pick an example that keeps well.",
}
HINT_ORDER = ("shift", "busy", "no_cook", "quick", "batch")
MAX_HINTS = 2

FIXED_STRINGS: tuple[str, ...] = (
    STATUS_TEXT,
    ONE_SOURCE_BADGE,
    TOPICS_LABEL,
    STALE_MESSAGE,
    ERROR_MESSAGE,
    ADULT_CARD_TEXT,
    GENERIC_CARD_TEXT,
    VITAMIN_K_CARD_TEXT,
    GRAPEFRUIT_CARD_TEXT,
    ALLERGY_UNKNOWN_NOTE,
    ALLERGY_UNMATCHED_NOTE,
    EMPTY_NOTE,
    *HINTS.values(),
)
"""Every fixed string this module can show; a test lints and scans them all."""

_MEAT = (
    "meat", "beef", "pork", "bacon", "ham", "sausage", "chicken", "turkey", "lamb", "mutton", "salami", "gelatin",
    "gelatine", "jerky", "steak", "mince",
)  # fmt: skip
_DIET_WORDS = {
    "vegetarian": "vegetarian",
    "veggie": "vegetarian",
    "vegan": "vegan",
    "halal": "halal",
    "kosher": "kosher",
    "pescatarian": "pescatarian",
    "pescetarian": "pescatarian",
}
_SHIFT = frozenset({"shift", "shifts", "nightshift", "nightshifts", "rota", "rotas", "rotating", "roster", "rostered"})
_BUSY = frozenset(
    {"student", "students", "lecture", "lectures", "exam", "exams", "class", "classes", "uni", "university", "college",
     "commute", "commuting"}
)  # fmt: skip
_QUICK = frozenset({"quick", "quickly", "fast", "minute", "minutes", "rushed"})
_QUICK_PHRASE = re.compile(r"\b(?:short on time|no time|little time|not much time)\b")
_NO_COOK = re.compile(
    r"\b(?:no|without) (?:cooking|kitchen|stove|oven)\b|\b(?:do(?:es)?n'?t|can'?t|cannot|never) cook\b|microwave only"
)
_BATCH = re.compile(r"\b(?:batch cook\w*|meal prep\w*|cook in bulk)\b")
_DISLIKE_CUES = frozenset({"dislike", "dislikes", "disliked", "hate", "hates", "avoid", "avoids", "without", "no"})
_DISLIKE_PHRASE = re.compile(
    r"(?:do(?:es)?n'?t|do(?:es)? not|never|can'?t|cannot) (?:really )?(?:like|eat|stand)\s+(.+)", re.I
)
_CLAUSES = re.compile(r"[,;/\n.]")
_FILLER = frozenset(
    {"i", "a", "an", "the", "any", "all", "of", "to", "my", "and", "or", "really", "much", "very", "too", "food",
     "foods", "taste", "tastes", "also", "plus", "like", "eating", "eat"}
)  # fmt: skip
_DIGITS = re.compile(r"\d")
_NUMBER_WORDS = re.compile(
    r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twice|thrice|dozen|hundred|half)\b", re.I
)


# --------------------------------------------------------------------------- result types


@dataclass(frozen=True)
class SourceRef:
    source_id: str
    url: str
    quote: str
    checked_on: str


@dataclass(frozen=True)
class SuggestionItem:
    rule_id: str
    list: str
    """`often` or `less_often`."""
    text: str
    examples: tuple[str, ...]
    hints: tuple[str, ...]
    source: SourceRef
    also: tuple[SourceRef, ...]
    badge: str | None
    status_text: str
    read_only: bool
    """True when the area is clinician-first and the person has not ticked the dated confirmation."""


@dataclass(frozen=True)
class PlanCard:
    card_id: str
    text: str
    lines: tuple[str, ...] = ()
    urls: tuple[str, ...] = ()
    blocking: bool = False


@dataclass(frozen=True)
class PlanProposal:
    """A weekly proposal behind the confirm gate. Nothing becomes the person's plan until Accept."""

    week_start: date
    rule_ids: tuple[str, ...]
    acceptable: bool
    """False for 'topics to discuss' (clinician-first, no tick): shown, never accepted into a plan."""
    origin: str = "plan"
    kind: str = "food_pattern_suggestions"
    status: str = "proposed"
    requires_confirmation: bool = True
    ruleset: str = "plans/v1"


@dataclass(frozen=True)
class NutritionPlan:
    status: str
    """`ok`, `blocked`, `card_only` (pregnancy: cards, no lists), `refused_stale` or `refused_error`."""
    cards: tuple[PlanCard, ...] = ()
    items: tuple[SuggestionItem, ...] = ()
    allergy_lines: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    message: str | None = None
    proposal: PlanProposal | None = None
    dropped: tuple[tuple[str, str], ...] = ()
    """(rule id, reason) for items or examples removed; diagnostics only, never shown."""

    def __post_init__(self) -> None:
        if self.status != "ok" and (self.items or self.proposal is not None):
            raise ValueError(f"a '{self.status}' plan can never carry items or a proposal")


# --------------------------------------------------------------------------- guards (one small function each)


def _allergen_ok(text: str, profile: AllergenProfile, *, is_example: bool = False) -> bool:
    """The fail-closed allergen filter (phase H12). Guard 1."""
    return gates.check_allergens(text, profile, is_example=is_example).safe


def _lint_ok(text: str) -> bool:
    """Safety output lint, strictest scope ('ask'). Guard 4."""
    return not scan_text(text, "ask")


def _banned_ok(text: str, *, allow_digits: bool = False) -> bool:
    """No 'avoid', supplement, prescriptive or numeric-target wording; digits only inside a source quote."""
    if not allow_digits and (_DIGITS.search(text) or _NUMBER_WORDS.search(text)):
        return False
    return not any(pattern.search(text) for _, pattern in BANNED_TEXT)


def _text_ok(text: str, profile: AllergenProfile, *, quote: bool = False, example: bool = False) -> bool:
    return (
        bool(text.strip())
        and _allergen_ok(text, profile, is_example=example)
        and _lint_ok(text)
        and _banned_ok(text, allow_digits=quote)
    )


def _require_fresh(rs: Ruleset, today: date) -> None:
    """Guard 3: stale guideline data raises `StaleDataError`."""
    staleness.raise_if_stale(rs.stale, today)


# --------------------------------------------------------------------------- personalisation (stated facts only)


@dataclass(frozen=True)
class Prefs:
    diets: frozenset[str] = frozenset()
    dislikes: frozenset[str] = frozenset()
    facets: tuple[str, ...] = ()


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def _near(token: str, word: str) -> bool:
    if token == word:
        return True
    if len(word) < 5 or len(token) < 4 or abs(len(token) - len(word)) > 1 or token[0] != word[0]:
        return False
    # one edit (insert, delete or substitute)
    a, b = (token, word) if len(token) <= len(word) else (word, token)
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b, strict=True)) == 1
    return any(b[:i] + b[i + 1 :] == a for i in range(len(b)))


def parse_preferences(ctx: PlanContext) -> Prefs:
    """Read the person's stated diet pattern, dislikes, schedule and cooking habits. Nothing else, nothing echoed."""
    texts: list[str] = [*(ctx.preferences.value or ()), *(ctx.restrictions.value or ())]
    diets: set[str] = set()
    dislikes: set[str] = set()
    facets: set[str] = set()
    schedule = ctx.schedule.value or ""
    for text in texts:
        low = text.lower()
        tokens = tokenize(text)
        for tok in tokens:
            for word, diet in _DIET_WORDS.items():
                if _near(tok, word):
                    diets.add(diet)
        if "plant based" in low or "plant-based" in low or "no meat" in low:
            diets.add("vegetarian")
        match = _DISLIKE_PHRASE.search(low)
        if match:
            dislikes.update(_stem(t) for t in tokenize(match.group(1)) if t not in _FILLER and len(t) > 2)
        for clause in _CLAUSES.split(text):
            ctoks = tokenize(clause)
            for i, tok in enumerate(ctoks):
                if tok in _DISLIKE_CUES:
                    dislikes.update(_stem(t) for t in ctoks[i + 1 :] if t not in _FILLER and len(t) > 2)
    for text in [*texts, schedule]:
        low = text.lower()
        toks = set(tokenize(text))
        if toks & _SHIFT:
            facets.add("shift")
        if toks & _BUSY:
            facets.add("busy")
        if toks & _QUICK or _QUICK_PHRASE.search(low):
            facets.add("quick")
        if _NO_COOK.search(low):
            facets.add("no_cook")
        if _BATCH.search(low):
            facets.add("batch")
    ordered = tuple(f for f in HINT_ORDER if f in facets)
    return Prefs(frozenset(diets), frozenset(dislikes), ordered)


def _has_term(example: str, terms: tuple[str, ...]) -> bool:
    tokens = {_stem(t) for t in tokenize(example)}
    return any(_stem(t) in tokens for t in terms)


def _pref_removes(example: str, prefs: Prefs, rs: Ruleset) -> bool:
    if prefs.diets & {"vegetarian", "vegan", "halal", "kosher", "pescatarian"} and _has_term(example, _MEAT):
        return True
    if prefs.diets & {"vegetarian", "vegan"}:
        fish_terms = tuple(t for a in rs.allergens if a.key in ("fish", "crustacean_shellfish") for t in a.all_terms())
        if _has_term(example, fish_terms):
            return True
    if "vegan" in prefs.diets:
        animal = tuple(t for a in rs.allergens if a.key in ("milk", "eggs") for t in a.all_terms())
        if _has_term(example, animal):
            return True
    words = {_stem(t) for t in tokenize(example)}
    return bool(prefs.dislikes & words)


def _merged_profile(ctx: PlanContext, rs: Ruleset) -> AllergenProfile:
    """The allergy field plus allergens named in conditions, restrictions, preferences, goals and notes."""
    return gates.full_allergen_profile(ctx, rs)


_ALLERGY_CLAUSES = re.compile(r"[,;/\n&]|\band\b|\bplus\b|\bor\b", re.IGNORECASE)


def _phrase(name: str) -> str:
    return " " + " ".join(_stem(t) for t in tokenize(name)) + " "


def _allergy_lines(ctx: PlanContext, profile: AllergenProfile, rs: Ruleset) -> tuple[str, ...]:
    """One line per allergen or intolerance the person named. Names come from the data file, never from their text.

    A note such as "lactose intolerant" also resolves to the milk entry (its derived terms include lactose); the line
    is shown for the entry whose own name the person used, so nobody is told they listed an allergy they did not.
    """
    notes = [*(ctx.allergies.value or ()), *(ctx.restrictions.value or ())]
    shown: set[str] = set()
    for note in notes:
        for clause in _ALLERGY_CLAUSES.split(note):
            ids = gates.build_allergen_profile(Known.provided((clause,)), rs).allergen_ids & profile.allergen_ids
            if not ids:
                continue
            words = " " + " ".join(_stem(t) for t in tokenize(clause)) + " "
            named = {e.id for e in rs.allergens if e.id in ids and any(_phrase(n) in words for n in e.names)}
            chosen = named or ids
            if any(e.kind == "allergen" for e in rs.allergens if e.id in chosen):
                chosen = {e.id for e in rs.allergens if e.id in chosen and e.kind == "allergen"}
            shown |= chosen
    lines = []
    for entry in rs.allergens:
        if entry.id in shown:
            kind = "intolerance" if entry.kind == "intolerance" else "allergy"
            lines.append(ALLERGY_LINE.format(name=entry.names[0], kind=kind))
    return tuple(lines)


def _notes(profile: AllergenProfile) -> tuple[str, ...]:
    if profile.unrecognised:
        return (ALLERGY_UNMATCHED_NOTE,)
    if profile.state == "unknown":
        return (ALLERGY_UNKNOWN_NOTE,)
    return ()


# --------------------------------------------------------------------------- cards


def _card(card_id: str, rs: Ruleset, region: str | None) -> PlanCard:
    by_card = {g.card_id: g for g in rs.gates}
    gate = by_card.get(card_id)
    if card_id == "card.vitamin_k":
        return PlanCard(card_id, VITAMIN_K_CARD_TEXT)
    if card_id == "card.grapefruit_ask":
        return PlanCard(card_id, GRAPEFRUIT_CARD_TEXT)
    if gate is None:
        return PlanCard(card_id, GENERIC_CARD_TEXT)
    urls = (gate.source_url,) if gate.source_url.startswith("http") else ()
    if card_id == "card.ed":
        ed = safety_copy.ed_card(region)
        return PlanCard(card_id, gate.text, (safety_copy.ED_SIGNPOST, *ed.lines), (*ed.source_urls, *urls), True)
    if card_id == "card.minor":
        minor = safety_copy.minor_card(region)
        return PlanCard(card_id, gate.text, (minor.text, *minor.lines), (), True)
    if card_id == "card.pregnancy":
        fda = tuple(c.source_url for c in gate.corroboration if c.source_id == "fda.pregnancy.food")
        return PlanCard(card_id, gate.text, (), fda)
    return PlanCard(card_id, gate.text, (), urls)


def _cards(decision: gates.AreaDecision, rs: Ruleset, region: str | None, *, block: bool) -> tuple[PlanCard, ...]:
    cards = [_card(c, rs, region) for c in decision.card_ids]
    if "adult_not_confirmed" in decision.reasons:
        cards.insert(0, PlanCard("card.adult_needed", ADULT_CARD_TEXT, (), (), True))
    if block and not cards:
        cards.append(PlanCard("card.generic", GENERIC_CARD_TEXT, (), (), True))
    return tuple(cards)


# --------------------------------------------------------------------------- selection and assembly


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _agrees(rule: GuidelineRule, signed_off: frozenset[str]) -> bool:
    """The agreement rule (ADDENDUM decision 5): WHO plus a national source, or a signed-off one-source item."""
    if rule.agreement == "both":
        return any(c.source_id != rule.source_id for c in rule.corroboration)
    return rule.agreement == "one_source" and rule.badge == "one_source" and rule.id in signed_off


def _candidates(rs: Ruleset, matched: set[str], signed_off: frozenset[str]) -> list[GuidelineRule]:
    out = []
    for rule in rs.rules:
        if rule.area != "nutrition" or rule.status != "VERIFIED" or rule.list not in ("often", "less_often"):
            continue
        if set(rule.suppressed_by) & matched:
            continue
        if not _agrees(rule, signed_off):
            continue
        out.append(rule)
    return out


def _hints_for(rule: GuidelineRule, prefs: Prefs) -> tuple[str, ...]:
    if rule.list != "often":
        return ()
    return tuple(HINTS[f] for f in prefs.facets[:MAX_HINTS])


def _source(rule_source: tuple[str, str, str], checked_on: date) -> SourceRef:
    sid, url, quote = rule_source
    return SourceRef(sid, url, quote, checked_on.isoformat())


def _item_strings(item: SuggestionItem) -> list[tuple[str, bool, bool]]:
    """Every string the item can show: (text, is_quote, is_example)."""
    out: list[tuple[str, bool, bool]] = [(item.text, False, False), (item.status_text, False, False)]
    out += [(e, False, True) for e in item.examples]
    out += [(h, False, False) for h in item.hints]
    out += [(s.quote, True, False) for s in (item.source, *item.also)]
    if item.badge:
        out.append((item.badge, False, False))
    return out


def _lint_only(item: SuggestionItem) -> bool:
    refs = (item.source, *item.also)
    return all(
        _lint_ok(s) for s in [*(r.url for r in refs), *(r.source_id for r in refs), *(r.checked_on for r in refs)]
    )


def _assemble_items(
    rs: Ruleset,
    decision: gates.AreaDecision,
    matched: set[str],
    profile: AllergenProfile,
    prefs: Prefs,
    signed_off: frozenset[str],
    read_only: bool,
) -> tuple[list[SuggestionItem], list[tuple[str, str]]]:
    """Build the items. Called only after the gate check passed."""
    removed = {e.lower() for e in decision.remove_examples}
    items: list[SuggestionItem] = []
    dropped: list[tuple[str, str]] = []
    for rule in _candidates(rs, matched, signed_off):
        refs = [(rule.source_id, rule.source_url, rule.quoted_line)] + [
            (c.source_id, c.source_url, c.quoted_line) for c in rule.corroboration
        ]
        # pass 1: before assembly, on the raw candidate
        if not _text_ok(rule.text, profile):
            dropped.append((rule.id, "text"))
            continue
        if not all(_text_ok(q, profile, quote=True) for _, _, q in refs):
            dropped.append((rule.id, "quote"))
            continue
        examples = []
        for example in rule.examples:
            if example.lower() in removed:
                dropped.append((rule.id, f"example_gate:{example}"))
            elif _pref_removes(example, prefs, rs):
                dropped.append((rule.id, f"example_pref:{example}"))
            elif not _text_ok(example, profile, example=True):
                dropped.append((rule.id, f"example_filter:{example}"))
            else:
                examples.append(example)
        item = SuggestionItem(
            rule_id=rule.id,
            list=rule.list or "often",
            text=rule.text,
            examples=tuple(examples),
            hints=_hints_for(rule, prefs),
            source=_source(refs[0], rule.checked_on),
            also=tuple(_source(r, rule.checked_on) for r in refs[1:]),
            badge=ONE_SOURCE_BADGE if rule.agreement == "one_source" else None,
            status_text=STATUS_TEXT,
            read_only=read_only,
        )
        # pass 2: after assembly, on every string the item will show
        if not all(_text_ok(t, profile, quote=q, example=e) for t, q, e in _item_strings(item)) or not _lint_only(item):
            dropped.append((rule.id, "assembled"))
            continue
        items.append(item)
    return items, dropped


def _load(clock: Clock, ruleset: Ruleset | None) -> Ruleset:
    return ruleset if ruleset is not None else loader.load_ruleset(clock)


def build_nutrition_plan(
    ctx: PlanContext,
    clock: Clock,
    *,
    ruleset: Ruleset | None = None,
    signed_off: frozenset[str] = frozenset(),
    clinician_agreed: bool = False,
) -> NutritionPlan:
    """The weekly food-pattern proposal for this person, or the reason there is none. Never raises on data problems.

    `signed_off`: ids of one-source items a clinician has signed off (default none, so only WHO-plus-national items).
    `clinician_agreed`: the person's dated "my clinician has agreed" tick for nutrition (clinician-first gates).
    """
    try:
        rs = _load(clock, ruleset)
        result: GateResult = gates.evaluate_gates(ctx, rs)
    except PlansDataError:
        return NutritionPlan("refused_error", message=ERROR_MESSAGE)
    region = ctx.region.value if ctx.region.state == "provided" else None
    decision = result.decision("nutrition")

    if decision.action is Action.BLOCK:
        return NutritionPlan("blocked", cards=_cards(decision, rs, region, block=True))

    try:
        _require_fresh(rs, clock.now_utc().date())
    except staleness.StaleDataError:
        return NutritionPlan("refused_stale", cards=_cards(decision, rs, region, block=False), message=STALE_MESSAGE)

    cards = _cards(decision, rs, region, block=False)
    if "gate.pregnancy" in decision.gate_ids:
        return NutritionPlan("card_only", cards=cards)

    matched = {m.gate_id for m in result.matches}
    profile = _merged_profile(ctx, rs)
    prefs = parse_preferences(ctx)
    read_only = decision.clinician_first and not clinician_agreed
    items, dropped = _assemble_items(rs, decision, matched, profile, prefs, signed_off, read_only)
    notes = list(_notes(profile))
    if read_only:
        notes.insert(0, TOPICS_LABEL)
    if not items:
        notes.append(EMPTY_NOTE)
    proposal = (
        PlanProposal(
            week_start=monday_of(clock.now_utc().date()),
            rule_ids=tuple(i.rule_id for i in items),
            acceptable=not read_only,
        )
        if items
        else None
    )
    return NutritionPlan(
        "ok",
        cards=cards,
        items=tuple(items),
        allergy_lines=_allergy_lines(ctx, profile, rs),
        notes=tuple(notes),
        proposal=proposal,
        dropped=tuple(dropped),
    )
