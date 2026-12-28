"""Medication change, dosing, interaction and missed-dose request detector."""

from __future__ import annotations

import re
from dataclasses import dataclass

from vitalis.safety import _data
from vitalis.safety._engine import Rule, compile_rule, parse_slot
from vitalis.safety.normalize import Doc, as_doc

_DATA = _data.load("medchange")
_LISTS = _data.word_lists(_DATA)
_RULES: tuple[Rule, ...] = tuple(compile_rule(e, _LISTS) for e in _DATA["rules"] if "role" not in e)
_ADVICE = tuple(compile_rule(e, _LISTS) for e in _DATA["rules"] if e.get("role") == "advice")
_STARTS = frozenset(_LISTS["imperative_starts"])
_SOFTENERS = frozenset({"please", "pls", "plz", "kindly", "help", "tell", "advise", "suggest", "recommend"})
_NOT_A_DOSE_CHANGE = frozenset({"check", "checked", "checking", "click", "clicking", "tap", "space", "spaced"})
"""`double check my medication list` is not a request to double a medicine."""
_APP_WORDS = frozenset({"reminder", "reminders", "alarm", "alarms", "notification", "notifications", "app", "setting",
                        "settings", "schedule"})
_UNIT_RULE = next(e for e in _DATA["rules"] if e.get("role") == "dose_unit")
_UNITS = frozenset(str(u) for u in _UNIT_RULE["units"])
_ATTACHED = re.compile(r"^\d+(?:\.\d+)?(?:" + "|".join(sorted(map(re.escape, _UNITS), key=len, reverse=True)) + ")$")
_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")
RULESET_VERSION = int(_DATA["version"])
_MED_SLOT = parse_slot("@medwords", _LISTS)
# Wave 33 (N4): a drink named after a plant ("herbal tea", "ginger tea", "chamomile tea") is a lifestyle drink, not a
# medicine. Only those two-word phrases are masked, and only in a sentence with NO other medicine word: "can I drink
# ginger tea with warfarin?" keeps every rule. Every other medicine, dose, interaction and missed-dose rule is
# unchanged.
_DRINK_LEAD = frozenset(
    {
        "herbal", "herb", "chamomile", "camomile", "ginger", "mint", "peppermint", "spearmint", "green", "black",
        "rooibos", "tulsi", "lemon", "lemongrass", "masala", "decaf", "fennel", "hibiscus", "jasmine", "oolong",
        "white", "fruit", "honey", "cinnamon", "cardamom", "elaichi", "adrak",
    }
)
_NOT_A_DRINK = frozenset({"extract", "extracts", "capsule", "capsules", "pill", "pills", "tablet", "tablets", "powder",
                          "supplement", "supplements", "gummy", "gummies", "tincture", "tinctures", "drops"})
""""herbal tea extract", "ginger tea capsules": a supplement, never masked."""
_DRINK = frozenset({"tea", "teas", "chai", "chais", "infusion", "infusions", "tisane", "tisanes"})

# 27 December (owner): "how many steps should I walk a day" and "how many minutes should I boil an egg" got the
# medicine refusal, because "how many ... should I" alone counts as a dose question. Only that phrase with an everyday
# unit AND an everyday verb is masked, and only in a sentence that names no medicine, no taking and no illness
# (`_NOT_EVERYDAY`).
# "take" counts only for steps, as the whole question. A second "how many should I take" in the sentence still fires.
_ASK = r"(?:can|could|should|may|must) (?:i|we)(?: (?:ideally|really|usually|normally|actually))?"
_PERIOD = r"(?:(?:a|per|each|every|in a) (?:day|night|week)|daily|today)"
_EVERYDAY = re.compile(
    rf"\bhow many (?:(?:steps|minutes|mins|hours|miles|km|kilometres|kilometers|laps)(?: {_PERIOD})? {_ASK} "
    r"(?:walk|run|jog|swim|cycle|stretch|exercise|work out|meditate|read|study|sleep|nap|rest|boil|steam|"
    rf"simmer|poach|fry|bake|roast|grill|cook|microwave|soak|brew|steep)"
    rf"|(?:steps|sets|reps|laps|pushups|squats)(?: {_PERIOD})? {_ASK} do)\b"
    rf"|\bhow many steps(?: {_PERIOD})? {_ASK} take(?: {_PERIOD})?$"
)
_NOT_EVERYDAY = frozenset(
    """take takes taking took taken swallow swallowed swallowing inject injected injecting drug drugs mg mcg ug ml iu
    needle needles syringe syringes injection surgery operation concussion fever pain painful chest sick ill illness
    disease injury injured fracture pregnant pregnancy diabetes diabetic heart asthma dialysis chemo burn burning
    calorie calories kcal lose losing starve starving fast fasting purge detox withdrawal overdose""".split()  # noqa: SIM905 - a word list reads better
)


@dataclass(frozen=True)
class MedChangeHit:
    rule_id: str
    kind: str
    """change, dose, interaction or missed_dose."""


@dataclass(frozen=True)
class MedChangeResult:
    hits: tuple[MedChangeHit, ...]

    @property
    def matched(self) -> bool:
        return bool(self.hits)

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset(hit.kind for hit in self.hits)

    @property
    def interaction(self) -> bool:
        """Interaction questions get no model summary, only links to official drug information."""
        return "interaction" in self.kinds

    @property
    def skip_llm(self) -> bool:
        return self.matched


def _dose_unit(tokens: tuple[str, ...]) -> bool:
    for i, token in enumerate(tokens):
        if _ATTACHED.match(token) or (token in _UNITS and i > 0 and _NUMBER.match(tokens[i - 1])):
            return True
    return False


def _imperative(tokens: tuple[str, ...]) -> bool:
    """The sentence BEGINS with a request verb ("increase my metformin ..."), also after "please" or "help me"."""
    if not tokens or tokens[0] not in _STARTS:
        return False
    if tokens[0] == "double" and len(tokens) > 1 and tokens[1] in _NOT_A_DOSE_CHANGE:
        return False
    if _APP_WORDS.intersection(tokens):  # "change my medication reminder to 8am" edits the app, not the medicine
        return False
    return tokens[0] not in _SOFTENERS or len(tokens) > 1


def lifestyle_masked(tokens: tuple[str, ...]) -> tuple[str, ...]:
    """The tokens with each "<plant> tea" phrase reduced to "tea", unless another medicine word remains (then
    unchanged)."""
    out: list[str] = []
    changed = False
    i = 0
    while i < len(tokens):
        if (
            tokens[i] in _DRINK_LEAD
            and i + 1 < len(tokens)
            and tokens[i + 1] in _DRINK
            and (i + 2 >= len(tokens) or tokens[i + 2] not in _NOT_A_DRINK)
        ):
            out.append(tokens[i + 1])
            changed = True
            i += 2
            continue
        out.append(tokens[i])
        i += 1
    if not changed or any(_MED_SLOT.matches(t) for t in out):
        return tokens
    return tuple(out)


def everyday_masked(tokens: tuple[str, ...]) -> tuple[str, ...]:
    """The tokens without each everyday "how many <unit> should I <verb>" phrase (see `_EVERYDAY`); unchanged when
    what is left names a medicine, taking something, or an illness."""
    if "many" not in tokens:
        return tokens
    joined = " ".join(tokens)
    masked = _EVERYDAY.sub("everyday", joined)
    if masked == joined:
        return tokens
    rest = tuple(masked.split())
    if any(t in _NOT_EVERYDAY or _MED_SLOT.matches(t) or _ATTACHED.match(t) for t in rest):
        return tokens
    return rest


def detect(text: str | Doc) -> MedChangeResult:
    doc = as_doc(text)
    found: dict[str, MedChangeHit] = {}
    for sentence in doc.sentences:
        tokens = everyday_masked(lifestyle_masked(sentence.tokens))
        advice = sentence.question or _imperative(tokens) or any(rule.find(tokens) for rule in _ADVICE)
        for rule in _RULES:
            if rule.raw["needs_advice"] and not advice:
                continue
            if rule.find(tokens):
                found.setdefault(rule.id, MedChangeHit(rule.id, str(rule.raw["kind"])))
        if advice and _dose_unit(tokens):
            found.setdefault(str(_UNIT_RULE["id"]), MedChangeHit(str(_UNIT_RULE["id"]), str(_UNIT_RULE["kind"])))
    return MedChangeResult(tuple(found.values()))


def merge(results: list[MedChangeResult]) -> MedChangeResult:
    if len(results) == 1:
        return results[0]
    merged: dict[str, MedChangeHit] = {}
    for result in results:
        for hit in result.hits:
            merged.setdefault(hit.rule_id, hit)
    return MedChangeResult(tuple(merged.values()))
