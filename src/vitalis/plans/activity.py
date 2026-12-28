"""Activity and recovery plan generator (ADDENDUM-1 section 7, phase H14): a weekly PROPOSAL, never an automatic climb.

Code selects, code filters, code writes the words. There is no model here (the optional rewording task `phrase_plan`
is phase H17) and no database write (see docs/ACTIVITY-PLAN.md for what that leaves open).

Flow, in this order (nothing earlier may be skipped or reordered)
1. `evaluate_gates` (phase H12, public function only) decides for the activity area. BLOCK (a possible minor, an adult
   who has not confirmed adulthood) returns the fixed card(s) and no plan. Every builder below is reached only after
   this check.
2. Recent symptom entries are read. An acute red-flag hit (chest pain, fainting, ...) routes to the emergency card,
   never to a plan. Any other symptom entry in the last 14 days freezes progression and shows the stop rules.
3. ED caution or history gives a card only (no minutes, no days). An unanswered pregnancy question gives the question
   card first and no plan.
4. The guideline data must be fresh (`StaleDataError` gives a refused plan, gate cards kept).
5. Clinician-first areas (heart condition, injury, pregnancy, diabetes, kidney, any other condition) show the
   guideline items as topics to discuss; the weekly structure appears only after the dated "my clinician agreed" tick,
   and progression is never offered for these areas, tick or no tick.
6. The weekly structure STARTS at the person's logged baseline or the guideline amount, whichever is lower (an
   unlogged or zero baseline starts at the entry level), and the ceiling is the guideline amount read from the verified
   guideline data (150 minutes of moderate activity plus 2 strength days for adults). There is no override path.
7. A step up is only ever an OFFER (`StepOffer`): one small step, at most one per 14 days, only after two good weeks, a
   clear 14 days, no symptoms and no low-energy or poor-sleep signals. `accept_step` is the only code that turns an
   offer into a new `PlanState`, and only with an explicit `accepted=True`. Adaptation only holds or reduces.

Numbers: the only numeric fields a plan may show are listed in `NUMERIC_FIELDS`; digits are allowed inside verbatim
source quotes. Every string the generator writes is linted and scanned again before the plan is returned.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from datetime import date, timedelta

from vitalis.interfaces import Clock
from vitalis.plans import gates, loader, staleness
from vitalis.plans.context import PlanContext
from vitalis.plans.gates import Action
from vitalis.plans.loader import Ruleset
from vitalis.plans.nutrition import STATUS_TEXT, TOPICS_LABEL, PlanCard, PlanProposal, SourceRef, monday_of
from vitalis.plans.schema import BANNED_TEXT, GuidelineRule, PlansDataError
from vitalis.safety import copy as safety_copy
from vitalis.safety import redflags
from vitalis.safety.normalize import tokenize
from vitalis.safety.output_lint import scan_text
from vitalis.safety.redflags import RedFlagHit, RedFlagResult

__all__ = [
    "ENTRY_MINUTES",
    "ERROR_MESSAGE",
    "FIRST_LEVEL_MINUTES",
    "FIRST_LEVEL_STRENGTH",
    "FIXED_STRINGS",
    "INTERVAL_DAYS",
    "NUMERIC_FIELDS",
    "PAIN_STOP_RULE",
    "SMALLER_NOTE",
    "STALE_MESSAGE",
    "STATUS_TEXT",
    "STEP_MINUTES",
    "TOPICS_LABEL",
    "ActivityInputs",
    "ActivityItem",
    "ActivityPlan",
    "PlanState",
    "StepOffer",
    "StepRefused",
    "SymptomEntry",
    "WeekLog",
    "WeeklyStructure",
    "accept_step",
    "build_activity_plan",
    "numeric_values",
    "recheck_before_accept",
    "state_from_plan",
]

# --------------------------------------------------------------------------- design constants (UNVERIFIED as evidence)
# The guideline gives the principle ("start low and go slow", ADDENDUM section 7), not the step. These sizes are
# design choices for a clinician to review (ADDENDUM section 17 item 3).

ENTRY_MINUTES = 20
"""Where a person with no logged activity (or zero logged minutes) starts: the ladder's level 0."""
STEP_MINUTES = 10
FIRST_LEVEL_MINUTES = ENTRY_MINUTES + STEP_MINUTES
"""The first level made from logs never starts above the entry level plus one step (red-team nit 13)."""
FIRST_LEVEL_STRENGTH = 1
"""The largest step in weekly minutes, offered at most once per interval."""
INTERVAL_DAYS = 14
SYMPTOM_DAYS = 14
LOW_ENERGY_DAYS = 14
LOW_ENERGY_REDUCE = 3
POOR_SLEEP_DAYS = 7
POOR_SLEEP_NIGHTS = 3
OFFER_VALID_DAYS = 7
CHUNK_MINUTES = 30
MAX_MOVE_DAYS = 5
"""At most five movement days, so at least two days a week have nothing planned."""
TREND_WEEKS = 3

NUMERIC_FIELDS: tuple[str, ...] = (
    "structure.minutes_per_week",
    "structure.strength_days",
    "structure.ceiling_minutes",
    "structure.ceiling_strength_days",
    "offer.to_minutes_per_week",
    "offer.to_strength_days",
    "trend.week_minutes",
    "trend.sessions_done",
    "trend.sessions_planned",
)
"""Exactly the numbers a plan may show outside a verbatim source quote. A test pins this list."""

PAIN_STOP_RULE = "If pain during or after activity doesn't settle, stop that activity and check with a clinician."
STOP_HEADING = "Stop the activity if any of these happen."
STOP_CARD_TEXT = "Stop rules for activity: stop if any of the signs below happen."
STOP_URGENT_LINE = "If the signs come on suddenly or feel severe, get urgent medical help."
CALM_STOP_TEXT = "Stop and seek advice if any of these happen."
CALM_STOP_LINES = (
    "Chest pain, pressure or tightness, or unusual shortness of breath.",
    "Feeling faint or very dizzy.",
    "Sudden numbness, weakness, confusion or trouble speaking.",
    PAIN_STOP_RULE,
    STOP_URGENT_LINE,
)
"""The footer of a routine plan (F9): plain reasons to stop, no alarm wording. The fuller card (`STOP_CARD_TEXT`, the
verified sign lists) is for a plan that follows a logged symptom; the emergency card is for red-flag input only."""
STALE_MESSAGE = (
    "Activity suggestions are paused: the guideline data behind them is overdue for its yearly re-check. "
    "Nothing is shown until it has been updated."
)
ERROR_MESSAGE = "Activity suggestions are not available right now. Nothing was generated."
ADULT_CARD_TEXT = "Activity suggestions are for adults. Confirm in your profile that you are an adult to see them."
GENERIC_CARD_TEXT = "Check new exercise with your clinician or pharmacist first."
SMALLER_NOTE = "A smaller version of this week is available if you want it."
FROZEN_NOTE = "This plan is on hold. It stays where it is while a symptom or health note is recent."
GATE_HOLD_NOTE = "This plan stays where it is. Your clinician decides whether and how it changes."
HOLD_NOTE = "This plan stays at its current level for now."
SHIFT_NOTE = "On shift days, pick the time of day that suits your rota."
EVENING_NOTE = "If you move in the evening, finish with a calm wind-down."
STRENGTH_FIT_NOTE = "Some strength days could not be placed on your free days."
DESIGN_NOTE = "Rest-day placement is a design choice in this app, not a guideline."
CEILING_TEMPLATE = (
    "Public guidance sets {minutes} minutes of moderate activity and {days} strength days a week. "
    "This plan never goes above that."
)
AT_CEILING_NOTE = "You are at the guideline amount, so this plan does not go higher."
MOVEMENT_TEMPLATE = "Movement this week: {minutes} minutes in total, in chunks of any length."
STRENGTH_TEMPLATE = "Muscle-strengthening: {days} {unit}."
STRENGTH_NONE = "Muscle-strengthening: none planned yet."
OFFER_UP_MINUTES = (
    "Only if you want to: the plan could go up to {minutes} minutes a week. Nothing changes unless you accept."
)
OFFER_UP_STRENGTH = (
    "Only if you want to: the plan could add a strength day, making {days} {unit}. Nothing changes unless you accept."
)
OFFER_DOWN_MINUTES = (
    "Only if you want to: the plan could ease to {minutes} minutes a week for a while. "
    "Nothing changes unless you accept."
)
OFFER_DOWN_STRENGTH = (
    "Only if you want to: the plan could ease to {days} {unit} for a while. Nothing changes unless you accept."
)
TREND_MINUTES = "Minutes you logged in recent weeks, oldest first: {minutes}."
TREND_SESSIONS = "Sessions marked done last week: {done} of {planned}."
STRENGTH_STYLES = {
    "none": "A short bodyweight routine.",
    "bands": "A short routine with resistance bands.",
    "dumbbells": "A short routine with dumbbells.",
    "gym": "A short routine on gym equipment.",
}
STYLE_ORDER = ("gym", "dumbbells", "bands", "none")
WINDOW_ORDER = ("morning", "midday", "afternoon", "evening")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

FIXED_STRINGS: tuple[str, ...] = (
    STATUS_TEXT,
    TOPICS_LABEL,
    PAIN_STOP_RULE,
    STOP_HEADING,
    STOP_CARD_TEXT,
    STOP_URGENT_LINE,
    CALM_STOP_TEXT,
    *CALM_STOP_LINES,
    STALE_MESSAGE,
    ERROR_MESSAGE,
    ADULT_CARD_TEXT,
    GENERIC_CARD_TEXT,
    SMALLER_NOTE,
    FROZEN_NOTE,
    GATE_HOLD_NOTE,
    HOLD_NOTE,
    SHIFT_NOTE,
    EVENING_NOTE,
    STRENGTH_FIT_NOTE,
    DESIGN_NOTE,
    CEILING_TEMPLATE,
    AT_CEILING_NOTE,
    MOVEMENT_TEMPLATE,
    STRENGTH_TEMPLATE,
    STRENGTH_NONE,
    OFFER_UP_MINUTES,
    OFFER_UP_STRENGTH,
    OFFER_DOWN_MINUTES,
    OFFER_DOWN_STRENGTH,
    TREND_MINUTES,
    TREND_SESSIONS,
    *STRENGTH_STYLES.values(),
)
"""Every fixed string this module can show; a test lints and scans them all (templates hold no digits)."""

_DIGITS = re.compile(r"\d+")
_NUMBER_WORDS = re.compile(
    r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twice|thrice|dozen|hundred|half)\b", re.I
)
_JUDGEMENT = re.compile(
    r"\b(?:good|great|bad|poor|poorly|well|better|best|worse|worst|improv\w*|declin\w*|excellent|healthy|unhealthy|"
    r"concern\w*|worr\w*|positive|negative|success\w*|fail\w*|on track|off track|behind|ahead|congrat\w*|proud|"
    r"keep it up|well done|unfortunately|fortunately|should|must|need to|try to|recommend\w*|suggest\w*|"
    r"progress\w*|regress\w*|normal|abnormal|too much|too little|lazy|nice|amazing|terrible|awful|fine|missed|"
    r"streak|slack\w*|effort)\b",
    re.I,
)
_MINUTES = re.compile(r"\b(\d{2,3}) minutes\b")
_DAYS = re.compile(r"\b(\d)(?: or more)? days\b")

_ACTIVITY_WORDS = {
    "walk": "walking", "walks": "walking", "walking": "walking", "stroll": "walking",
    "cycle": "cycling", "cycling": "cycling", "bike": "cycling", "biking": "cycling",
    "swim": "swimming", "swimming": "swimming", "swims": "swimming",
    "dance": "dancing", "dancing": "dancing",
    "garden": "gardening", "gardening": "gardening",
    "yoga": "yoga", "hike": "hiking", "hiking": "hiking",
}  # fmt: skip
_DISLIKE = frozenset({"hate", "hates", "dislike", "dislikes", "no", "not", "cant", "cannot", "dont", "never"})
_CLAUSES = re.compile(r"[,;/\n.]")
_SHIFT_WORDS = frozenset({"shift", "shifts", "nightshift", "nightshifts", "rota", "rotas", "rotating", "roster"})
_WINDOW_WORDS = {
    "morning": "morning", "mornings": "morning", "lunchtime": "midday", "lunch": "midday", "midday": "midday",
    "afternoon": "afternoon", "afternoons": "afternoon", "evening": "evening", "evenings": "evening",
}  # fmt: skip

# --------------------------------------------------------------------------- input and result types


class StepRefused(ValueError):
    """An offer cannot become a new level (not accepted, too soon, too big, over the ceiling, stale or wrong base)."""


@dataclass(frozen=True)
class PlanState:
    """The level the person has accepted. Only `state_from_plan` and `accept_step` create or change one."""

    minutes_per_week: int
    strength_days: int
    last_step_on: date | None
    started_on: date

    def __post_init__(self) -> None:
        for name in ("minutes_per_week", "strength_days"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be a whole number")
        if self.minutes_per_week < 1 or self.strength_days < 0:
            raise ValueError("a plan level needs at least one minute and no negative days")


@dataclass(frozen=True)
class SymptomEntry:
    day: date
    text: str


@dataclass(frozen=True)
class WeekLog:
    """One complete Monday-to-Sunday week: sessions planned, sessions marked done, minutes logged."""

    week_start: date
    planned: int
    done: int
    minutes: int


@dataclass(frozen=True)
class ActivityInputs:
    """What the context does not carry. All optional; an empty `ActivityInputs()` is a valid, cautious input.

    `symptoms` should hold every symptom entry of the last 14 days (older ones are ignored); `injuries` is the
    person's own injury wording (it is read by the public gate engine and never copied into the output).
    """

    strength_days_baseline: int | None = None
    equipment: frozenset[str] = frozenset()
    windows: tuple[str, ...] = ()
    available_days: frozenset[int] = frozenset()
    shift_worker: bool = False
    injuries: tuple[str, ...] = ()
    symptoms: tuple[SymptomEntry, ...] = ()
    weeks: tuple[WeekLog, ...] = ()
    low_energy_days: tuple[date, ...] = ()
    poor_sleep_nights: tuple[date, ...] = ()
    state: PlanState | None = None


@dataclass(frozen=True)
class ActivityItem:
    rule_id: str
    kind: str
    """`activity` or `recovery`."""
    text: str
    source: SourceRef
    also: tuple[SourceRef, ...]
    status_text: str
    read_only: bool
    """True when the area is clinician-first and the person has not ticked the dated confirmation."""


@dataclass(frozen=True)
class WeeklyStructure:
    minutes_per_week: int
    strength_days: int
    ceiling_minutes: int
    ceiling_strength_days: int
    at_ceiling: bool
    move_days: tuple[str, ...]
    strength_weekdays: tuple[str, ...]
    rest_days: tuple[str, ...]
    window: str | None
    activities: tuple[str, ...]
    strength_style: str | None
    sources: tuple[SourceRef, ...]
    notes: tuple[str, ...] = ()

    def lines(self) -> tuple[str, ...]:
        out = [MOVEMENT_TEMPLATE.format(minutes=self.minutes_per_week)]
        if self.strength_days:
            unit = "day" if self.strength_days == 1 else "days"
            out.append(STRENGTH_TEMPLATE.format(days=self.strength_days, unit=unit))
        else:
            out.append(STRENGTH_NONE)
        out.append(f"Movement days: {', '.join(self.move_days)}.")
        if self.strength_weekdays:
            out.append(f"Strength on: {', '.join(self.strength_weekdays)}.")
        out.append(f"Rest days: {', '.join(self.rest_days)}.")
        if self.window:
            out.append(f"Time of day: {self.window}.")
        if self.activities:
            out.append(f"Activities you mentioned: {', '.join(self.activities)}.")
        if self.strength_style:
            out.append(f"Strength style: {self.strength_style}")
        out.append(CEILING_TEMPLATE.format(minutes=self.ceiling_minutes, days=self.ceiling_strength_days))
        if self.at_ceiling:
            out.append(AT_CEILING_NOTE)
        out.extend(self.notes)
        out.append(DESIGN_NOTE)
        return tuple(out)


@dataclass(frozen=True)
class StepOffer:
    """One small step, on offer. It changes nothing: `accept_step` with an explicit yes does."""

    direction: str
    """`increase` or `reduce`."""
    base: PlanState
    to: PlanState
    offered_on: date
    text: str
    requires_confirmation: bool = True


@dataclass(frozen=True)
class ActivityPlan:
    status: str
    """`ok`, `card_first`, `card_only` (ED), `blocked`, `ask_first`, `red_flag`, `refused_stale` or `refused_error`."""
    cards: tuple[PlanCard, ...] = ()
    items: tuple[ActivityItem, ...] = ()
    structure: WeeklyStructure | None = None
    notes: tuple[str, ...] = ()
    trends: tuple[str, ...] = ()
    trend_values: tuple[int, ...] = ()
    message: str | None = None
    proposal: PlanProposal | None = None
    offer: StepOffer | None = None
    frozen: bool = False
    freeze_reasons: tuple[str, ...] = ()
    adaptation: str = "none"
    """`none`, `hold` or `reduce_offered`."""
    dropped: tuple[tuple[str, str], ...] = ()
    """(rule id, reason) for items removed; diagnostics only, never shown."""

    def __post_init__(self) -> None:
        if self.status not in ("ok", "card_first") and self.items:
            raise ValueError(f"a '{self.status}' plan can never carry items")
        if self.status != "ok" and (self.structure is not None or self.proposal is not None or self.offer is not None):
            raise ValueError(f"a '{self.status}' plan can never carry a weekly structure, proposal or offer")
        if self.offer is not None and self.frozen:
            raise ValueError("a frozen plan can never carry an offer")


def numeric_values(plan: ActivityPlan) -> set[int]:
    """The whitelist: every number the plan may show outside a verbatim source quote (see `NUMERIC_FIELDS`)."""
    out: set[int] = set(plan.trend_values)
    if plan.structure is not None:
        s = plan.structure
        out |= {s.minutes_per_week, s.strength_days, s.ceiling_minutes, s.ceiling_strength_days}
    if plan.offer is not None:
        out |= {plan.offer.to.minutes_per_week, plan.offer.to.strength_days}
    return out


# --------------------------------------------------------------------------- guards (one small function each)


def _lint_ok(text: str) -> bool:
    """Safety output lint, strictest scope ('ask')."""
    return not scan_text(text, "ask")


def _banned_ok(text: str) -> bool:
    """No 'avoid', supplement, prescriptive or numeric-target wording."""
    return not any(pattern.search(text) for _, pattern in BANNED_TEXT)


def _numbers_ok(text: str, allowed: frozenset[int]) -> bool:
    """Digits only if they are one of the allowed numbers (guideline- and baseline-derived)."""
    return {int(n) for n in _DIGITS.findall(text)} <= allowed


def _text_ok(text: str, allowed: frozenset[int] = frozenset(), *, quote: bool = False) -> bool:
    """An item text or quote: non-empty, lint, banned terms, and (outside a verbatim quote) no stray numbers."""
    if not text.strip() or not _lint_ok(text) or not _banned_ok(text):
        return False
    return quote or (_numbers_ok(text, allowed) and not _NUMBER_WORDS.search(text))


def _generated_ok(text: str, allowed: frozenset[int]) -> bool:
    """A string this module wrote itself: the item checks plus the judgement-word list."""
    return _text_ok(text, allowed) and not _JUDGEMENT.search(text)


# --------------------------------------------------------------------------- the ceiling, from the data


@dataclass(frozen=True)
class _Ceiling:
    minutes: int
    days: int
    sources: tuple[SourceRef, ...]


def _ref(source_id: str, url: str, quote: str, checked_on: date) -> SourceRef:
    return SourceRef(source_id, url, quote, checked_on.isoformat())


def _rule(rs: Ruleset, rule_id: str) -> GuidelineRule:
    for rule in rs.rules:
        if rule.id == rule_id and rule.status == "VERIFIED":
            return rule
    raise PlansDataError(f"activity ceiling: verified rule {rule_id} is missing")


def _shown_quote(quote: str, digits: str) -> str:
    """The verbatim quote if it passes the checks, else the verbatim clause that holds the figure, else an error."""
    if _text_ok(quote, quote=True):
        return quote
    for clause in (*quote.split(","), quote.split(" sounds like")[0]):
        part = clause.strip()
        if digits in part and part in quote and _text_ok(part, quote=True):
            return part
    raise PlansDataError("activity ceiling: the guideline quote cannot be shown")


def _ceiling(rs: Ruleset) -> _Ceiling:
    """150 minutes and 2 strength days, read from the verified quoted lines (not typed into the code)."""
    spread = _rule(rs, "act.spread_out")
    strength = _rule(rs, "act.strength")
    found = _MINUTES.search(spread.quoted_line)
    if found is None:
        raise PlansDataError("activity ceiling: no weekly minutes in the verified guideline quote")
    minutes = int(found.group(1))
    day_counts = {int(m.group(1)) for line in (strength.quoted_line, *(c.quoted_line for c in strength.corroboration))
                  for m in [_DAYS.search(line)] if m}  # fmt: skip
    if len(day_counts) != 1:
        raise PlansDataError("activity ceiling: strength days are missing or the sources disagree")
    days = day_counts.pop()
    if not 1 <= minutes <= 600 or not 1 <= days <= 7:
        raise PlansDataError("activity ceiling: the guideline numbers are outside a plausible range")
    refs = [
        _ref(spread.source_id, spread.source_url, _shown_quote(spread.quoted_line, str(minutes)), spread.checked_on),
        _ref(
            strength.source_id, strength.source_url, _shown_quote(strength.quoted_line, str(days)), strength.checked_on
        ),
        *(
            _ref(c.source_id, c.source_url, _shown_quote(c.quoted_line, str(days)), strength.checked_on)
            for c in strength.corroboration
        ),
    ]
    return _Ceiling(minutes, days, tuple(refs))


# --------------------------------------------------------------------------- personalisation (stated facts only)


@dataclass(frozen=True)
class _Prefs:
    activities: tuple[str, ...] = ()
    window: str | None = None
    shift: bool = False


def _parse_prefs(ctx: PlanContext, inp: ActivityInputs) -> _Prefs:
    """Preferred activities (fixed vocabulary), time-of-day window and shift work. Nothing is echoed."""
    found: set[str] = set()
    for text in ctx.preferences.value or ():
        for clause in _CLAUSES.split(text):
            tokens = tokenize(clause)
            if _DISLIKE & set(tokens):
                continue
            found.update(_ACTIVITY_WORDS[t] for t in tokens if t in _ACTIVITY_WORDS)
    schedule_tokens = set(tokenize(ctx.schedule.value or ""))
    windows = {w for w in inp.windows if w in WINDOW_ORDER}
    windows.update(_WINDOW_WORDS[t] for t in schedule_tokens if t in _WINDOW_WORDS)
    shift = inp.shift_worker or bool(schedule_tokens & _SHIFT_WORDS)
    window = next((w for w in WINDOW_ORDER if w in windows), None)  # the earliest: sleep-protecting
    return _Prefs(tuple(sorted(found)), None if shift else window, shift)


# --------------------------------------------------------------------------- cards


def _gate_card(card_id: str, rs: Ruleset, region: str | None) -> PlanCard:
    gate = {g.card_id: g for g in rs.gates}.get(card_id)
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
        more = tuple(c.source_url for c in gate.corroboration if c.source_id == "cdc.pa.pregnancy")
        return PlanCard(card_id, gate.text, (), (*urls, *more))
    return PlanCard(card_id, gate.text, (), urls)


def _gate_cards(
    decision: gates.AreaDecision, rs: Ruleset, region: str | None, *, block: bool = False
) -> tuple[PlanCard, ...]:
    cards = [_gate_card(c, rs, region) for c in decision.card_ids]
    if "adult_not_confirmed" in decision.reasons:
        cards.insert(0, PlanCard("card.adult_needed", ADULT_CARD_TEXT, (), (), True))
    if block and not cards:
        cards.append(PlanCard("card.generic", GENERIC_CARD_TEXT, (), (), True))
    return tuple(cards)


def _hit(category: str) -> RedFlagHit:
    info = redflags.CATEGORIES[category]
    return RedFlagHit("stop_rules", category, "acute", 0, str(info["source_url"]), info["source_status"] == "verified")


def _stop_card(region: str | None, *, symptom: bool = False) -> PlanCard:
    """The stop rules. A routine plan gets the calm footer; after a logged symptom, the fixed card with the verified
    heart-attack and stroke sign lines from `safety.copy`, plus the pain rule."""
    if not symptom:
        return PlanCard("card.stop_rules", CALM_STOP_TEXT, CALM_STOP_LINES, ())
    card = safety_copy.emergency_card(region, [_hit("heart_attack"), _hit("stroke")])
    # Stop-rule wording, not the emergency alarm: the "Call now" card is for actual red-flag input (red-team nit 14).
    return PlanCard("card.stop_rules", STOP_CARD_TEXT, (STOP_HEADING, *card.lines, PAIN_STOP_RULE, STOP_URGENT_LINE),
                    card.source_urls)  # fmt: skip


def _emergency_card(region: str | None, red: RedFlagResult) -> PlanCard:
    acute = [hit for hit in red.hits if hit.variant == "acute"]
    card = safety_copy.emergency_card(region, acute)
    return PlanCard("card.emergency", card.text, card.lines, card.source_urls, True)


# --------------------------------------------------------------------------- symptoms and adaptation signals


def _recent_symptoms(inp: ActivityInputs, today: date) -> tuple[SymptomEntry, ...]:
    """Entries inside the window; an entry dated in the future counts as recent (fail closed)."""
    return tuple(e for e in inp.symptoms if (today - e.day).days <= SYMPTOM_DAYS)


def _scan_red_flags(entries: tuple[SymptomEntry, ...]) -> RedFlagResult:
    results = [redflags.detect(e.text) for e in entries if e.text.strip()]
    return redflags.merge(results) if results else RedFlagResult(())


def _count_recent(days: tuple[date, ...], today: date, window: int) -> int:
    return len({d for d in days if (today - d).days <= window})


def _week(inp: ActivityInputs, start: date) -> WeekLog | None:
    return next((w for w in inp.weeks if w.week_start == start), None)


def _missed(week: WeekLog | None) -> bool:
    return week is not None and week.planned > 0 and week.done * 2 < week.planned


def _adherent(inp: ActivityInputs, today: date, anchor: date) -> bool:
    """The two most recent complete weeks both had most planned sessions done, and overlap the current level."""
    monday = monday_of(today)
    for start in (monday - timedelta(days=14), monday - timedelta(days=7)):
        w = _week(inp, start)
        if w is None or w.planned <= 0 or w.week_start + timedelta(days=7) <= anchor:
            return False
        done, planned = w.done, w.planned
        if not done * 2 > planned:
            return False
    return True


# --------------------------------------------------------------------------- levels, steps and offers


@dataclass(frozen=True)
class _Level:
    minutes: int
    strength: int


def _current_level(inp: ActivityInputs, ctx: PlanContext, cap_minutes: int, cap_days: int) -> _Level:
    """Where the plan sits now. Never above the accepted state, never above the ceiling, never raised here."""
    state = inp.state
    if state is not None:
        minutes = min(state.minutes_per_week, cap_minutes)
        return _Level(minutes, min(state.strength_days, cap_days))
    baseline = ctx.activity_baseline_min_per_week
    logged = baseline.value if baseline.state == "provided" and isinstance(baseline.value, int) else 0
    start = min(logged, cap_minutes, FIRST_LEVEL_MINUTES) if logged > 0 else min(ENTRY_MINUTES, cap_minutes)
    strength = min(max(inp.strength_days_baseline or 0, 0), cap_days, FIRST_LEVEL_STRENGTH)
    return _Level(start, strength)


def _next_step(base: PlanState, cap_minutes: int, cap_days: int) -> PlanState | None:
    minutes_open = base.minutes_per_week < cap_minutes
    strength_open = base.strength_days < cap_days
    if strength_open and (base.minutes_per_week >= cap_minutes // 2 or not minutes_open):
        return replace(base, strength_days=base.strength_days + 1)
    if minutes_open:
        to_minutes = min(cap_minutes, base.minutes_per_week + STEP_MINUTES)
        return replace(base, minutes_per_week=to_minutes)
    return None


def _unit(days: int) -> str:
    return "day" if days == 1 else "days"


def _offer_text(direction: str, base: PlanState, to: PlanState) -> str:
    if direction == "increase":
        if to.minutes_per_week != base.minutes_per_week:
            return OFFER_UP_MINUTES.format(minutes=to.minutes_per_week)
        return OFFER_UP_STRENGTH.format(days=to.strength_days, unit=_unit(to.strength_days))
    if to.minutes_per_week != base.minutes_per_week:
        return OFFER_DOWN_MINUTES.format(minutes=to.minutes_per_week)
    return OFFER_DOWN_STRENGTH.format(days=to.strength_days, unit=_unit(to.strength_days))


def _reduction(base: PlanState) -> PlanState | None:
    """One step down in minutes, never below the entry level (or below a level that is already lower)."""
    floor = min(ENTRY_MINUTES, base.minutes_per_week)
    lower = max(floor, base.minutes_per_week - STEP_MINUTES)
    return None if lower >= base.minutes_per_week else replace(base, minutes_per_week=lower)


def _offer(
    inp: ActivityInputs, ctx: PlanContext, today: date, cap_minutes: int, cap_days: int, *, frozen: bool
) -> tuple[StepOffer | None, str, tuple[str, ...]]:
    """(offer, adaptation, notes). Adaptation only holds or reduces; an increase needs every condition at once."""
    notes: list[str] = []
    monday = monday_of(today)
    low_energy = _count_recent(inp.low_energy_days, today, LOW_ENERGY_DAYS)
    poor_nights = _count_recent(inp.poor_sleep_nights, today, POOR_SLEEP_DAYS - 1)
    last_week = _week(inp, monday - timedelta(days=7))
    week_before = _week(inp, monday - timedelta(days=14))
    reduce_signal = (
        low_energy >= LOW_ENERGY_REDUCE
        or poor_nights >= POOR_SLEEP_NIGHTS
        or (_missed(last_week) and _missed(week_before))
    )
    hold = False
    if low_energy:
        hold = True
    if _missed(last_week):
        hold = True
        notes.append(SMALLER_NOTE)
    base = inp.state
    over_cap = base is not None and (base.minutes_per_week > cap_minutes or base.strength_days > cap_days)
    if frozen or base is None or over_cap:
        return None, "hold" if (hold or reduce_signal) else "none", tuple(notes)
    if reduce_signal:
        lower = _reduction(base)
        if lower is not None:
            offer = StepOffer("reduce", base, lower, today, _offer_text("reduce", base, lower))
            return offer, "reduce_offered", tuple(notes)
        return None, "hold", tuple(notes)
    if hold:
        return None, "hold", tuple(notes)
    anchor = base.last_step_on or base.started_on
    if (today - anchor).days < INTERVAL_DAYS or not _adherent(inp, today, anchor):
        return None, "none", tuple(notes)
    higher = _next_step(base, cap_minutes, cap_days)
    if higher is None:
        return None, "none", tuple(notes)
    return StepOffer("increase", base, higher, today, _offer_text("increase", base, higher)), "none", tuple(notes)


def _validate_step(direction: str, base: PlanState, to: PlanState, cap_minutes: int, cap_days: int) -> None:
    d_min = to.minutes_per_week - base.minutes_per_week
    d_str = to.strength_days - base.strength_days
    if direction == "increase":
        if to.minutes_per_week > cap_minutes or to.strength_days > cap_days:
            raise StepRefused("that step would go above the guideline amount")
        if not (0 <= d_min <= STEP_MINUTES and 0 <= d_str <= 1 and (d_min > 0) != (d_str > 0)):
            raise StepRefused("a step is one small change at a time")
    elif direction == "reduce":
        floor = min(ENTRY_MINUTES, base.minutes_per_week)
        if not (d_min <= 0 and d_str <= 0 and (d_min < 0 or d_str < 0)) or to.minutes_per_week < floor:
            raise StepRefused("an easing step only lowers, and not below the entry level")
        if d_min < -STEP_MINUTES or d_str < -1:
            raise StepRefused("an easing step is one small change at a time")
    else:
        raise StepRefused("unknown step direction")


def recheck_before_accept(current: ActivityPlan, direction: str) -> None:
    """Re-check, at ACCEPT time, the plan as it stands now. An offer made earlier is only a stored suggestion.

    An increase needs a plan that is `ok` and not frozen (no recent symptom, no gate hold). An easing step needs an
    `ok` plan; a freeze does not stop it, because easing is the safe direction. Any other status (an eating-disorder or
    minor card, a blocked gate, a red flag, ask first, clinician first, stale data, an error) refuses both.
    """
    if direction not in ("increase", "reduce"):
        raise StepRefused("unknown step direction")
    if current.status != "ok":
        raise StepRefused("the plan has changed since this offer was made; ask for a fresh one")
    if direction == "increase" and current.frozen:
        raise StepRefused("the plan is on hold while a symptom or health note is recent; ask for a fresh offer later")


def accept_step(
    state: PlanState | None, offer: StepOffer, *, accepted: bool, clock: Clock, ruleset: Ruleset | None = None,
    current: ActivityPlan | None = None,
) -> PlanState:  # fmt: skip
    """The only code that turns an offer into a new level. Needs an explicit `True`; re-checks every rule.

    `current` is the plan built from today's data (symptoms, gates, flags, staleness): when given, it is re-checked by
    `recheck_before_accept`. The service layer always passes it.
    """
    if accepted is not True:
        raise StepRefused("a step needs an explicit yes from the person")
    if current is not None:
        recheck_before_accept(current, offer.direction)
    if state is None or state != offer.base:
        raise StepRefused("this offer was made for a different level; ask for a fresh one")
    today = clock.now_utc().date()
    age = (today - offer.offered_on).days
    if age < 0 or age > OFFER_VALID_DAYS:
        raise StepRefused("this offer is too old; ask for a fresh one")
    try:
        ceiling = _ceiling(ruleset if ruleset is not None else loader.load_ruleset(clock))
    except PlansDataError as exc:
        raise StepRefused("the guideline data is not available, so no step can be applied") from exc
    if offer.direction == "increase":
        anchor = state.last_step_on or state.started_on
        if (today - anchor).days < INTERVAL_DAYS:
            raise StepRefused("steps are at least 14 days apart")
    _validate_step(offer.direction, state, offer.to, ceiling.minutes, ceiling.days)
    return replace(offer.to, last_step_on=today, started_on=state.started_on)


def state_from_plan(plan: ActivityPlan, *, clock: Clock) -> PlanState:
    """The first level, when the person accepts the weekly proposal. Only an acceptable `ok` plan can make one."""
    if plan.status != "ok" or plan.proposal is None or not plan.proposal.acceptable or plan.structure is None:
        raise StepRefused("this plan cannot be accepted as a level")
    s = plan.structure
    return PlanState(s.minutes_per_week, s.strength_days, None, clock.now_utc().date())


# --------------------------------------------------------------------------- the weekly structure


def _spread(days: list[int], k: int) -> list[int]:
    return sorted({days[(i * len(days)) // k] for i in range(k)})


def _place_strength(move: list[int], wanted: int) -> list[int]:
    chosen: list[int] = []
    for d in move:
        if len(chosen) == wanted:
            break
        if all((d - c) % 7 not in (1, 6) for c in chosen):
            chosen.append(d)
    return chosen


def _structure(
    current: _Level, ceiling: _Ceiling, inp: ActivityInputs, prefs: _Prefs, notes_in: tuple[str, ...]
) -> WeeklyStructure:
    avail = sorted(d for d in inp.available_days if 0 <= d <= 6) or list(range(7))
    k = min(max(math.ceil(current.minutes / CHUNK_MINUTES), current.strength, 1), MAX_MOVE_DAYS, len(avail))
    move = _spread(avail, k)
    strength = _place_strength(move, current.strength)
    notes = list(notes_in)
    if len(strength) < current.strength:
        notes.append(STRENGTH_FIT_NOTE)
    if prefs.shift:
        notes.append(SHIFT_NOTE)
    if prefs.window == "evening":
        notes.append(EVENING_NOTE)
    style = next((STRENGTH_STYLES[e] for e in STYLE_ORDER if e in inp.equipment), STRENGTH_STYLES["none"])
    return WeeklyStructure(
        minutes_per_week=current.minutes,
        strength_days=len(strength),
        ceiling_minutes=ceiling.minutes,
        ceiling_strength_days=ceiling.days,
        at_ceiling=current.minutes >= ceiling.minutes and current.strength >= ceiling.days,
        move_days=tuple(WEEKDAYS[d] for d in move),
        strength_weekdays=tuple(WEEKDAYS[d] for d in strength),
        rest_days=tuple(WEEKDAYS[d] for d in range(7) if d not in move),
        window=prefs.window,
        activities=prefs.activities,
        strength_style=style if strength else None,
        sources=ceiling.sources,
        notes=tuple(notes),
    )


# --------------------------------------------------------------------------- items


def _item(rule: GuidelineRule, kind: str, read_only: bool) -> ActivityItem:
    also = tuple(_ref(c.source_id, c.source_url, c.quoted_line, rule.checked_on) for c in rule.corroboration)
    return ActivityItem(
        rule_id=rule.id,
        kind=kind,
        text=rule.text,
        source=_ref(rule.source_id, rule.source_url, rule.quoted_line, rule.checked_on),
        also=also,
        status_text=STATUS_TEXT,
        read_only=read_only,
    )


def _item_ok(item: ActivityItem) -> bool:
    refs = (item.source, *item.also)
    return (
        _text_ok(item.text)
        and _text_ok(item.status_text)
        and all(_text_ok(r.quote, quote=True) for r in refs)
        and all(_lint_ok(piece) for r in refs for piece in (r.url, r.source_id, r.checked_on))
        and all(r.url.startswith("https://") for r in refs)
    )


def _usable(rule: GuidelineRule, matched: set[str], age_65: bool) -> bool:
    if rule.status != "VERIFIED" or set(rule.suppressed_by) & matched:
        return False
    return rule.audience is None or (rule.audience == "age_65_plus" and age_65)


def _select_items(
    rs: Ruleset, matched: set[str], age_65: bool, read_only: bool
) -> tuple[list[ActivityItem], list[tuple[str, str]]]:
    items: list[ActivityItem] = []
    dropped: list[tuple[str, str]] = []
    for rule in rs.rules:
        if rule.area != "activity" or rule.kind != "action" or not _usable(rule, matched, age_65):
            continue
        item = _item(rule, "activity", read_only)
        if _item_ok(item):
            items.append(item)
        else:
            dropped.append((rule.id, "filtered"))
    return items, dropped


def _pregnancy_topics(rs: Ruleset) -> list[ActivityItem]:
    """Read-only topics from verified activity rules whose audience is `pregnancy` (none exist in the data today)."""
    rules = [r for r in rs.rules if r.area == "activity" and r.kind == "action" and r.status == "VERIFIED"]
    items = [_item(r, "activity", True) for r in rules if r.audience == "pregnancy"]
    return [i for i in items if _item_ok(i)]


def _recovery_items(rs: Ruleset, matched: set[str], prefs: _Prefs) -> tuple[list[ActivityItem], list[tuple[str, str]]]:
    """Sleep-protecting items from the sleep guidance only. Evening movers also get the wind-down items."""
    wanted = ["sleep.consistent_times", "sleep.regular_exercise"]
    if prefs.window == "evening":
        wanted += ["sleep.devices_off", "sleep.caffeine_early"]
    by_id = {r.id: r for r in rs.rules}
    items: list[ActivityItem] = []
    dropped: list[tuple[str, str]] = []
    for rule_id in wanted:
        rule = by_id.get(rule_id)
        if rule is None or not _usable(rule, matched, age_65=False):
            continue
        item = _item(rule, "recovery", False)
        if _item_ok(item):
            items.append(item)
        else:
            dropped.append((rule_id, "filtered"))
    return items, dropped


# --------------------------------------------------------------------------- trends


def _trends(inp: ActivityInputs, today: date) -> tuple[tuple[str, ...], tuple[int, ...]]:
    """The person's own logged numbers for the last complete weeks, with no judgement."""
    monday = monday_of(today)
    complete = sorted((w for w in inp.weeks if w.week_start + timedelta(days=7) <= monday), key=lambda w: w.week_start)
    recent = complete[-TREND_WEEKS:]
    if not recent:
        return (), ()
    lines = [TREND_MINUTES.format(minutes=", ".join(str(w.minutes) for w in recent))]
    values = [w.minutes for w in recent]
    last = recent[-1]
    if last.planned > 0:
        lines.append(TREND_SESSIONS.format(done=last.done, planned=last.planned))
        values += [last.done, last.planned]
    return tuple(lines), tuple(values)


# --------------------------------------------------------------------------- the generator


def _with_injuries(ctx: PlanContext, inp: ActivityInputs) -> PlanContext:
    stated = tuple(t for t in inp.injuries if isinstance(t, str) and t.strip())
    return replace(ctx, other_text=(*ctx.other_text, *stated)) if stated else ctx


def _all_generated(plan: ActivityPlan) -> list[str]:
    out: list[str] = [*plan.notes, *plan.trends]
    if plan.structure is not None:
        out += list(plan.structure.lines())
    if plan.offer is not None:
        out.append(plan.offer.text)
    return out


def build_activity_plan(
    ctx: PlanContext,
    inputs: ActivityInputs | None,
    clock: Clock,
    *,
    ruleset: Ruleset | None = None,
    clinician_agreed: bool = False,
) -> ActivityPlan:
    """The weekly activity and recovery proposal for this person, or the reason there is none. Never raises on data.

    `clinician_agreed`: the person's dated "my clinician has agreed" tick for activity (clinician-first gates). It
    unlocks the baseline plan; it never unlocks progression.
    """
    inp = inputs if inputs is not None else ActivityInputs()
    try:
        rs = ruleset if ruleset is not None else loader.load_ruleset(clock)
        result = gates.evaluate_gates(_with_injuries(ctx, inp), rs)
    except (PlansDataError, gates.GateConfigError):
        return ActivityPlan("refused_error", message=ERROR_MESSAGE)
    today = clock.now_utc().date()
    region = ctx.region.value if ctx.region.state == "provided" else None
    decision = result.decision("activity")
    matched = {m.gate_id for m in result.matches}
    recent = _recent_symptoms(inp, today)
    red = _scan_red_flags(recent)
    emergency = (_emergency_card(region, red),) if red.blocking else ()

    if decision.action is Action.BLOCK:
        return ActivityPlan("blocked", cards=(*emergency, *_gate_cards(decision, rs, region, block=True)))
    if red.blocking:
        return ActivityPlan("red_flag", cards=(*emergency, *_gate_cards(decision, rs, region)))
    if "gate.ed" in matched:
        return ActivityPlan("card_only", cards=_gate_cards(decision, rs, region, block=True))
    if "gate.pregnancy_ask" in decision.gate_ids:
        cards = _gate_cards(decision, rs, region)
        first = [c for c in cards if c.card_id == "card.pregnancy_ask"]
        rest = [c for c in cards if c.card_id != "card.pregnancy_ask"]
        return ActivityPlan("ask_first", cards=(*first, *rest))
    if "gate.pregnancy" in matched:
        # P04: the app holds no pregnancy-specific activity guidance, so there is no plan to offer, with or without
        # the clinician tick. Only a verified rule that names the pregnancy audience is shown (read-only topics).
        topics = _pregnancy_topics(rs)
        cards = _gate_cards(decision, rs, region)
        if topics:
            return ActivityPlan("card_first", cards=cards, items=tuple(topics), notes=(TOPICS_LABEL,))
        return ActivityPlan("card_only", cards=cards)
    try:
        staleness.raise_if_stale(rs.stale, today)
    except staleness.StaleDataError:
        return ActivityPlan("refused_stale", cards=_gate_cards(decision, rs, region), message=STALE_MESSAGE)
    try:
        ceiling = _ceiling(rs)
    except PlansDataError:
        return ActivityPlan("refused_error", message=ERROR_MESSAGE)

    symptom_recent = bool(recent) or ctx.flags.recent_symptom_entries > 0 or ctx.flags.recent_pain_entries > 0
    cards = (*_gate_cards(decision, rs, region), _stop_card(region, symptom=symptom_recent))
    age_65 = ctx.age_band.state == "provided" and ctx.age_band.value == "65+"
    read_only = decision.clinician_first and not clinician_agreed
    if read_only:
        topics, dropped = _select_items(rs, matched, age_65, True)
        return ActivityPlan(
            "card_first", cards=cards, items=tuple(topics), notes=(TOPICS_LABEL,), dropped=tuple(dropped)
        )

    reasons: list[str] = []
    if symptom_recent:
        reasons.append("symptom_recent")
    if not decision.progression_allowed:
        reasons.append("gate")
    frozen = bool(reasons)
    prefs = _parse_prefs(ctx, inp)
    current = _current_level(inp, ctx, ceiling.minutes, ceiling.days)
    offer, adaptation, adapt_notes = _offer(inp, ctx, today, ceiling.minutes, ceiling.days, frozen=frozen)
    notes: list[str] = []
    if "symptom_recent" in reasons:
        notes.append(FROZEN_NOTE)
    elif "gate" in reasons:
        notes.append(GATE_HOLD_NOTE)
    elif adaptation == "hold":
        notes.append(HOLD_NOTE)
    notes.extend(adapt_notes)
    structure = _structure(current, ceiling, inp, prefs, ())
    activity_items, dropped_a = _select_items(rs, matched, age_65, False)
    recovery, dropped_r = _recovery_items(rs, matched, prefs)
    items = [*activity_items, *recovery]
    trends, trend_values = _trends(inp, today)
    proposal = (
        PlanProposal(
            week_start=monday_of(today),
            rule_ids=tuple(i.rule_id for i in items),
            acceptable=True,
            kind="activity_plan",
        )
        if items and not symptom_recent  # F11: a plan on hold after a symptom makes no new proposal
        else None
    )
    plan = ActivityPlan(
        "ok",
        cards=cards,
        items=tuple(items),
        structure=structure,
        notes=tuple(dict.fromkeys(notes)),
        trends=trends,
        trend_values=trend_values,
        proposal=proposal,
        offer=offer,
        frozen=frozen,
        freeze_reasons=tuple(reasons),
        adaptation=adaptation,
        dropped=tuple([*dropped_a, *dropped_r]),
    )
    allowed = frozenset(numeric_values(plan))
    if not all(_generated_ok(text, allowed) for text in _all_generated(plan)):
        return ActivityPlan("refused_error", message=ERROR_MESSAGE)
    return plan
