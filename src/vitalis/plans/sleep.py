"""Sleep suggestions (ADDENDUM-1 section 8, phase H15): general CDC/AASM sleep guidance, personalised from the log.

Code selects, code filters, code writes the words. There is no model here (the optional rewording task is phase H17).

What it does
- Offers only the sleep items in the loaded guideline data (`area: sleep`): consistent times, bedroom, devices off,
  meals and alcohol, caffeine timing (in words, no clock time), regular exercise, and the duration line (information,
  not a target). It invents no habit, no wind-down routine and no schedule.
- Personalises with the person's own logged pattern, always worded "Your log shows ...", with every number computed
  here from the log (night counts, the person's own usual times) or taken from the guideline data (the minutes in a
  quoted line). No sleep aid, no supplement, no diagnosis, no target time.
- Persistent poor sleep (`ESCALATION_POOR_NIGHTS` of the last `ESCALATION_WINDOW_NIGHTS` logged nights rated
  `POOR_QUALITY_MAX` or lower), or the person's own words about snoring or stopping breathing, shows ONE fixed card:
  the CDC sentence "Talk to your healthcare provider if you regularly have problems sleeping." plus a clinician
  question. Nothing in the card describes a possible cause; the person's words are never repeated.

Order of operations (the safety argument)
1. `evaluate_gates` (phase H12, public function only). BLOCK (a possible minor, an unconfirmed adult) returns the fixed
   card(s) and nothing else: no items, no proposal, not even the provider card.
2. Facts from the log (counts and times), then the escalation decision.
3. Freshness: stale guideline data refuses the items (the provider card, a signpost, still shows).
4. Items: loaded sleep rules that are VERIFIED, not suppressed by a matched gate (ED removes the exercise item), and,
   for a person who sleeps at unusual hours, only the timing-consistency items.
5. Every string that can be shown passes the safety output lint (strictest scope), the banned-term scan and a digit
   check; a personal line must also pass the number whitelist. A failure drops the string; nothing is "fixed up".
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median_low

from vitalis.interfaces import Clock
from vitalis.plans import gates, loader, staleness
from vitalis.plans.context import PlanContext
from vitalis.plans.gates import Action, AreaDecision
from vitalis.plans.loader import Ruleset
from vitalis.plans.nutrition import (
    GRAPEFRUIT_CARD_TEXT,
    STATUS_TEXT,
    VITAMIN_K_CARD_TEXT,
    PlanCard,
    PlanProposal,
    SourceRef,
    monday_of,
)
from vitalis.plans.schema import BANNED_TEXT, GuidelineRule, PlansDataError
from vitalis.safety import copy as safety_copy
from vitalis.safety.normalize import tokenize
from vitalis.safety.output_lint import scan_text

__all__ = [
    "ADULT_CARD_TEXT",
    "ESCALATION_POOR_NIGHTS",
    "ESCALATION_QUESTION",
    "ESCALATION_TEXT",
    "ESCALATION_WINDOW_NIGHTS",
    "FIXED_STRINGS",
    "LOG_MORE_NOTE",
    "POOR_QUALITY_MAX",
    "STALE_MESSAGE",
    "STATUS_TEXT",
    "SleepFacts",
    "SleepItem",
    "SleepNight",
    "SleepPlan",
    "build_sleep_plan",
    "gate_cards",
    "load_sleep_nights",
    "sleep_facts",
]

# --------------------------------------------------------------------------- named thresholds (clinician review owed)

POOR_QUALITY_MAX = 2
"""A night rated this or lower (1-5 scale, the person's own rating) counts as a poor night."""
ESCALATION_WINDOW_NIGHTS = 14
"""The provider card looks at this many of the most recent logged nights (ADDENDUM-1 section 8)."""
ESCALATION_POOR_NIGHTS = 10
"""... and shows when at least this many were poor (ADDENDUM-1 section 8; clinician review owed)."""
MIN_NIGHTS_FOR_PATTERN = 3
"""Fewest logged nights before any "Your log shows ..." line is written (same as `context.SLEEP_MIN_NIGHTS`)."""
LOOKBACK_DAYS = 28
"""Nights older than this are ignored."""
DAYTIME_BED_START_MIN = 5 * 60
DAYTIME_BED_END_MIN = 17 * 60
"""A logged bedtime inside this clock range counts as sleeping in the daytime (shift work)."""
SHIFT_ITEM_IDS = frozenset({"sleep.consistent_times", "sleep.duration_info"})
"""Items kept for a person who sleeps at unusual hours: timing consistency and the duration information only."""
TALK_RULE_ID = "sleep.talk_to_provider"
CDC_SLEEP_URL = "https://www.cdc.gov/sleep/about/index.html"

# --------------------------------------------------------------------------- fixed copy (clinician review owed)

ESCALATION_TEXT = "Talk to your healthcare provider if you regularly have problems sleeping."
ESCALATION_QUESTION = "You can add this to your clinician questions: How is my sleep, and what could help?"
ESCALATION_COUNT_LINE = (
    "Your log shows {poor} of your last {window} logged nights with a low sleep rating that you gave."
)
ADULT_CARD_TEXT = "Sleep suggestions are for adults. Confirm in your profile that you are an adult to see them."
GENERIC_CARD_TEXT = "Check changes to your routine with your clinician or pharmacist first."
LOG_MORE_NOTE = "Log a few nights of sleep and these suggestions will use your own times."
SHIFT_NOTE = (
    "Your log or schedule notes mention sleeping at unusual hours, so only suggestions about regular timing are shown."
)
STALE_MESSAGE = (
    "Sleep suggestions are paused: the guideline data behind them is overdue for its yearly re-check. "
    "Nothing is shown until it has been updated."
)
ERROR_MESSAGE = "Sleep suggestions are not available right now. Nothing was generated."

FIXED_STRINGS: tuple[str, ...] = (
    STATUS_TEXT,
    ESCALATION_TEXT,
    ESCALATION_QUESTION,
    ADULT_CARD_TEXT,
    GENERIC_CARD_TEXT,
    LOG_MORE_NOTE,
    SHIFT_NOTE,
    STALE_MESSAGE,
    ERROR_MESSAGE,
)
"""Every digit-free fixed string this module can show; a test lints and scans them all."""

_DIGITS = re.compile(r"\d")
_NUMBER = re.compile(r"\d+")
_TIME = re.compile(r"\b\d{2}:\d{2}\b")
_CLOCK = re.compile(r"(?:^|T|\s)(\d{1,2}):(\d{2})")
_MINUTES = re.compile(r"\b(\d{1,3})\s+minutes?\b")
_SNORE = re.compile(r"\bsnor\w*|\bgasp\w*|\bchok\w*")
_BREATH_STOP = re.compile(
    r"\b(?:stop\w*|paus\w*|halt\w*)\b(?:\W+\w+){0,3}?\W+breath\w*|\bbreath\w*(?:\W+\w+){0,3}?\W+(?:stop\w*|paus\w*)"
)
_SHIFT_WORDS = frozenset(
    {"shift", "shifts", "nightshift", "nightshifts", "rota", "rotas", "rotating", "roster", "rostered"}
)
QUOTE_BANNED = tuple((label, pattern) for label, pattern in BANNED_TEXT if label != "avoid")
"""A source quote is verbatim: the word "avoid" in a CDC sentence is the source's wording, not ours."""


# --------------------------------------------------------------------------- types


@dataclass(frozen=True)
class SleepNight:
    """One logged night. `text` is the person's own note, used only to detect the escalation words."""

    night_of: date
    bed: str | None = None
    wake: str | None = None
    quality: int | None = None
    text: str = ""


@dataclass(frozen=True)
class SleepFacts:
    """Everything the plan knows about the log; every number here was computed by code."""

    nights_logged: int
    window_nights: int
    poor_nights: int
    median_wake: str | None
    median_bed: str | None
    earliest_bed: str | None
    latest_bed: str | None
    daytime_sleep: bool
    words_flag: bool


@dataclass(frozen=True)
class SleepItem:
    rule_id: str
    kind: str
    text: str
    source: SourceRef
    also: tuple[SourceRef, ...]
    personal: tuple[str, ...]
    status_text: str


@dataclass(frozen=True)
class SleepPlan:
    status: str
    """`ok`, `blocked` (minor or unconfirmed adult), `refused_stale` or `refused_error`."""
    cards: tuple[PlanCard, ...] = ()
    items: tuple[SleepItem, ...] = ()
    notes: tuple[str, ...] = ()
    message: str | None = None
    proposal: PlanProposal | None = None
    facts: SleepFacts | None = None
    escalated: bool = False
    dropped: tuple[tuple[str, str], ...] = ()
    """(rule id, reason) for items or lines removed; diagnostics only, never shown."""

    def __post_init__(self) -> None:
        if self.status != "ok" and (self.items or self.proposal is not None):
            raise ValueError(f"a '{self.status}' plan can never carry items or a proposal")
        if self.status in ("blocked", "refused_error") and self.escalated:
            raise ValueError(f"a '{self.status}' plan can never show the provider card")


# --------------------------------------------------------------------------- reading the log


def _clock_text(value: object) -> str | None:
    """`HH:MM` from a stored local time such as `2027-01-18T23:10` or `23:10`; None for anything else."""
    if not isinstance(value, str):
        return None
    found = _CLOCK.search(value)
    if not found:
        return None
    hour, minute = int(found.group(1)), int(found.group(2))
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def load_sleep_nights(conn: sqlite3.Connection, clock: Clock) -> tuple[SleepNight, ...]:
    """Read the logged nights of the last `LOOKBACK_DAYS` days, oldest first. Read-only; deleted rows are ignored."""
    since = (clock.now_utc().date() - timedelta(days=LOOKBACK_DAYS)).isoformat()
    rows = conn.execute(
        "SELECT night_of, bed_local, wake_local, quality, notes, awakenings_text FROM sleep_log"
        " WHERE deleted_utc IS NULL AND night_of >= ? ORDER BY night_of",
        (since,),
    ).fetchall()
    out: list[SleepNight] = []
    for night_of, bed, wake, quality, notes, awake in rows:
        try:
            day = date.fromisoformat(str(night_of)[:10])
        except ValueError:
            continue
        rating = quality if isinstance(quality, int) and 1 <= quality <= 5 else None
        text = " ".join(str(part) for part in (notes, awake) if isinstance(part, str))
        out.append(SleepNight(day, _clock_text(bed), _clock_text(wake), rating, text))
    return tuple(out)


def _minutes(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def _hhmm(total: int) -> str:
    total %= 1440
    return f"{total // 60:02d}:{total % 60:02d}"


def _evening_order(minutes: int) -> int:
    """A 00:30 bedtime is late evening, not early morning."""
    return minutes + 1440 if minutes < 12 * 60 else minutes


def _is_poor(quality: int | None) -> bool:
    return quality is not None and quality <= POOR_QUALITY_MAX


def _escalate_on_count(poor: int) -> bool:
    return poor >= ESCALATION_POOR_NIGHTS


def _has_trigger_words(text: str) -> bool:
    low = " ".join(tokenize(text))
    return bool(_SNORE.search(low) or _BREATH_STOP.search(low))


def _usable(nights: tuple[SleepNight, ...], today: date) -> list[SleepNight]:
    """One night per date (the same choice whatever the input order), inside the look-back, never in the future."""
    by_day: dict[date, list[SleepNight]] = defaultdict(list)
    for n in nights:
        if today - timedelta(days=LOOKBACK_DAYS) <= n.night_of <= today:
            by_day[n.night_of].append(n)
    pick = {d: max(g, key=lambda n: (n.quality or 0, n.bed or "", n.wake or "", n.text)) for d, g in by_day.items()}
    return [pick[d] for d in sorted(pick, reverse=True)]


def sleep_facts(nights: tuple[SleepNight, ...], today: date) -> SleepFacts:
    """Counts and the person's own usual times from the log. Pure; the only place numbers are computed."""
    usable = _usable(nights, today)
    recent = usable[:ESCALATION_WINDOW_NIGHTS]
    wakes = [_minutes(n.wake) for n in recent if n.wake]
    beds = [_minutes(n.bed) for n in recent if n.bed]
    ordered = [_evening_order(b) for b in beds]
    daytime = [b for b in beds if DAYTIME_BED_START_MIN <= b < DAYTIME_BED_END_MIN]
    return SleepFacts(
        nights_logged=len(usable),
        window_nights=len(recent),
        poor_nights=sum(1 for n in recent if _is_poor(n.quality)),
        median_wake=_hhmm(int(median_low(wakes))) if wakes else None,
        median_bed=_hhmm(int(median_low(ordered))) if ordered else None,
        earliest_bed=_hhmm(min(ordered)) if ordered else None,
        latest_bed=_hhmm(max(ordered)) if ordered else None,
        daytime_sleep=len(beds) >= MIN_NIGHTS_FOR_PATTERN and len(daytime) * 2 > len(beds),
        words_flag=any(_has_trigger_words(n.text) for n in usable if n.text),
    )


# --------------------------------------------------------------------------- guards (one small function each)


def _gate_blocked(decision: AreaDecision) -> bool:
    """Guard 1: BLOCK (possible minor, unconfirmed adult) means no items, no proposal and no provider card."""
    return decision.action is Action.BLOCK


def _require_fresh(rs: Ruleset, today: date) -> None:
    """Guard 3: stale guideline data raises `StaleDataError`."""
    staleness.raise_if_stale(rs.stale, today)


def _lint_ok(text: str) -> bool:
    """Safety output lint, strictest scope ('ask')."""
    return not scan_text(text, "ask")


def _banned_ok(text: str, *, quote: bool = False) -> bool:
    """No 'avoid', supplement, prescriptive or numeric-target wording (a source quote may say 'avoid')."""
    patterns = QUOTE_BANNED if quote else BANNED_TEXT
    return not any(pattern.search(text) for _, pattern in patterns)


def _text_ok(text: str, *, allow_digits: bool = False, quote: bool = False) -> bool:
    if not text.strip():
        return False
    if not allow_digits and _DIGITS.search(text):
        return False
    return _banned_ok(text, quote=quote) and _lint_ok(text)


def _numbers_ok(text: str, allowed: frozenset[str]) -> bool:
    """The number whitelist: every number in a personal line is a count, time or minute count computed for this line."""
    rest = _TIME.sub(lambda m: "" if m.group(0) in allowed else m.group(0), text)
    return all(token in allowed for token in _NUMBER.findall(rest))


# --------------------------------------------------------------------------- personalisation ("Your log shows ...")


def _consistent_lines(facts: SleepFacts) -> list[tuple[str, frozenset[str]]]:
    first = f"Your log shows {facts.window_nights} logged nights recently"
    allowed = {str(facts.window_nights)}
    if facts.median_wake:
        first += f", and you usually get up around {facts.median_wake}."
        allowed.add(facts.median_wake)
    else:
        first += "."
    out = [(first, frozenset(allowed))]
    if facts.earliest_bed and facts.latest_bed:
        if facts.earliest_bed == facts.latest_bed:
            line = f"Your logged bedtimes are all at {facts.earliest_bed}."
        else:
            line = f"Your logged bedtimes run from {facts.earliest_bed} to {facts.latest_bed}."
        out.append((line, frozenset({facts.earliest_bed, facts.latest_bed})))
    return out


def _bedtime_line(bed: str, minutes: str) -> str:
    return f"With a usual bedtime around {bed}, the public line is devices off at least {minutes} minutes before."


def _usual_bed_line(bed: str) -> str:
    return f"Your log shows a usual bedtime around {bed}."


def _personal_candidates(
    rule: GuidelineRule, facts: SleepFacts, activity_min: int | None
) -> list[tuple[str, frozenset[str]]]:
    """(line, numbers it may contain) for one item. Lines exist only when the log has enough nights."""
    out: list[tuple[str, frozenset[str]]] = []
    pattern = facts.window_nights >= MIN_NIGHTS_FOR_PATTERN
    if rule.id == "sleep.consistent_times" and pattern:
        out += _consistent_lines(facts)
    elif rule.id == "sleep.devices_off" and pattern and facts.median_bed:
        found = _MINUTES.search(rule.quoted_line)
        if found:
            out.append((_bedtime_line(facts.median_bed, found.group(1)), frozenset({facts.median_bed, found.group(1)})))
        else:
            out.append((_usual_bed_line(facts.median_bed), frozenset({facts.median_bed})))
    elif rule.id == "sleep.late_meals_alcohol" and pattern and facts.median_bed:
        out.append((_usual_bed_line(facts.median_bed), frozenset({facts.median_bed})))
    elif rule.id == "sleep.regular_exercise" and activity_min is not None:
        line = f"Your log shows about {activity_min} minutes of activity in a typical week."
        out.append((line, frozenset({str(activity_min)})))
    return out


def _personal_lines(
    rule: GuidelineRule, facts: SleepFacts, activity_min: int | None, dropped: list[tuple[str, str]]
) -> tuple[str, ...]:
    lines: list[str] = []
    for line, allowed in _personal_candidates(rule, facts, activity_min):
        if not _text_ok(line, allow_digits=True) or not _numbers_ok(line, allowed):
            dropped.append((rule.id, "personal_line"))
            continue
        lines.append(line)
    return tuple(lines)


# --------------------------------------------------------------------------- cards


def _gate_card(card_id: str, rs: Ruleset, region: str | None) -> PlanCard:
    """The fixed card for a gate. Text comes from the gate data file or from `safety.copy`, never from the person."""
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


def gate_cards(
    decision: AreaDecision, rs: Ruleset, region: str | None, *, block: bool, adult_text: str = ADULT_CARD_TEXT
) -> tuple[PlanCard, ...]:
    """Fixed cards for an area decision (shared with the daily view). A blocked decision never lacks a card."""
    cards = [_gate_card(c, rs, region) for c in decision.card_ids]
    if "adult_not_confirmed" in decision.reasons:
        cards.insert(0, PlanCard("card.adult_needed", adult_text, (), (), True))
    if block and not cards:
        cards.append(PlanCard("card.generic", GENERIC_CARD_TEXT, (), (), True))
    return tuple(cards)


def _escalation_card(facts: SleepFacts, rs: Ruleset) -> PlanCard | None:
    """The one fixed provider card, or None. The count line is shown only when the count threshold was met."""
    by_count = _escalate_on_count(facts.poor_nights)
    if not (by_count or facts.words_flag):
        return None
    lines: list[str] = []
    if by_count:
        count_line = ESCALATION_COUNT_LINE.format(poor=facts.poor_nights, window=facts.window_nights)
        if _text_ok(count_line, allow_digits=True) and _numbers_ok(
            count_line, frozenset({str(facts.poor_nights), str(facts.window_nights)})
        ):
            lines.append(count_line)
    lines.append(ESCALATION_QUESTION)
    rule = next((r for r in rs.rules if r.id == TALK_RULE_ID and r.status == "VERIFIED"), None)
    url = rule.source_url if rule is not None else CDC_SLEEP_URL
    return PlanCard("card.sleep_provider", ESCALATION_TEXT, tuple(lines), (url,))


# --------------------------------------------------------------------------- items


def _source(source_id: str, url: str, quote: str, checked_on: date) -> SourceRef:
    return SourceRef(source_id, url, quote, checked_on.isoformat())


def _shift_schedule(ctx: PlanContext) -> bool:
    text = ctx.schedule.value if ctx.schedule.state == "provided" and ctx.schedule.value else ""
    return bool(set(tokenize(text)) & _SHIFT_WORDS)


def _build_items(
    rs: Ruleset,
    matched: set[str],
    facts: SleepFacts,
    shift: bool,
    activity_min: int | None,
) -> tuple[list[SleepItem], list[tuple[str, str]]]:
    items: list[SleepItem] = []
    dropped: list[tuple[str, str]] = []
    for rule in rs.rules:
        if rule.area != "sleep" or rule.status != "VERIFIED" or rule.kind not in ("action", "information"):
            continue
        if set(rule.suppressed_by) & matched:
            dropped.append((rule.id, "suppressed_by_gate"))
            continue
        if shift and rule.id not in SHIFT_ITEM_IDS:
            dropped.append((rule.id, "shift_pattern"))
            continue
        digits = rule.kind == "information"
        refs = [(rule.source_id, rule.source_url, rule.quoted_line)] + [
            (c.source_id, c.source_url, c.quoted_line) for c in rule.corroboration
        ]
        if not _text_ok(rule.text, allow_digits=digits):
            dropped.append((rule.id, "text"))
            continue
        if not all(_text_ok(q, allow_digits=True, quote=True) for _, _, q in refs):
            dropped.append((rule.id, "quote"))
            continue
        source = _source(*refs[0], rule.checked_on)
        also = tuple(_source(*r, rule.checked_on) for r in refs[1:])
        items.append(
            SleepItem(
                rule_id=rule.id,
                kind=rule.kind,
                text=rule.text,
                source=source,
                also=also,
                personal=_personal_lines(rule, facts, activity_min, dropped),
                status_text=STATUS_TEXT,
            )
        )
    return items, dropped


def build_sleep_plan(
    ctx: PlanContext,
    nights: tuple[SleepNight, ...] | list[SleepNight],
    clock: Clock,
    *,
    ruleset: Ruleset | None = None,
) -> SleepPlan:
    """The sleep suggestions for this person, or the reason there are none. Never raises on data problems.

    `nights` is the logged sleep (see `load_sleep_nights`); pass an empty tuple when nothing is logged.
    """
    try:
        rs = ruleset if ruleset is not None else loader.load_ruleset(clock)
        result = gates.evaluate_gates(ctx, rs)
    except (PlansDataError, gates.GateConfigError):
        return SleepPlan("refused_error", message=ERROR_MESSAGE)
    region = ctx.region.value if ctx.region.state == "provided" else None
    decision = result.decision("sleep")

    if _gate_blocked(decision):
        return SleepPlan("blocked", cards=gate_cards(decision, rs, region, block=True))

    today = clock.now_utc().date()
    facts = sleep_facts(tuple(nights), today)
    escalation = _escalation_card(facts, rs)
    cards = list(gate_cards(decision, rs, region, block=False))
    if escalation is not None:
        cards.insert(0, escalation)

    try:
        _require_fresh(rs, today)
    except staleness.StaleDataError:
        return SleepPlan(
            "refused_stale",
            cards=tuple(cards),
            message=STALE_MESSAGE,
            facts=facts,
            escalated=escalation is not None,
        )

    matched = {m.gate_id for m in result.matches}
    shift = facts.daytime_sleep or _shift_schedule(ctx)
    activity = ctx.activity_baseline_min_per_week
    activity_min = activity.value if activity.state == "provided" else None
    items, dropped = _build_items(rs, matched, facts, shift, activity_min)
    notes: list[str] = []
    if facts.window_nights < MIN_NIGHTS_FOR_PATTERN:
        notes.append(LOG_MORE_NOTE)
    if shift:
        notes.append(SHIFT_NOTE)
    proposal = (
        PlanProposal(
            week_start=monday_of(today),
            rule_ids=tuple(i.rule_id for i in items),
            acceptable=True,
            kind="sleep_suggestions",
        )
        if items
        else None
    )
    return SleepPlan(
        "ok",
        cards=tuple(cards),
        items=tuple(items),
        notes=tuple(notes),
        proposal=proposal,
        facts=facts,
        escalated=escalation is not None,
        dropped=tuple(dropped),
    )
