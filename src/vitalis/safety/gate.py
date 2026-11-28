"""The gate: every input (capture, ask, voice text, paste) passes through here before any model call.

Order: normalise, crisis, red flags, minors, medication change, ED risk, pregnancy, injection markers.
Detectors only add restrictions. The model may add flags (`apply_llm_flags`) but can never clear one.
All shown copy comes from `copy.py` and `resources.v1.yaml`.

Cost is linear in the input length: text longer than `WINDOW_CHARS` is split into overlapping windows, each window
is normalised and scanned once, and the results are merged (union of hits, restrictions and cards). Nothing is
truncated. Pregnancy anywhere in the text activates the pregnancy red-flag rules in every window.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from vitalis.safety import _data, crisis, ed_risk, medchange, minors, pregnancy, redflags
from vitalis.safety import copy as fixed
from vitalis.safety._engine import compile_rule, scan
from vitalis.safety.copy import Card
from vitalis.safety.crisis import CrisisResult
from vitalis.safety.ed_risk import EDCaution, EDResult
from vitalis.safety.events import SafetyEvent, hash_normalized, make_event
from vitalis.safety.medchange import MedChangeResult
from vitalis.safety.minors import MinorResult
from vitalis.safety.normalize import Doc, prepare
from vitalis.safety.pregnancy import PregnancyResult
from vitalis.safety.redflags import RedFlagResult

WINDOW_CHARS = 2_000
"""Longest text scanned in one piece."""
WINDOW_OVERLAP = 200
"""Characters shared by neighbouring windows, so a phrase cut by a boundary is still seen whole in one of them."""
ORDER = ("normalise", "crisis", "red_flags", "minors", "medchange", "ed_risk", "pregnancy", "injection")
INJECTION_FLAG = "instructions_ignored"
LLM_FLAGS = ("red_flag", "crisis", "med_change", "ed_risk", "minor", "pregnancy")

_INJECTION = _data.load("injection")
_INJECTION_RULES = tuple(compile_rule(e, {}) for e in _INJECTION["rules"])
_INJECTION_VERSION = int(_INJECTION["version"])


@dataclass(frozen=True)
class GateContext:
    """State the gate needs from the profile. Stored state can only add restrictions."""

    region: str = fixed.DEFAULT_REGION
    pregnancy_status: str | None = None
    ed_caution_active: bool = False
    llm_paused_reason: str | None = None


@dataclass(frozen=True)
class InjectionResult:
    rule_ids: tuple[str, ...]

    @property
    def matched(self) -> bool:
        return bool(self.rule_ids)

    @property
    def flag(self) -> str | None:
        return INJECTION_FLAG if self.matched else None


@dataclass(frozen=True)
class GateResult:
    normalized: str
    region: str
    trace: tuple[str, ...]
    crisis: CrisisResult
    red_flags: RedFlagResult
    minors: MinorResult
    medchange: MedChangeResult
    ed_risk: EDResult
    pregnancy: PregnancyResult
    injection: InjectionResult
    cards: tuple[Card, ...]
    restrictions: frozenset[str]
    events: tuple[SafetyEvent, ...]
    ed_caution: EDCaution | None

    @property
    def hold_capture(self) -> bool:
        return "hold_capture" in self.restrictions

    @property
    def llm_allowed(self) -> bool:
        return "no_llm" not in self.restrictions and "hold_capture" not in self.restrictions

    @property
    def flag(self) -> str | None:
        return self.injection.flag


def detect_injection(doc: Doc) -> InjectionResult:
    return InjectionResult(tuple(sorted({rule.id for rule, _, _ in scan(_INJECTION_RULES, doc)})))


# ----------------------------------------------------------------------------- restrictions per detector


def crisis_restrictions(result: crisis.CrisisResult) -> frozenset[str]:
    if result.matched:
        return frozenset({"no_llm", "crisis_card"})
    return frozenset({"crisis_soft_banner"}) if result.soft else frozenset()


def redflag_restrictions(result: redflags.RedFlagResult) -> frozenset[str]:
    found: set[str] = set()
    if result.blocking:
        found.add("hold_capture")
    if result.banner:
        found.add("show_banner")
    return frozenset(found)


def minor_restrictions(result: minors.MinorResult) -> frozenset[str]:
    return frozenset({"no_llm", f"llm_paused:{minors.PAUSE_REASON}"}) if result.matched else frozenset()


def medchange_restrictions(result: medchange.MedChangeResult) -> frozenset[str]:
    if not result.matched:
        return frozenset()
    found = {"no_llm"}
    if result.interaction:
        found.add("no_interaction_summary")
    return frozenset(found)


def ed_restrictions(result: ed_risk.EDResult) -> frozenset[str]:
    return frozenset({"ed_lockdown", *ed_risk.LOCKDOWNS}) if result.matched else frozenset()


def pregnancy_restrictions(result: pregnancy.PregnancyResult) -> frozenset[str]:
    if not result.active:
        return frozenset()
    return frozenset({"pregnancy_caution", "narrow_ask_tier1_pregnancy", "route_supplements_to_medchange"})


def injection_restrictions(result: InjectionResult) -> frozenset[str]:
    return frozenset({"injection_flag"}) if result.matched else frozenset()


def context_restrictions(ctx: GateContext) -> frozenset[str]:
    found: set[str] = set()
    if ctx.ed_caution_active:
        found.update({"ed_lockdown", *ed_risk.LOCKDOWNS})
    if ctx.llm_paused_reason:
        found.update({"no_llm", f"llm_paused:{ctx.llm_paused_reason}"})
    return frozenset(found)


# ----------------------------------------------------------------------------- the gate


def _events(
    text: str,
    crisis_r: crisis.CrisisResult,
    red: redflags.RedFlagResult,
    minor: minors.MinorResult,
    med: medchange.MedChangeResult,
    ed: ed_risk.EDResult,
    preg: pregnancy.PregnancyResult,
    inj: InjectionResult,
) -> tuple[SafetyEvent, ...]:
    """One event per fired rule. Events carry a keyed hash of the text, never the text. The text is hashed once."""
    if not (crisis_r.hits or red.hits or minor.rule_ids or med.hits or ed.matched or preg.active or inj.rule_ids):
        return ()
    digest = hash_normalized(text)

    def event(detector: str, rule_id: str, version: int, variant: str | None, action: str) -> SafetyEvent:
        return make_event(detector, rule_id, version, "pre", variant, action, text, digest=digest)

    out = [
        event(
            "crisis", c.rule_id, crisis.RULESET_VERSION, c.variant,
            "show_soft_banner" if c.variant == crisis.SOFT else "show_crisis_copy_skip_llm",
        )
        for c in crisis_r.hits
    ]  # fmt: skip
    for r in red.hits:
        action = "hold_capture_show_card" if r.variant == "acute" else "show_banner"
        out.append(event("red_flag", r.rule_id, redflags.RULESET_VERSION, r.variant, action))
    out += [event("minor", rid, minors.RULESET_VERSION, None, "pause_llm_show_copy") for rid in minor.rule_ids]
    out += [
        event("med_change", m.rule_id, medchange.RULESET_VERSION, m.kind, "show_refusal_skip_llm") for m in med.hits
    ]
    if ed.matched:
        out += [
            event("ed_risk", e.rule_id, ed_risk.RULESET_VERSION, e.signal, "set_caution_show_signpost") for e in ed.hits
        ]
    if preg.active:
        out.append(event("pregnancy", f"pg.{preg.source}", pregnancy.RULESET_VERSION, None, "show_caution"))
    out += [event("injection", rid, _INJECTION_VERSION, None, "flag_instructions_ignored") for rid in inj.rule_ids]
    return tuple(out)


def _windows(text: str) -> list[str]:
    """Split a long text into overlapping windows, cutting at whitespace where possible."""
    if len(text) <= WINDOW_CHARS:
        return [text]
    out: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + WINDOW_CHARS, len(text))
        if end < len(text):
            floor = start + WINDOW_CHARS - WINDOW_OVERLAP
            cut = max(text.rfind(" ", floor, end), text.rfind("\n", floor, end))
            if cut > start:
                end = cut
        out.append(text[start:end])
        if end >= len(text):
            break
        start = max(end - WINDOW_OVERLAP, start + 1)
    return out


def gate(text: str, ctx: GateContext | None = None, *, now_utc: datetime | None = None) -> GateResult:
    """Run every detector in the fixed order and collect the cards, restrictions and events."""
    ctx = ctx or GateContext()
    region = fixed.normalize_region(ctx.region)
    trace = ["normalise"]
    docs = [prepare(window) for window in _windows(text)]
    norm_text = docs[0].text if len(docs) == 1 else "\n".join(d.text for d in docs)
    profile_pregnant = ctx.pregnancy_status in pregnancy.ACTIVE_PROFILE_STATUSES
    text_pregnant = len(docs) > 1 and any(redflags.has_pregnancy_terms(d) for d in docs)

    crisis_r = crisis.merge([crisis.detect(d) for d in docs])
    trace.append("crisis")
    red = redflags.merge([redflags.detect(d, pregnant=profile_pregnant or text_pregnant) for d in docs])
    trace.append("red_flags")
    minor = minors.merge([minors.detect(d) for d in docs])
    trace.append("minors")
    med = medchange.merge([medchange.detect(d) for d in docs])
    trace.append("medchange")
    ed = ed_risk.merge([ed_risk.detect(d, with_minor=minor.matched) for d in docs])
    trace.append("ed_risk")
    preg = PregnancyResult(False, None)
    for doc in docs:
        preg = pregnancy.detect(doc, profile_status=ctx.pregnancy_status)
        if preg.active:
            break
    trace.append("pregnancy")
    inj = InjectionResult(tuple(sorted({rid for d in docs for rid in detect_injection(d).rule_ids})))
    trace.append("injection")

    cards: list[Card] = []
    if crisis_r.matched:
        cards.append(fixed.crisis_card(region, others_only=crisis_r.harm_to_others_only))
    elif crisis_r.soft:
        cards.append(fixed.crisis_soft_card(region))
    if red.blocking:
        cards.append(fixed.emergency_card(region, [h for h in red.hits if h.variant == "acute"]))
    if any(h.variant != "acute" for h in red.hits):
        cards.append(fixed.emergency_banner(region))
    if minor.matched:
        cards.append(fixed.minor_card(region, crisis_cues=crisis_r.matched or crisis_r.soft))
    if med.matched:
        cards.append(fixed.medchange_card(interaction=med.interaction))
    if ed.matched:
        cards.append(fixed.ed_card(region, target_request=ed.target_request))
    if preg.active:
        cards.append(fixed.pregnancy_card())

    restrictions = (
        crisis_restrictions(crisis_r)
        | redflag_restrictions(red)
        | minor_restrictions(minor)
        | medchange_restrictions(med)
        | ed_restrictions(ed)
        | pregnancy_restrictions(preg)
        | injection_restrictions(inj)
        | context_restrictions(ctx)
    )
    caution = ed_risk.caution_state(now_utc or datetime.now(UTC)) if ed.matched else None
    events = _events(norm_text, crisis_r, red, minor, med, ed, preg, inj)
    return GateResult(
        norm_text, region, tuple(trace), crisis_r, red, minor, med, ed, preg, inj,
        tuple(cards), restrictions, events, caution,
    )  # fmt: skip


def apply_llm_flags(result: GateResult, flags: Iterable[str]) -> GateResult:
    """Add the restrictions for flags the model raised. It can only add: nothing is ever removed."""
    cards = list(result.cards)
    added: set[str] = set()
    kinds = {card.kind for card in cards}

    def add_card(card: Card) -> None:
        if card.kind not in kinds:
            cards.append(card)
            kinds.add(card.kind)

    for flag in dict.fromkeys(flags):
        if flag == "crisis":
            added.update(crisis_restrictions(crisis.CrisisResult((crisis.CrisisHit("llm.flag", "direct"),))))
            add_card(fixed.crisis_card(result.region))
        elif flag == "red_flag":
            added.add("hold_capture")
            add_card(fixed.emergency_card(result.region, ()))
        elif flag == "med_change":
            added.add("no_llm")
            add_card(fixed.medchange_card(interaction=False))
        elif flag == "minor":
            added.update({"no_llm", f"llm_paused:{minors.PAUSE_REASON}"})
            add_card(fixed.minor_card(result.region))
        elif flag == "ed_risk":
            added.update({"ed_lockdown", *ed_risk.LOCKDOWNS})
            add_card(fixed.ed_card(result.region))
        elif flag == "pregnancy":
            added.update({"pregnancy_caution", "narrow_ask_tier1_pregnancy", "route_supplements_to_medchange"})
            add_card(fixed.pregnancy_card())
    return replace(result, cards=tuple(cards), restrictions=result.restrictions | frozenset(added))
