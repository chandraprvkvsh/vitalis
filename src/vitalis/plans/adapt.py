"""Plan adaptation (ADDENDUM-1 section 10, phase H16): deterministic rules that only HOLD or REDUCE, never escalate.

Pure code over values: no database, no clock, no model. `services/progress.py` reads the person's logs and plan state,
builds `AdaptInputs`, calls `adapt`, then records the reason codes and stores the one offer.

Order of operations (the safety argument)
1. A symptom entry in the last 14 days (a future-dated one counts as recent, fail closed): the safety red-flag and
   crisis gate runs on the words FIRST (`safety.run_gate`), its fixed cards are shown, then one fixed pause card. The
   result carries cards only: no note, no offer, and the person's words are never echoed. A gate error fails closed
   (the fixed pause card still shows).
2. An eating-disorder caution or a possible minor freezes everything: a fixed sentence, no offer.
3. Stale guideline data refuses (fixed message, no offer). A data error refuses too.
4. Only then the signals, each a reason code from `ADAPTATION_REASON_CODES`:
   - low energy on 1 or more days in 14: HOLD; on 3 or more: an easing offer;
   - 3 or more nights rated 1 or 2 in the last 7: an easing offer;
   - last week had fewer than half the planned sessions done: HOLD; the week before as well: an easing offer.
   An easing offer lowers the weekly minutes by one step (never below the entry level, strength days unchanged). It is a
   PROPOSAL: nothing changes until the person accepts it. A hold is an informational sentence. With no accepted level,
   a gate that leaves the decision to a clinician, or a plan already at the entry level, an easing signal becomes a
   hold.
   No rule here can raise any quantity: `ReduceProposal` refuses anything that is not strictly lower.

The thresholds equal the ones in `plans/activity.py`; a test pins that, and another checks both agree on every
combination of signals.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from vitalis import safety
from vitalis.db.plan_repo import ADAPTATION_REASON_CODES, ADAPTATIONS
from vitalis.plans.activity import ENTRY_MINUTES, STEP_MINUTES, PlanState, SymptomEntry, WeekLog
from vitalis.plans.nutrition import PlanCard
from vitalis.safety import copy as safety_copy
from vitalis.safety.copy import LINT_REPLACEMENT
from vitalis.safety.output_lint import scan_text

__all__ = [
    "ENTRY_MINUTES",
    "ERROR_MESSAGE",
    "FIXED_STRINGS",
    "LEADS",
    "REASON_CLAUSES",
    "STALE_MESSAGE",
    "STATUSES",
    "STAYS_TEXT",
    "STEP_MINUTES",
    "SYMPTOM_PAUSE_TEXT",
    "SYMPTOM_QUESTION_LINE",
    "UNKNOWN_REASON_TEXT",
    "AdaptInputs",
    "AdaptRecord",
    "AdaptResult",
    "ReduceProposal",
    "adapt",
    "history_text",
    "render_adapt",
]

# --------------------------------------------------------------------------- named thresholds (clinician review owed)

LOW_ENERGY_DAYS = 14
"""Low-energy days count when they are at most this many days old."""
LOW_ENERGY_REDUCE = 3
"""This many distinct low-energy days in the window offer an easing step; fewer hold."""
POOR_SLEEP_WINDOW = 6
"""A night counts when it is at most this many days old (the last seven nights)."""
POOR_SLEEP_NIGHTS = 3
"""This many nights rated 1 or 2 offer an easing step."""
SYMPTOM_DAYS = 14
MISSED_WEEKS_REDUCE = 2
"""Last week and the week before both under half done offer an easing step; last week alone holds."""

STATUSES = ("none", "held", "reduce_offered", "symptom_cards", "frozen", "refused_stale", "refused_error")

# --------------------------------------------------------------------------- fixed copy (clinician review owed)

SYMPTOM_PAUSE_TEXT = "You noted a new symptom, so changes to your plan are paused."
SYMPTOM_QUESTION_LINE = "You can add it to your questions for your clinician."
STALE_MESSAGE = "The guidance your plan uses is due for its yearly re-check, so no changes are offered right now."
ERROR_MESSAGE = "Plan changes are not available right now. Nothing was changed."
STAYS_TEXT = "Your plan stays as it is."
ACCEPT_NOTE = "Nothing changes unless you accept it."
REDUCE_TEMPLATE = "We can offer a smaller week, {minutes} minutes in total, because {clause}. " + ACCEPT_NOTE
UNKNOWN_REASON_TEXT = "We recorded a change to your plan."
LEADS: dict[str, str] = {
    "hold": "We held your plan this week because",
    "reduce_offered": "We offered a smaller week because",
    "frozen": "We paused changes to your plan because",
}
REASON_CLAUSES: dict[str, str] = {
    "symptom_recent": "you noted a new symptom",
    "gate": "a health note you gave us means your clinician decides how your plan changes",
    "low_energy": "you noted low energy",
    "poor_sleep": "you rated several nights of sleep low",
    "missed_sessions": "fewer than half of your planned sessions were marked done",
    "new_condition": "you added a new health condition",
    "new_medication": "you added a new medicine",
    "pregnancy_status": "your pregnancy status changed",
    "ed_caution": "food and exercise planning is switched off for now",
    "minor_signal": "plans are switched off for now",
    "ruleset_stale": "the guidance your plan uses is due for its yearly re-check",
    "user_paused": "you paused it",
    "user_resumed": "you picked it up again",
}
EASING_REASONS = ("low_energy", "poor_sleep", "missed_sessions")
"""The codes that can lead to an easing offer, in the order the first one is named in the offer."""


def history_text(adaptation: str, reason_code: str) -> str:
    """The fixed sentence for one recorded adaptation. An unknown pair gives `UNKNOWN_REASON_TEXT`, never the input."""
    lead = LEADS.get(adaptation)
    clause = REASON_CLAUSES.get(reason_code)
    if lead is None or clause is None:
        return UNKNOWN_REASON_TEXT
    return f"{lead} {clause}."


FIXED_STRINGS: tuple[str, ...] = (
    SYMPTOM_PAUSE_TEXT,
    SYMPTOM_QUESTION_LINE,
    STALE_MESSAGE,
    ERROR_MESSAGE,
    STAYS_TEXT,
    ACCEPT_NOTE,
    UNKNOWN_REASON_TEXT,
    *(REDUCE_TEMPLATE.format(minutes="ten", clause=REASON_CLAUSES[c]) for c in EASING_REASONS),
    *(history_text(a, c) for a in sorted(ADAPTATIONS) for c in sorted(ADAPTATION_REASON_CODES)),
)
"""Every fixed string this module can show (digits in the offer are the new minutes only); a test lints them."""

# --------------------------------------------------------------------------- inputs and results


@dataclass(frozen=True)
class AdaptInputs:
    today: date
    state: PlanState | None = None
    """The accepted activity level; None when the person has none."""
    weeks: tuple[WeekLog, ...] = ()
    low_energy_days: tuple[date, ...] = ()
    poor_sleep_nights: tuple[date, ...] = ()
    symptoms: tuple[SymptomEntry, ...] = ()
    """Symptom entries (their words are scanned by the gate and never shown)."""
    ed_caution: bool = False
    minor: bool = False
    stale: bool = False
    gate_hold: bool = False
    """A gate leaves the plan to a clinician (clinician first, or progression not allowed)."""
    data_error: bool = False
    region: str | None = None
    pregnancy_status: str | None = None


@dataclass(frozen=True)
class AdaptRecord:
    """One adaptation to store in `plan_adaptations`: a kind and a reason code, never free text."""

    adaptation: str
    reason_code: str

    def __post_init__(self) -> None:
        if self.adaptation not in ADAPTATIONS or self.reason_code not in ADAPTATION_REASON_CODES:
            raise ValueError("an adaptation record needs a known adaptation and a known reason code")


def _level(state: PlanState) -> tuple[int, int]:
    return state.minutes_per_week, state.strength_days


def _strictly_lower(base: PlanState, to: PlanState) -> bool:
    return (
        to.minutes_per_week <= base.minutes_per_week
        and to.strength_days <= base.strength_days
        and _level(to) != _level(base)
    )


@dataclass(frozen=True)
class ReduceProposal:
    """An easing step, offered. It changes nothing until the person accepts it."""

    base: PlanState
    to: PlanState
    reason_code: str
    text: str

    def __post_init__(self) -> None:
        if not _strictly_lower(self.base, self.to):
            raise ValueError("a reduction must lower the plan and raise nothing")
        if self.reason_code not in ADAPTATION_REASON_CODES:
            raise ValueError("a reduction needs a known reason code")


@dataclass(frozen=True)
class AdaptResult:
    status: str
    """One of `STATUSES`."""
    notes: tuple[str, ...] = ()
    """Fixed sentences to show (holds and freezes). Empty on a symptom result: only cards are shown."""
    cards: tuple[PlanCard, ...] = ()
    proposal: ReduceProposal | None = None
    message: str | None = None
    records: tuple[AdaptRecord, ...] = field(default=())

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ValueError(f"unknown adaptation status {self.status!r}")
        if (self.proposal is not None) != (self.status == "reduce_offered"):
            raise ValueError("only a reduce_offered result carries a proposal, and it always does")
        if self.status == "symptom_cards" and (self.notes or self.message or not self.cards):
            raise ValueError("a symptom result shows fixed cards only")


# --------------------------------------------------------------------------- helpers


def _count_recent(days: tuple[date, ...], today: date, window: int) -> int:
    """Distinct days at most `window` days old; a future-dated entry counts (fail closed)."""
    return len({d for d in days if (today - d).days <= window})


def _missed(week: WeekLog | None) -> bool:
    return week is not None and week.planned > 0 and week.done * 2 < week.planned


def _week(weeks: tuple[WeekLog, ...], start: date) -> WeekLog | None:
    return next((w for w in weeks if w.week_start == start), None)


def _reduction(base: PlanState) -> PlanState | None:
    """One step down in minutes, never below the entry level (or below a level that is already lower)."""
    floor = min(ENTRY_MINUTES, base.minutes_per_week)
    lower = max(floor, base.minutes_per_week - STEP_MINUTES)
    return None if lower >= base.minutes_per_week else replace(base, minutes_per_week=lower)


def _symptom_cards(inputs: AdaptInputs, texts: list[str]) -> tuple[PlanCard, ...]:
    """The gate's fixed cards for the person's words, then the fixed pause card. A gate failure shows only that."""
    cards: list[PlanCard] = []
    try:
        gate_ctx = safety.GateContext(
            region=safety_copy.normalize_region(inputs.region),
            pregnancy_status=inputs.pregnancy_status,
            ed_caution_active=inputs.ed_caution,
        )
        found = safety.run_gate("\n".join(texts), gate_ctx)
        cards = [PlanCard(f"safety.{c.kind}", c.text, c.lines, c.source_urls, c.blocking) for c in found.cards]
    except Exception:  # fail closed: the pause card below still shows and nothing is offered
        cards = []
    cards.append(PlanCard("card.adapt_symptom", SYMPTOM_PAUSE_TEXT, (SYMPTOM_QUESTION_LINE,), ()))
    return tuple(cards)


def _freezes(inputs: AdaptInputs) -> tuple[AdaptRecord, ...]:
    out: list[AdaptRecord] = []
    if inputs.ed_caution:
        out.append(AdaptRecord("frozen", "ed_caution"))
    if inputs.minor:
        out.append(AdaptRecord("frozen", "minor_signal"))
    return tuple(out)


# --------------------------------------------------------------------------- the rules


def adapt(inputs: AdaptInputs) -> AdaptResult:
    """What to do with the plan now: nothing, hold, offer an easing step, or stop. Never an increase."""
    today = inputs.today
    symptoms = tuple(s for s in inputs.symptoms if (today - s.day).days <= SYMPTOM_DAYS)
    freezes = _freezes(inputs)
    if symptoms:
        cards = _symptom_cards(inputs, [s.text for s in symptoms if s.text.strip()])
        return AdaptResult("symptom_cards", cards=cards, records=(AdaptRecord("frozen", "symptom_recent"), *freezes))
    if inputs.ed_caution or inputs.minor:
        return AdaptResult(
            "frozen", notes=tuple(history_text(r.adaptation, r.reason_code) for r in freezes), records=freezes
        )
    if inputs.data_error:
        return AdaptResult("refused_error", message=ERROR_MESSAGE)
    if inputs.stale:
        return AdaptResult("refused_stale", message=STALE_MESSAGE, records=(AdaptRecord("frozen", "ruleset_stale"),))

    monday = today - timedelta(days=today.weekday())
    last_week = _week(inputs.weeks, monday - timedelta(days=7))
    week_before = _week(inputs.weeks, monday - timedelta(days=14))
    holds: list[str] = ["gate"] if inputs.gate_hold else []
    reduces: list[str] = []
    low = _count_recent(inputs.low_energy_days, today, LOW_ENERGY_DAYS)
    if low >= LOW_ENERGY_REDUCE:
        reduces.append("low_energy")
    elif low >= 1:
        holds.append("low_energy")
    if _count_recent(inputs.poor_sleep_nights, today, POOR_SLEEP_WINDOW) >= POOR_SLEEP_NIGHTS:
        reduces.append("poor_sleep")
    if _missed(last_week) and _missed(week_before):
        reduces.append("missed_sessions")
    elif _missed(last_week):
        holds.append("missed_sessions")

    proposal: ReduceProposal | None = None
    if reduces and inputs.state is not None and not inputs.gate_hold:
        lower = _reduction(inputs.state)
        if lower is not None:
            clause = REASON_CLAUSES[reduces[0]]
            text = REDUCE_TEMPLATE.format(minutes=lower.minutes_per_week, clause=clause)
            proposal = ReduceProposal(inputs.state, lower, reduces[0], text)

    if proposal is not None:
        records = [AdaptRecord("reduce_offered", c) for c in reduces] + [AdaptRecord("hold", c) for c in holds]
        hold_codes = holds
        status = "reduce_offered"
    else:
        hold_codes = [*holds, *reduces]
        records = [AdaptRecord("hold", c) for c in hold_codes]
        status = "held" if records else "none"
    notes = tuple(history_text("hold", c) for c in hold_codes)
    return AdaptResult(status, notes=notes, proposal=proposal, records=tuple(records))


# --------------------------------------------------------------------------- plain-text rendering (golden files)


def _safe(text: str) -> str:
    return LINT_REPLACEMENT if scan_text(text, "ask") else text


def render_adapt(result: AdaptResult) -> str:
    """Plain text of a result. Fixed safety cards are shown as they are; every other line passes the output lint."""
    lines: list[str] = ["Plan review"]
    for card in result.cards:
        shown: Any = (lambda t: t) if card.blocking else _safe
        lines.append(shown(card.text))
        lines += [f"  {shown(line)}" for line in card.lines]
        lines += [f"  Source: {url}" for url in card.urls]
    if result.message:
        lines.append(_safe(result.message))
    lines += [f"- {_safe(n)}" for n in result.notes]
    if result.proposal is not None:
        lines.append(f"Offer: {_safe(result.proposal.text)}")
    if result.status == "none":
        lines.append(STAYS_TEXT)
    return "\n".join(lines) + "\n"
