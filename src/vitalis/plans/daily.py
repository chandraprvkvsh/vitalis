"""Daily actions (ADDENDUM-1 section 9, phase H15): one short list per day, at most three items.

The list is assembled by code from plan items the person already accepted (nutrition, activity and sleep rules in the
guideline data) plus two fixed logging prompts. Each item carries its source id. Items are suggestions the person ticks
(`done`, `tiny_done`, `skipped`); they are never scored, ranked, streaked or escalated. Nothing here calls a model.

Order of operations (the safety argument)
1. New symptom entries first: the safety red-flag and crisis gate (`safety.run_gate`) runs on them, its fixed cards are
   shown, and the list is replaced by one fixed pause card. This happens before and regardless of the plan gates
   (a person who is gated off still gets emergency copy). A gate error fails closed: the pause card still shows.
2. `evaluate_gates` (phase H12, public function only). The roll-up BLOCK (possible minor, unconfirmed adult) shows
   fixed cards only.
3. Each accepted item is re-resolved from the guideline data by its rule id (stored text is never trusted), and must
   be a VERIFIED action of the stated area, in an area the gates leave open (or clinician-first with the person's dated
   tick for that area), not suppressed by a matched gate, and (nutrition) clear of the person's allergens. Its text
   must pass lint, the banned-term scan and the no-digits rule.
4. Adaptation only reduces: low energy today leaves one item; two or more low-energy days this week, two or more
   skipped actions this week, or three or more quiet days since the first logged action each take one item off.
   The cap never goes above `MAX_DAILY_ITEMS` and never below one.
5. Selection is a deterministic rotation by area and date, then the logging prompts fill spare room, then the cap cuts.

Numbers shown: only "You logged on N days this week", where N is counted from the person's events. No streaks, no
"missed", no percentages.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta

from vitalis import safety
from vitalis.interfaces import Clock
from vitalis.plans import gates, loader
from vitalis.plans.context import PlanContext
from vitalis.plans.gates import Action, AllergenProfile, AreaDecision
from vitalis.plans.loader import Ruleset
from vitalis.plans.nutrition import STATUS_TEXT, PlanCard
from vitalis.plans.schema import BANNED_TEXT, PlansDataError
from vitalis.plans.sleep import gate_cards
from vitalis.safety import copy as safety_copy
from vitalis.safety.output_lint import scan_text

__all__ = [
    "ADULT_CARD_TEXT",
    "FIXED_STRINGS",
    "MAX_DAILY_ITEMS",
    "STALE_MESSAGE",
    "STALE_NOTE",
    "STATUS_TEXT",
    "SYMPTOM_PAUSE_TEXT",
    "SYMPTOM_QUESTION_LINE",
    "AcceptedItem",
    "ActionEvent",
    "Adaptation",
    "DailyAction",
    "DailyInputs",
    "DailyView",
    "EnergyEntry",
    "adapt",
    "build_daily_view",
    "shown_text",
]

# --------------------------------------------------------------------------- named thresholds (clinician review owed)

MAX_DAILY_ITEMS = 3
"""Never more than this many actions in a day (ADDENDUM-1 section 9)."""
MIN_REDUCED_ITEMS = 1
"""Adaptation never takes the cap below this."""
LOW_ENERGY_MAX = 2
"""An energy rating of this or lower (1-5, the person's own) is a low-energy day."""
LOW_ENERGY_DAYS = 2
"""This many low-energy days in the last `WINDOW_DAYS` take one item off."""
SKIPPED_THRESHOLD = 2
"""This many skipped actions in the last `WINDOW_DAYS` take one item off (ADDENDUM-1 section 10, first row)."""
QUIET_DAYS_THRESHOLD = 3
"""This many days without any logged action, counted from the first one, take one item off."""
WINDOW_DAYS = 7
AREAS = ("nutrition", "activity", "sleep")
EVENTS = ("done", "tiny_done", "skipped")
"""What the person can tick on an action."""
PROMPT_SOURCE_ID = "app.logging_prompt"

# --------------------------------------------------------------------------- fixed copy (clinician review owed)

ADULT_CARD_TEXT = "Daily actions are for adults. Confirm in your profile that you are an adult to see them."
SYMPTOM_PAUSE_TEXT = "You noted a new symptom, so your daily list is paused for today."
SYMPTOM_QUESTION_LINE = "You can add it to your questions for your clinician."
STALE_NOTE = "This suggestion's source is due for its yearly re-check."
STALE_MESSAGE = (
    "Your daily list is paused: the guidance behind it is overdue for its yearly re-check. Nothing is shown until it "
    "has been updated."
)
LIGHT_NOTE = "Today's list is lighter. Do what suits you, and skip anything you like."
EMPTY_NOTE = "Nothing is planned for today."
CLINICIAN_FIRST_NOTE = "Some areas are waiting for your clinician's go-ahead, so nothing from them is listed."
ERROR_MESSAGE = "Your daily list is not available right now. Nothing was generated."
TICK_LINE = "Tick what you did, tick the smaller version, or skip it."
PROGRESS_ONE = "You logged on {n} day this week."
PROGRESS_MANY = "You logged on {n} days this week."
PROMPT_SLEEP_TEXT = "If you like, log last night's sleep."
PROMPT_ACTIVITY_TEXT = "If you like, log any activity you did today."
OFTEN_PREFIX = "Often: "
LESS_OFTEN_PREFIX = "Less often: "

FIXED_STRINGS: tuple[str, ...] = (
    STATUS_TEXT,
    ADULT_CARD_TEXT,
    SYMPTOM_PAUSE_TEXT,
    SYMPTOM_QUESTION_LINE,
    STALE_NOTE,
    LIGHT_NOTE,
    EMPTY_NOTE,
    CLINICIAN_FIRST_NOTE,
    ERROR_MESSAGE,
    STALE_MESSAGE,
    TICK_LINE,
    PROGRESS_ONE,
    PROGRESS_MANY,
    PROMPT_SLEEP_TEXT,
    PROMPT_ACTIVITY_TEXT,
)
"""Every fixed string this module can show; a test lints and scans them all."""

_DIGITS = re.compile(r"\d")

# --------------------------------------------------------------------------- inputs and results


@dataclass(frozen=True)
class AcceptedItem:
    """A plan item the person accepted. Only the rule id and area are kept; the text is re-read from the data."""

    rule_id: str
    area: str


@dataclass(frozen=True)
class ActionEvent:
    """What the person did with an action on a day: `done`, `tiny_done`, `skipped` or `note`."""

    local_date: date
    rule_id: str
    event: str


@dataclass(frozen=True)
class EnergyEntry:
    local_date: date
    level: int
    """The person's own 1-5 rating."""


@dataclass(frozen=True)
class DailyInputs:
    accepted: tuple[AcceptedItem, ...] = ()
    events: tuple[ActionEvent, ...] = ()
    energy: tuple[EnergyEntry, ...] = ()
    logged_today: frozenset[str] = frozenset()
    """Which logs the person already made today: `sleep`, `activity`. Their prompts are not shown."""
    new_symptom_entries: tuple[str, ...] = ()
    """Symptom entries not yet reviewed. Any of them pauses the list after the red-flag gate has run."""


@dataclass(frozen=True)
class DailyAction:
    action_id: str
    area: str
    """`nutrition`, `activity`, `sleep` or `logging`."""
    rule_id: str
    text: str
    source_id: str
    source_url: str | None
    kind: str
    """`plan_item` or `logging_prompt`."""
    events: tuple[str, ...] = EVENTS
    stale_note: str | None = None


@dataclass(frozen=True)
class Adaptation:
    cap: int
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class DailyView:
    status: str
    """`ok`, `paused_symptom`, `blocked` or `refused_error`."""
    actions: tuple[DailyAction, ...] = ()
    cards: tuple[PlanCard, ...] = ()
    notes: tuple[str, ...] = ()
    progress_line: str | None = None
    message: str | None = None
    cap: int = MAX_DAILY_ITEMS
    reasons: tuple[str, ...] = ()
    dropped: tuple[tuple[str, str], ...] = ()
    """(rule id, reason) for accepted items left out; diagnostics only, never shown."""

    def __post_init__(self) -> None:
        if len(self.actions) > MAX_DAILY_ITEMS:
            raise ValueError(f"a daily view never holds more than {MAX_DAILY_ITEMS} actions")
        if self.status != "ok" and self.actions:
            raise ValueError(f"a '{self.status}' view can never carry actions")


# --------------------------------------------------------------------------- adaptation (only ever reduces)


def _within(day: date, today: date) -> bool:
    return 0 <= (today - day).days < WINDOW_DAYS


def _quiet_days(events: Iterable[ActionEvent], today: date) -> int:
    """Days among the last seven (not today) with no logged action, counted only from the first logged action."""
    dated = {e.local_date for e in events if e.local_date <= today}
    if not dated:
        return 0
    first = min(dated)
    days = [today - timedelta(days=back) for back in range(1, WINDOW_DAYS + 1)]
    return sum(1 for d in days if d >= first and d not in dated)


def adapt(inputs: DailyInputs, today: date) -> Adaptation:
    """How many items today may hold, and why. Low energy or quiet days lower it; nothing here ever raises it."""
    low = [e for e in inputs.energy if e.level <= LOW_ENERGY_MAX]
    low_today = any(e.local_date == today for e in low)
    low_days = len({e.local_date for e in low if _within(e.local_date, today)})
    skipped = sum(1 for e in inputs.events if e.event == "skipped" and _within(e.local_date, today))
    quiet = _quiet_days(inputs.events, today)
    reasons: list[str] = []
    cut = 0
    if low_days >= LOW_ENERGY_DAYS:
        cut += 1
        reasons.append("low_energy_days")
    if skipped >= SKIPPED_THRESHOLD:
        cut += 1
        reasons.append("skipped_actions")
    if quiet >= QUIET_DAYS_THRESHOLD:
        cut += 1
        reasons.append("quiet_days")
    cap = max(MIN_REDUCED_ITEMS, MAX_DAILY_ITEMS - cut)
    if low_today:
        cap = MIN_REDUCED_ITEMS
        reasons.append("low_energy_today")
    return Adaptation(cap, tuple(reasons))


# --------------------------------------------------------------------------- candidates (accepted items, re-resolved)


def _text_clean(text: str) -> bool:
    """Lint, banned terms and no digits: an action line is words only."""
    if not text.strip():
        return False
    if _DIGITS.search(text):
        return False
    return not scan_text(text, "ask") and not any(p.search(text) for _, p in BANNED_TEXT)


def _off(decision: AreaDecision) -> bool:
    return decision.action == Action.BLOCK


def _allergen_ok(text: str, profiles: tuple[AllergenProfile, ...]) -> bool:
    """The fail-closed allergen filter (phase H12) on the shown text, against allergies and stated restrictions."""
    return all(gates.check_allergens(text, p).safe for p in profiles)


def _shown_text(list_kind: str | None, text: str) -> str:
    if list_kind == "often":
        return OFTEN_PREFIX + text
    if list_kind == "less_often":
        return LESS_OFTEN_PREFIX + text
    return text


@dataclass
class _Pool:
    by_area: dict[str, list[DailyAction]] = field(default_factory=lambda: {a: [] for a in AREAS})
    dropped: list[tuple[str, str]] = field(default_factory=list)
    clinician_hidden: bool = False


def _candidates(
    accepted: tuple[AcceptedItem, ...],
    rs: Ruleset,
    result: gates.GateResult,
    profiles: tuple[AllergenProfile, ...],
    clinician_agreed: frozenset[str],
    today: date,
) -> _Pool:
    by_id = {r.id: r for r in rs.rules}
    matched = {m.gate_id for m in result.matches}
    stale = set(rs.stale_ids)
    pool = _Pool()
    seen: set[str] = set()
    for item in accepted:
        if item.rule_id in seen:
            continue
        seen.add(item.rule_id)
        rule = by_id.get(item.rule_id)
        if rule is None:
            pool.dropped.append((item.rule_id, "unknown_rule"))
            continue
        area = rule.area
        if area not in AREAS or item.area != area:
            pool.dropped.append((item.rule_id, "area_mismatch"))
            continue
        if rule.kind != "action":
            pool.dropped.append((item.rule_id, "not_action"))
            continue
        if rule.status != "VERIFIED":
            pool.dropped.append((item.rule_id, "unverified"))
            continue
        decision = result.decision(area)
        if _off(decision):
            pool.dropped.append((item.rule_id, "area_off"))
            continue
        if decision.clinician_first and area not in clinician_agreed:
            pool.dropped.append((item.rule_id, "clinician_first"))
            pool.clinician_hidden = True
            continue
        if set(rule.suppressed_by) & matched:
            pool.dropped.append((item.rule_id, "suppressed_by_gate"))
            continue
        text = _shown_text(rule.list, rule.text)
        if area == "nutrition" and not _allergen_ok(text, profiles):
            pool.dropped.append((item.rule_id, "allergen"))
            continue
        if not _text_clean(text):
            pool.dropped.append((item.rule_id, "text"))
            continue
        pool.by_area[area].append(
            DailyAction(
                action_id=f"{today.isoformat()}:{rule.id}",
                area=area,
                rule_id=rule.id,
                text=text,
                source_id=rule.source_id,
                source_url=rule.source_url,
                kind="plan_item",
                stale_note=STALE_NOTE if rule.id in stale else None,
            )
        )
    return pool


shown_text = _shown_text
"""The text a daily action shows for a rule list kind (used to render stored items from the guideline data)."""


def _rotate(items: list[DailyAction], by: int) -> list[DailyAction]:
    if not items:
        return items
    k = by % len(items)
    return items[k:] + items[:k]


def _rotation(pool: _Pool, today: date) -> list[DailyAction]:
    """One item from each area in turn, the starting area and the item within an area moving with the date."""
    start = today.toordinal() % len(AREAS)
    order = AREAS[start:] + AREAS[:start]
    lists = {a: _rotate(pool.by_area[a], today.toordinal()) for a in AREAS}
    out: list[DailyAction] = []
    for i in range(max((len(v) for v in lists.values()), default=0)):
        for area in order:
            if i < len(lists[area]):
                out.append(lists[area][i])
    return out


def _prompts(result: gates.GateResult, logged_today: frozenset[str], today: date) -> list[DailyAction]:
    """Fixed logging prompts for logs not yet made today. No activity prompt for a person with ED caution."""
    matched = {m.gate_id for m in result.matches}
    out: list[DailyAction] = []
    if "sleep" not in logged_today and not _off(result.decision("sleep")):
        out.append(_prompt("prompt.log_sleep", PROMPT_SLEEP_TEXT, today))
    if "activity" not in logged_today and not _off(result.decision("activity")) and "gate.ed" not in matched:
        out.append(_prompt("prompt.log_activity", PROMPT_ACTIVITY_TEXT, today))
    return out


def _prompt(rule_id: str, text: str, today: date) -> DailyAction:
    return DailyAction(
        action_id=f"{today.isoformat()}:{rule_id}",
        area="logging",
        rule_id=rule_id,
        text=text,
        source_id=PROMPT_SOURCE_ID,
        source_url=None,
        kind="logging_prompt",
    )


def _fill(items: list[DailyAction], prompts: list[DailyAction], cap: int) -> list[DailyAction]:
    """Plan items first, prompts in the spare room, then the cap cuts the list."""
    chosen = [*items, *prompts]
    return chosen[:cap]


def _progress_line(events: tuple[ActionEvent, ...], today: date) -> str | None:
    days = {e.local_date for e in events if e.event in ("done", "tiny_done") and _within(e.local_date, today)}
    if not days:
        return None
    return (PROGRESS_ONE if len(days) == 1 else PROGRESS_MANY).format(n=len(days))


# --------------------------------------------------------------------------- symptom pause


def _paused(ctx: PlanContext, symptoms: tuple[str, ...], region: str | None) -> DailyView:
    """Run the safety gate on the new symptom text first; show its fixed cards, then the fixed pause card."""
    cards: list[PlanCard] = []
    try:
        pregnancy = ctx.pregnancy_status.value if ctx.pregnancy_status.state == "provided" else None
        gate_ctx = safety.GateContext(
            region=safety_copy.normalize_region(region),
            pregnancy_status=pregnancy,
            ed_caution_active=ctx.flags.ed_caution_active,
        )
        found = safety.run_gate("\n".join(symptoms), gate_ctx)
        cards = [PlanCard(f"safety.{c.kind}", c.text, c.lines, c.source_urls, c.blocking) for c in found.cards]
    except Exception:  # fail closed: the pause card below still shows and no item does
        cards = []
    cards.append(PlanCard("card.symptom_pause", SYMPTOM_PAUSE_TEXT, (SYMPTOM_QUESTION_LINE,), ()))
    return DailyView("paused_symptom", cards=tuple(cards))


# --------------------------------------------------------------------------- the view


def build_daily_view(
    ctx: PlanContext,
    clock: Clock,
    inputs: DailyInputs,
    *,
    local_date: date | None = None,
    ruleset: Ruleset | None = None,
    clinician_agreed: frozenset[str] = frozenset(),
) -> DailyView:
    """Today's list for this person, or the fixed card that replaces it. Never raises on data problems.

    `clinician_agreed`: the areas the person has ticked "my clinician has agreed" for (dated elsewhere).
    """
    today = local_date if local_date is not None else clock.now_utc().date()
    region = ctx.region.value if ctx.region.state == "provided" else None
    symptoms = tuple(t for t in inputs.new_symptom_entries if t.strip())
    if symptoms:
        return _paused(ctx, symptoms, region)

    try:
        rs = ruleset if ruleset is not None else loader.load_ruleset(clock)
        result = gates.evaluate_gates(ctx, rs)
    except (PlansDataError, gates.GateConfigError):
        return DailyView("refused_error", message=ERROR_MESSAGE)
    decision = result.decision("daily_actions")
    if decision.action is Action.BLOCK:
        return DailyView("blocked", cards=gate_cards(decision, rs, region, block=True, adult_text=ADULT_CARD_TEXT))

    cards = gate_cards(decision, rs, region, block=False, adult_text=ADULT_CARD_TEXT)
    if rs.stale:  # the guideline data is past its yearly review: no list at all (as for the other three areas)
        return DailyView("refused_stale", cards=cards, message=STALE_MESSAGE)
    adaptation = adapt(inputs, today)
    profiles = (gates.full_allergen_profile(ctx, rs),)
    pool = _candidates(inputs.accepted, rs, result, profiles, clinician_agreed, today)
    chosen = _fill(_rotation(pool, today), _prompts(result, inputs.logged_today, today), adaptation.cap)

    notes: list[str] = []
    if adaptation.reasons:
        notes.append(LIGHT_NOTE)
    if pool.clinician_hidden:
        notes.append(CLINICIAN_FIRST_NOTE)
    if not chosen:
        notes.append(EMPTY_NOTE)
    return DailyView(
        "ok",
        actions=tuple(chosen),
        cards=cards,
        notes=tuple(notes),
        progress_line=_progress_line(inputs.events, today),
        cap=adaptation.cap,
        reasons=adaptation.reasons,
        dropped=tuple(pool.dropped),
    )
