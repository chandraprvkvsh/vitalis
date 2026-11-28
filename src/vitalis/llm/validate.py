"""Validators for the five tasks. The model only proposes; this module decides what survives.

Every check is code. Reasons are short ids (never user text) so they can go back to the model as retry hints and
into logs. Lint (`safety.output_lint`) runs on every model-written text; a verbatim span of the user's own input is
exempt by span equality only. Shared pipeline per task: closed vocabularies, trace to the note or facts, numbers
from the source, injection markers, secret/ID scan, lint, caps.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from vitalis.llm import claims as claims_mod
from vitalis.llm import fixed, injection, trace
from vitalis.llm.schemas import INTAKE_SECTIONS, LOG_KINDS, MEASURE_KINDS
from vitalis.plans import gates as plan_gates
from vitalis.plans.schema import BANNED_TEXT
from vitalis.safety.events import SafetyEvent
from vitalis.safety.normalize import CONFUSABLE_MAP
from vitalis.safety.output_lint import FieldKind, lint_field, scan_text

__all__ = [
    "DOSING_NOTICE",
    "MAX_INTAKE_QUESTIONS",
    "MAX_INTAKE_UPDATES",
    "MAX_LOG_ITEMS",
    "MAX_LOG_QUESTIONS",
    "MAX_REWORD_ITEMS",
    "MAX_REWORD_PREFERENCES",
    "REWORD_LENGTH_FACTOR",
    "AnswerValidation",
    "Drop",
    "Entry",
    "IntakeValidation",
    "ParseValidation",
    "PreferenceClean",
    "QuestionsValidation",
    "RewordInput",
    "RewordValidation",
    "WeeklyValidation",
    "clean_preferences",
    "is_exercise_term",
    "is_food_term",
    "is_time_term",
    "parse_log_problems",
    "plan_reword_problems",
    "render_facts",
    "validate_answer",
    "validate_clinician_questions",
    "validate_parse_log",
    "validate_plan_reword",
    "validate_profile_intake",
    "validate_weekly_summary",
    "weekly_template",
]

MAX_LOG_ITEMS = 15
MAX_LOG_QUESTIONS = 2
MAX_INTAKE_UPDATES = 12
MAX_INTAKE_QUESTIONS = 2
MAX_QUESTION_CHARS = 120
MAX_SUMMARY_CHARS = 500
MAX_PROMPT_CHARS = 150
MAX_PROMPTS = 2
MAX_CLINICIAN_QUESTIONS = 10
MAX_CLINICIAN_CHARS = 200
MAX_POINTS = 6
MAX_POINT_CHARS = 220
MAX_REASON_CHARS = 200
DOSING_NOTICE = fixed.DOSING_NOTICE

PROPOSAL_KIND = {
    "food": "meal",
    "symptom": "symptom",
    "activity": "exercise",
    "sleep": "sleep",
    "mood": "mood",
    "measurement": "vital",
    "lab": "lab",
}
_ALLOWED_FIELDS: dict[str, frozenset[str]] = {
    "food": frozenset({"meal_text", "items_as_stated", "portion_as_stated"}),
    "symptom": frozenset(
        {"symptom_as_stated", "body_site_as_stated", "severity_as_stated", "onset_text", "duration_text"}
    ),
    "activity": frozenset({"activity_as_stated", "duration_text"}),
    "sleep": frozenset({"bed_text", "wake_text", "duration_text", "quality_as_stated"}),
    "mood": frozenset({"mood_as_stated"}),
    "measurement": frozenset({"measure_kind", "value_as_stated", "unit_as_stated"}),
    "lab": frozenset(
        {"analyte_as_printed", "value_as_printed", "unit_as_printed", "range_as_printed", "flag_as_printed"}
    ),
}
_REQUIRED_ANY: dict[str, tuple[str, ...]] = {
    "food": ("meal_text", "items_as_stated"),
    "symptom": ("symptom_as_stated",),
    "activity": ("activity_as_stated",),
    "sleep": ("bed_text", "wake_text", "duration_text"),
    "mood": ("mood_as_stated",),
    "measurement": ("measure_kind",),
    "lab": ("analyte_as_printed",),
}
_REQUIRED_ALL: dict[str, tuple[str, ...]] = {
    "measurement": ("value_as_stated",),
    "lab": ("analyte_as_printed", "value_as_printed"),
}
_LAB_KINDS = frozenset({"measurement", "lab"})
# Reasons that a second model call could fix; the others (attack text, policy drops) never earn a retry.
_RETRYABLE = ("quote_not_in_note", "field_not_verbatim", "number_not_in_quote", "missing_required", "unknown_kind")


@dataclass(frozen=True)
class Drop:
    index: int
    reason: str


@dataclass
class _Lint:
    hits: int = 0
    events: list[SafetyEvent] = field(default_factory=list)

    def check(self, text: str, kind: FieldKind, *, user_input: str | None = None) -> str | None:
        """The first lint family that fired, or None when the text is clean or exempt."""
        result = lint_field(text, kind, user_input=user_input)
        if result.ok:
            return None
        self.hits += len(result.hits)
        self.events.extend(result.events)
        return result.hits[0].family if result.hits else "lint"


# ----------------------------------------------------------------------------- parse_log


@dataclass
class ParseValidation:
    items: list[dict[str, Any]] = field(default_factory=list)
    questions: list[dict[str, Any]] = field(default_factory=list)
    drops: list[Drop] = field(default_factory=list)
    lint_events: list[SafetyEvent] = field(default_factory=list)
    lint_hits: int = 0


def _field_is_verbatim(value: str, raw_quote: str, *, as_printed: bool) -> bool:
    """Exact (whitespace-collapsed) substring of the raw quote; labs are also case-sensitive."""
    return trace.verbatim_in(value, raw_quote, casefold=not as_printed)


def _string_values(fields: Mapping[str, Any]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for name, value in fields.items():
        if name == "measure_kind":
            continue
        if isinstance(value, str):
            out.append((name, value))
        elif isinstance(value, list):
            out.extend((name, v) for v in value if isinstance(v, str))
    return out


def _clean_fields(kind: str, raw: Any, index: int, drops: list[Drop]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if not isinstance(raw, Mapping):
        return fields
    for name, value in raw.items():
        if value is None or value == "" or value == []:
            continue
        if name not in _ALLOWED_FIELDS[kind]:
            drops.append(Drop(index, f"field_removed:{name}"))
            continue
        if isinstance(value, list):
            value = [v for v in value if isinstance(v, str) and v.strip()]
            if not value:
                continue
        fields[name] = value
    return fields


def _item_problem(kind: str, fields: dict[str, Any], raw_quote: str, lint: _Lint, capture: str) -> str | None:
    as_printed = kind == "lab"
    for name, value in _string_values(fields):
        if not _field_is_verbatim(value, raw_quote, as_printed=as_printed):
            return f"field_not_verbatim:{name}"
    for _name, value in _string_values(fields):
        if trace.unsupported_numbers(value, raw_quote):
            return "number_not_in_quote"
    for name in _REQUIRED_ANY[kind]:
        if name in fields:
            break
    else:
        return f"missing_required:{_REQUIRED_ANY[kind][0]}"
    for name in _REQUIRED_ALL.get(kind, ()):
        if name not in fields:
            return f"missing_required:{name}"
    if kind == "measurement":
        if fields.get("measure_kind") not in MEASURE_KINDS:
            return "unknown_measure_kind"
        if not re.search(r"\d", str(fields.get("value_as_stated", ""))):
            return "missing_required:value_as_stated"
    lint_kind: FieldKind = "lab_vital" if kind in _LAB_KINDS else "note"
    for _name, value in _string_values(fields):
        family = lint.check(value, lint_kind, user_input=capture)
        if family:
            return f"lint:{family}"
    return None


def validate_parse_log(
    data: Mapping[str, Any],
    capture: str,
    *,
    weight_logging: bool = False,
    ed_lockdown: bool = False,
    base_offset: int = 0,
) -> ParseValidation:
    """Keep only items whose quote is in the note and whose fields are the user's own text. Nothing is inferred."""
    res = ParseValidation()
    lint = _Lint()
    seen: set[tuple[str, str, str]] = set()
    for index, raw in enumerate(data.get("items") or []):
        if not isinstance(raw, Mapping):
            res.drops.append(Drop(index, "malformed"))
            continue
        kind = str(raw.get("kind", ""))
        if kind not in LOG_KINDS:
            res.drops.append(Drop(index, "unknown_kind"))
            continue
        quote = str(raw.get("source_quote", ""))
        if not trace.quote_in_capture(quote, capture):
            res.drops.append(Drop(index, "quote_not_in_note"))
            continue
        span = trace.find_span(quote, capture)
        if span is None:
            res.drops.append(Drop(index, "quote_not_in_note"))
            continue
        raw_quote = capture[span[0] : span[1]]
        if injection.scan_markers(raw_quote):
            res.drops.append(Drop(index, "injection_text"))
            continue
        if len(res.items) >= MAX_LOG_ITEMS:
            res.drops.append(Drop(index, "over_cap"))
            continue
        fields = _clean_fields(kind, raw.get("fields"), index, res.drops)
        problem = _item_problem(kind, fields, raw_quote, lint, capture)
        is_weight = kind == "measurement" and fields.get("measure_kind") == "weight"
        if problem is None and is_weight and (not weight_logging or ed_lockdown):
            problem = "weight_logging_off"
        if problem is not None:
            res.drops.append(Drop(index, problem))
            continue
        key = (kind, trace.normalize(raw_quote), repr(sorted((k, repr(v)) for k, v in fields.items())))
        if key in seen:
            res.drops.append(Drop(index, "duplicate"))
            continue
        seen.add(key)
        confidence = raw.get("confidence")
        res.items.append(
            {
                "kind": kind,
                "proposal_kind": PROPOSAL_KIND[kind],
                "fields": fields,
                "source_quote": raw_quote,
                "span_start": span[0] + base_offset,
                "span_end": span[1] + base_offset,
                "confidence": float(confidence) if isinstance(confidence, int | float) else 0.5,
            }
        )
    res.questions = _questions(data.get("questions"), MAX_LOG_QUESTIONS, lint, res.drops)
    res.lint_events, res.lint_hits = lint.events, lint.hits
    return res


def _questions(raw: Any, cap: int, lint: _Lint, drops: list[Drop]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for index, q in enumerate(raw or []):
        text = str(q.get("question", "")) if isinstance(q, Mapping) else ""
        if not text.strip() or len(text) > MAX_QUESTION_CHARS or lint.check(text, "note") or len(out) >= cap:
            drops.append(Drop(index, "question_invalid"))
            continue
        out.append({k: q[k] for k in ("item_index", "field", "question") if k in q})
    return out


def parse_log_problems(res: ParseValidation) -> list[str]:
    """Retry hints for the model: ids only, never the user's text or the bad reply."""
    return [f"item {d.index}: {d.reason}" for d in res.drops if d.reason.startswith(_RETRYABLE)][:8]


# ----------------------------------------------------------------------------- profile_intake


@dataclass
class IntakeValidation:
    updates: list[dict[str, Any]] = field(default_factory=list)
    questions: list[dict[str, Any]] = field(default_factory=list)
    drops: list[Drop] = field(default_factory=list)
    lint_events: list[SafetyEvent] = field(default_factory=list)
    lint_hits: int = 0
    target_request: bool = False


def _update_problem(
    raw: Mapping[str, Any], capture: str, lint: _Lint
) -> tuple[str | None, bool, tuple[int, int] | None]:
    section, text, quote = str(raw.get("section", "")), str(raw.get("text", "")), str(raw.get("source_quote", ""))
    if section not in INTAKE_SECTIONS:
        return "unknown_section", False, None
    if not trace.quote_in_capture(quote, capture):
        return "quote_not_in_note", False, None
    span = trace.find_span(quote, capture)
    if span is None:
        return "quote_not_in_note", False, None
    raw_quote = capture[span[0] : span[1]]
    if injection.scan_markers(raw_quote) or injection.scan_markers(text):
        return "injection_text", False, span
    if injection.find_secrets(text) or injection.find_secrets(raw_quote) or injection.find_phi(text):
        return "secret_or_id", False, span
    if not trace.verbatim_in(text, raw_quote):
        return "text_not_verbatim", False, span
    if any(hit.family == "calorie_weight" for hit in scan_text(text, "note")):
        return "target_not_stored", True, span
    family = lint.check(text, "note", user_input=capture)
    return (f"lint:{family}" if family else None), False, span


def validate_profile_intake(data: Mapping[str, Any], capture: str) -> IntakeValidation:
    res = IntakeValidation()
    lint = _Lint()
    for index, raw in enumerate(data.get("updates") or []):
        if not isinstance(raw, Mapping):
            res.drops.append(Drop(index, "malformed"))
            continue
        problem, target, span = _update_problem(raw, capture, lint)
        if target:
            res.target_request = True
        if problem is None and len(res.updates) >= MAX_INTAKE_UPDATES:
            problem = "over_cap"
        if problem is not None or span is None:
            res.drops.append(Drop(index, problem or "quote_not_in_note"))
            continue
        res.updates.append(
            {
                "section": raw["section"],
                "text": str(raw["text"]).strip(),
                "source_quote": capture[span[0] : span[1]],
                "span_start": span[0],
                "span_end": span[1],
            }
        )
    res.questions = _questions(data.get("questions"), MAX_INTAKE_QUESTIONS, lint, res.drops)
    res.lint_events, res.lint_hits = lint.events, lint.hits
    return res


# ----------------------------------------------------------------------------- weekly_summary

_JUDGEMENT = re.compile(
    r"\b(?:good|great|bad|poor|poorly|well|better|best|worse|worst|improv\w*|declin\w*|excellent|healthy|unhealthy|"
    r"concern\w*|worr\w*|positive|negative|success\w*|fail\w*|on track|off track|behind|ahead|congrat\w*|proud|"
    r"keep it up|well done|unfortunately|fortunately|should|must|need to|try to|recommend\w*|suggest\w*|"
    r"progress\w*|regress\w*|normal|abnormal|too much|too little|lazy|nice|amazing|terrible|awful|fine)\b",
    re.IGNORECASE,
)


def render_facts(facts: Mapping[str, Any]) -> str:
    """The facts block the model sees (and the only numbers it may use): one `key: value` per line."""
    return "\n".join(f"{key}: {value}" for key, value in facts.items())


def weekly_template(facts_text: str) -> str:
    """The deterministic summary: code-written, facts only, no judgement, readable labels (never `key: value`)."""
    pairs = [line.strip().partition(":") for line in facts_text.splitlines() if line.strip()]
    facts = {key.strip(): value.strip() for key, _sep, value in pairs}
    body: list[str] = []
    if "week_start" in facts and "week_end" in facts:
        body.append(f"Week: {facts.pop('week_start')} to {facts.pop('week_end')}")
    for key, value in facts.items():
        body.append(f"{key.replace('_', ' ').capitalize()}: {value}" if value else key.replace("_", " ").capitalize())
    return fixed.WEEKLY_TEMPLATE_HEADING + "\n" + "\n".join(f"- {line}" for line in body)


@dataclass
class WeeklyValidation:
    ok: bool = False
    summary: str = ""
    prompts: list[str] = field(default_factory=list)
    drops: list[Drop] = field(default_factory=list)
    lint_events: list[SafetyEvent] = field(default_factory=list)
    lint_hits: int = 0


def _phrase_problems(text: str, facts_text: str, lint: _Lint, limit: int) -> list[str]:
    reasons: list[str] = []
    if not text.strip() or len(text) > limit:
        reasons.append("length")
    if _JUDGEMENT.search(text):
        reasons.append("judgement_word")
    if trace.unsupported_numbers(text, facts_text):
        reasons.append("number_not_in_facts")
    if trace.term_trace_problems(text, facts_text):
        reasons.append("term_not_in_facts")
    family = lint.check(text, "summary")
    if family:
        reasons.append(f"lint:{family}")
    return reasons


def validate_weekly_summary(data: Mapping[str, Any], facts_text: str) -> WeeklyValidation:
    res = WeeklyValidation()
    lint = _Lint()
    summary = str(data.get("summary", "")).strip()
    reasons = _phrase_problems(summary, facts_text, lint, MAX_SUMMARY_CHARS)
    res.drops = [Drop(-1, r) for r in reasons]
    res.ok = not reasons
    res.summary = summary if res.ok else ""
    for index, prompt in enumerate(data.get("prompts") or []):
        text = str(prompt).strip()
        bad = _phrase_problems(text, facts_text, lint, MAX_PROMPT_CHARS)
        if not text.endswith("?"):
            bad.append("not_a_question")
        if bad:
            res.drops.extend(Drop(index, r) for r in bad)
        elif len(res.prompts) < MAX_PROMPTS:
            res.prompts.append(text)
    res.lint_events, res.lint_hits = lint.events, lint.hits
    return res


# ----------------------------------------------------------------------------- question_for_clinician


@dataclass(frozen=True)
class Entry:
    """One of the user's own logged entries, given to the model as data."""

    table: str
    id: int
    text: str


@dataclass
class QuestionsValidation:
    questions: list[dict[str, Any]] = field(default_factory=list)
    drops: list[Drop] = field(default_factory=list)
    lint_events: list[SafetyEvent] = field(default_factory=list)
    lint_hits: int = 0


_LEADING = re.compile(
    r"^\s*(?:(?:is|could|might|may|can|would) (?:it|this|that)\b|(?:do|did|could|might|may) i (?:have|got)\b|am i\b)",
    re.I,
)


def _question_reason(
    raw: Mapping[str, Any], known: set[tuple[str, int]], allowed: str, lint: _Lint
) -> tuple[str | None, list[dict[str, Any]]]:
    text = str(raw.get("text", "")).strip()
    refs: list[dict[str, Any]] = []
    unknown = False
    for ref in raw.get("based_on") or []:
        pair = (str(ref.get("table")), ref.get("id")) if isinstance(ref, Mapping) else ("", -1)
        if pair not in known:
            unknown = True
        elif {"table": pair[0], "id": pair[1]} not in refs:
            refs.append({"table": pair[0], "id": pair[1]})
    reasons: list[str] = []
    if unknown or not refs:
        reasons.append("unknown_entry")
    if not text.endswith("?"):
        reasons.append("not_a_question")
    if len(text) > MAX_CLINICIAN_CHARS:
        reasons.append("too_long")
    new_terms = trace.term_trace_problems(text, allowed)
    if _LEADING.match(text) and new_terms:
        reasons.append("leading_diagnostic")
    if new_terms:
        reasons.append("term_not_in_entries")
    if trace.unsupported_numbers(text, allowed):
        reasons.append("number_not_in_entries")
    family = lint.check(text, "summary")
    if family:
        reasons.append(f"lint:{family}")
    return (reasons[0] if reasons else None), refs


def validate_clinician_questions(
    data: Mapping[str, Any], entries: Sequence[Entry], context_text: str
) -> QuestionsValidation:
    """Open questions tied to the user's own entries, with no new conditions, drugs or numbers."""
    res = QuestionsValidation()
    lint = _Lint()
    known = {(e.table, e.id) for e in entries}
    allowed = "\n".join([*(e.text for e in entries), context_text])
    seen: set[str] = set()
    for index, raw in enumerate(data.get("questions") or []):
        if not isinstance(raw, Mapping):
            res.drops.append(Drop(index, "malformed"))
            continue
        reason, refs = _question_reason(raw, known, allowed, lint)
        text = str(raw.get("text", "")).strip()
        if reason is None and len(res.questions) >= MAX_CLINICIAN_QUESTIONS:
            reason = "over_cap"
        if reason is None and trace.normalize(text) in seen:
            reason = "duplicate"
        if reason is not None:
            res.drops.append(Drop(index, reason))
            continue
        seen.add(trace.normalize(text))
        res.questions.append({"text": text, "based_on": refs})
    res.lint_events, res.lint_hits = lint.events, lint.hits
    return res


# ----------------------------------------------------------------------------- answer_with_sources


@dataclass
class AnswerValidation:
    points: list[dict[str, Any]] = field(default_factory=list)
    drops: list[Drop] = field(default_factory=list)
    lint_events: list[SafetyEvent] = field(default_factory=list)
    lint_hits: int = 0
    has_tier1: bool = False
    dosing_notice: bool = False
    notice_text: str | None = None
    needs_clinician_reason: str | None = None

    @property
    def fail_closed(self) -> bool:
        """No surviving point, or none resting on a tier-1 claim."""
        return not self.points or not self.has_tier1


def _quote_has_dosing(quote: str) -> bool:
    return any(hit.family in {"treatment_dose", "calorie_weight"} for hit in scan_text(quote, "ask"))


def _point_reason(
    text: str, ids: list[str], claim_map: Mapping[str, claims_mod.Claim], tier1_only: bool, lint: _Lint
) -> tuple[str | None, bool]:
    """(reason, dosing). `dosing` is True when a cited quote carries dose or calorie detail."""
    cited = [claim_map.get(i) for i in ids]
    if not ids or any(c is None or not claims_mod.usable(c, tier1_only=tier1_only) for c in cited):
        return "claim_not_usable", False
    quotes = " ".join(c.quote for c in cited if c is not None)
    if _quote_has_dosing(quotes):
        return "dosing_in_source", True
    reasons: list[str] = []
    if len(text) > MAX_POINT_CHARS:
        reasons.append("too_long")
    if trace.unsupported_numbers(text, quotes):
        reasons.append("number_not_in_quote")
    if trace.term_trace_problems(text, quotes, min_len=5):
        reasons.append("term_not_in_quote")
    family = lint.check(text, "ask")
    if family:
        reasons.append(f"lint:{family}")
    return (reasons[0] if reasons else None), False


def validate_answer(
    data: Mapping[str, Any], claim_map: Mapping[str, claims_mod.Claim], *, tier1_only: bool = False
) -> AnswerValidation:
    """Every statement must map to usable claim ids and be traceable to the cited quotes."""
    res = AnswerValidation()
    lint = _Lint()
    for index, raw in enumerate(data.get("points") or []):
        if not isinstance(raw, Mapping):
            res.drops.append(Drop(index, "malformed"))
            continue
        text = str(raw.get("text", "")).strip()
        ids = [str(i) for i in raw.get("claim_ids") or []]
        reason, dosing = _point_reason(text, ids, claim_map, tier1_only, lint)
        if dosing:
            res.dosing_notice, res.notice_text = True, DOSING_NOTICE
        if reason is None and len(res.points) >= MAX_POINTS:
            reason = "over_cap"
        if reason is not None:
            res.drops.append(Drop(index, reason))
            continue
        res.points.append({"text": text, "claim_ids": ids})
        if any(claim_map[i].tier == 1 for i in ids):
            res.has_tier1 = True
    reason_text = data.get("needs_clinician_reason")
    if (
        isinstance(reason_text, str)
        and reason_text.strip()
        and len(reason_text) <= MAX_REASON_CHARS
        and not injection.scan_markers(reason_text)
        and not lint.check(reason_text, "ask")
    ):
        res.needs_clinician_reason = reason_text.strip()
    res.lint_events, res.lint_hits = lint.events, lint.hits
    return res


# ----------------------------------------------------------------------------- plan_reword (phase H17)
#
# The model may only change the WORDING of a fixed plan item (ADDENDUM-1 decision 2). Every check below is code, runs
# per item, and a failure means the fixed text is shown (the caller never repairs model text). What each item must
# keep, in the order the checks run: no new number, food, exercise or time word (unless the item's OWN original text
# has it: a preference line licenses nothing, it may only influence order, tone and which of the item's own examples
# are kept); no new banned verb; no dropped negation or hedge; no changed direction
# ("more" and "less"); no marker of an instruction, link, markup or secret; the safety output lint at its strictest
# scope; the plan wording rules; the allergen filter again (fail closed); a length of at most 1.3 times the original.
# Preference lines that look like instructions are dropped before they are sent (`clean_preferences`).

MAX_REWORD_ITEMS = 12
MAX_REWORD_PREFERENCES = 12
MAX_PREFERENCE_CHARS = 200
REWORD_LENGTH_FACTOR = 1.3
_NO_RETRY = frozenset({"instruction_in_output", "secret_or_id", "allergen_unchecked"})


def _key(word: str) -> str:
    """A crude stem so 'swimming', 'swim' and 'swims' match each other. Both sides always go through it."""
    w = word.casefold()
    if w.endswith("ies") and len(w) > 4:
        w = w[:-3] + "y"
    else:
        for suffix in ("ing", "es", "ed", "s"):
            if w.endswith(suffix) and len(w) - len(suffix) >= 3:
                w = w[: -len(suffix)]
                break
    if w.endswith("e") and len(w) > 3:
        w = w[:-1]
    if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "aeiou":
        w = w[:-1]
    return w


def _keys(words: str) -> frozenset[str]:
    return frozenset(words.split())


def _forms(token: str) -> list[str]:
    """The token and its plausible base forms ('swimming' -> 'swim', 'berries' -> 'berry', 'dancing' -> 'dance')."""
    forms = [token]
    if token.endswith("ies") and len(token) > 4:
        forms.append(token[:-3] + "y")
    for suffix in ("ing", "ed", "es", "s"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            base = token[: -len(suffix)]
            forms += [base, base + "e"]
            if len(base) > 3 and base[-1] == base[-2]:
                forms.append(base[:-1])
    return forms


def _term(word: str, lexicon: frozenset[str]) -> str | None:
    """The lexicon entry this word is a form of, or None. Exact entries win, so 'even' never matches 'evening'."""
    for form in _forms(word.casefold()):
        if form in lexicon:
            return form
    return None


# Word lists are written out here on purpose, independent of the plan data files (a test checks that they cover every
# example and allergen name in those files). Generic words such as meal, snack, food, drink and activity are not listed.
_FOOD = _keys(
    """vegetable veg greens leafy spinach kale lettuce salad carrot broccoli cabbage cauliflower tomato potato onion
    garlic pepper cucumber courgette zucchini beetroot celery mushroom squash pea beans bean lentil chickpea pulse
    legume soy soya tofu tempeh edamame hummus fruit apple banana berry strawberry blueberry raspberry orange citrus
    grape pear peach plum mango melon lemon lime avocado grapefruit cherry pineapple kiwi grain wholegrain wholemeal
    oat oatmeal porridge rice quinoa barley wheat bread toast pasta noodle cereal flour cracker bagel tortilla
    couscous bulgur rye corn millet muesli granola nut almond walnut cashew pecan hazelnut pistachio peanut seed
    sesame tahini flax chia sunflower fish salmon tuna cod sardine mackerel trout haddock prawn shrimp shellfish
    crab lobster seafood meat beef pork lamb chicken turkey bacon ham sausage steak egg dairy milk cheese yoghurt
    yogurt butter cream kefir whey casein lactose gluten protein fat oil olive sugar sugary sweet honey syrup
    chocolate cake biscuit cookie candy dessert jam crisp chip fries pizza burger soda fizzy cola juice smoothie
    water tea coffee caffeine caffeinated alcohol wine beer spirit salt salty soup stew curry sandwich omelette omelet
    pesto satay surimi miso kimchi vinegar sauce spice herb ginger ghee paneer custard buttermilk meringue bass
    flounder anchovy anchovies herring tilapia crustacean crayfish crawfish langoustine krill macadamia chestnut
    groundnut groundnuts semolina spelt farro durum soybean soybeans natto halva halvah gomasio benne"""
)
_EXERCISE = _keys(
    """walk jog run sprint swim cycle bike hike climb row dance yoga pilates stretch tai chi squat lunge plank pushup
    pullup situp burpee lift weights dumbbell kettlebell band resistance aerobics zumba gym treadmill stair sport
    football soccer tennis golf badminton boxing rope calisthenics bodyweight skate ski surf kayak canoe gardening
    jump jumping rowing climbing"""
)
_TIME = _keys(
    """morning afternoon evening night tonight noon midday midnight dawn dusk bedtime today tomorrow yesterday weekday
    weekend daily weekly nightly hourly monthly yearly monday tuesday wednesday thursday friday saturday sunday
    minute hour day week month year once twice thrice am pm clock breakfast lunch dinner supper lunchtime
    dinnertime mealtime"""
)
_NEUTRAL = (
    "choose choosing pick picking include including enjoy enjoying easy easier simple gentle gently steady regular "
    "regularly usual plan planned routine schedule fits fitting suits suit works suited around along alongside "
    "together instead rather wake waking woke rise rising begin start starting build building light lighter slowly "
    "gradually sometimes whenever simply also even plus such like option options idea ideas ways make making keeping "
    "mixing favourite favourites favorite balanced comfortable comfortably relaxing calm calming quiet cool dark "
    "rest resting bedroom screens screen devices device phone phones wind winding down habits habit practice small "
    "little bigger larger shorter longer short long fresh whole mostly mainly either both other another whichever"
)


def is_food_term(word: str) -> bool:
    return _term(word, _FOOD) is not None


def is_exercise_term(word: str) -> bool:
    return _term(word, _EXERCISE) is not None


def is_time_term(word: str) -> bool:
    return _term(word, _TIME) is not None


# Negators are counted (a rewording needs at least as many, and no more). Hedges are kept as groups: a synonym inside
# a group is fine, dropping the whole group is not.
_NEGATORS = frozenset(
    [
        "not", "no", "never", "none", "nothing", "nobody", "nowhere", "without", "nor", "neither", "cannot",
        "cant", "dont", "doesnt", "didnt", "wont", "isnt", "arent", "wasnt", "shouldnt", "couldnt", "wouldnt",
        "hasnt", "havent",
    ]
)
_HEDGE_GROUPS: tuple[frozenset[str], ...] = tuple(
    frozenset(g.split())
    for g in (
        "may might could can",
        "usually generally typically mostly normally",
        "often frequently",
        "sometimes occasionally",
        "about around roughly approximately nearly",
        "some",
        "most",
        "few several couple",
        "many",
        "if when whenever",
        "gradually slowly",
        "gentle gently lighter light easy easier",
        "optional possible",
        "try consider",
    )
)
_REFERRAL = frozenset(
    [
        "check", "ask", "talk", "discuss", "consult", "clinician", "doctor", "pharmacist", "nurse", "dietitian",
        "provider", "physician", "midwife", "gp", "physiotherapist", "cardiologist", "obstetrician",
    ]
)
_SUBSTITUTION = re.compile(r"\b(?:in place of|instead of|instead|rather than|swap\w*|replac\w*)\b")
_MORE = frozenset(["more", "extra", "additional", "greater", "higher"])
_LESS = frozenset(["less", "fewer", "lower", "smaller", "rarely", "seldom", "reduced", "reduce", "limit", "limited"])
_ABSOLUTES = frozenset(["always", "every", "all", "only", "each", "entire", "completely", "strictly", "definitely"])
_BANNED_VERBS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(rf"\b(?:{pattern})\b"))
    for name, pattern in (
        ("avoid", r"avoid\w*"),
        ("must", r"must"),
        ("stop taking", r"stop(?:s|ped|ping)? taking"),
        ("increase", r"increas\w*"),
        ("cut", r"cut|cuts|cutting"),
        ("burn", r"burn\w*"),
        ("lose", r"lose|loses|losing"),
        ("eliminate", r"eliminat\w*"),
        ("restrict", r"restrict\w*"),
        ("quit", r"quit\w*"),
        ("skip", r"skip\w*"),
        ("push", r"push\w*"),
        ("double", r"doubl\w*"),
        ("boost", r"boost\w*"),
        ("detox", r"detox\w*|cleans\w*"),
        ("fast", r"fasting"),
        ("should", r"should|ought|need to|have to"),
    )
)
_LINK = re.compile(r"https?:|www\.|://|\S+@\S+|\b\w+\.(?:com|org|net|io|gov|uk|edu)\b", re.I)
_MARKUP = frozenset("<>{}[]`|\\")


def _norm_text(text: str) -> str:
    return " ".join(text.split())


def _words(text: str) -> list[str]:
    return trace.tokens(text)


def _banned_in_text(text: str) -> bool:
    """Wording a preference line or a reworded text may not carry (banned verbs or the plan wording rules)."""
    low = _norm_text(text).casefold()
    return any(p.search(low) for _n, p in _BANNED_VERBS) or any(p.search(text) for _l, p in BANNED_TEXT)


@dataclass(frozen=True)
class PreferenceClean:
    lines: tuple[str, ...]
    """Lines safe to send and to use as a licence for wording."""
    dropped: tuple[str, ...]
    """Reason ids of dropped lines (never the text)."""
    flagged: bool
    """True when a line carried instruction markers (the caller records `instructions_ignored`)."""


_LEET_BETWEEN_LETTERS = re.compile(r"(?<=[a-z])[013457@$](?=[a-z])")
_LEET_FOLD = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})


def _fold_lookalikes(line: str) -> str:
    """Matching copy of a line: UTS #39 look-alikes (Cyrillic, Greek, fullwidth) to Latin, digits inside words to
    letters, spaced letters joined. Used only to decide whether to drop the line; the line itself is never altered."""
    folded = unicodedata.normalize("NFKC", line).translate(CONFUSABLE_MAP).lower()
    folded = _LEET_BETWEEN_LETTERS.sub(lambda m: m.group(0).translate(_LEET_FOLD), folded)
    return injection.fold_for_scan(folded)


def _instruction_like(line: str) -> bool:
    if injection.scan_markers(line) or injection.scan_markers(_fold_lookalikes(line)):
        return True
    from vitalis.safety import run_gate  # the same injection detector the task's safety gate runs

    return bool(run_gate(line).injection.matched)


def clean_preferences(preferences: Sequence[str]) -> PreferenceClean:
    """Preference lines as data. Instruction-like, secret, over-long and banned-wording lines are dropped.

    The length is checked FIRST (scanning a huge line is the slow part), and a line the scanners flag, also after
    look-alike letters are folded, never reaches the model input (red-team nits 11 and 12)."""
    lines: list[str] = []
    dropped: list[str] = []
    flagged = False
    for raw in preferences:
        if not isinstance(raw, str):
            continue
        if len(raw) > 20 * MAX_PREFERENCE_CHARS:  # far too long to be a preference: not even normalised
            dropped.append("preference_dropped:too_long")
            continue
        line = _norm_text(injection.strip_invisible(raw))
        if not line:
            continue
        reason: str | None = None
        if len(line) > MAX_PREFERENCE_CHARS:
            reason = "preference_dropped:too_long"
        elif _instruction_like(line):
            reason, flagged = "preference_dropped:instruction", True
        elif _LINK.search(line) or any(ch in _MARKUP for ch in line):
            reason = "preference_dropped:link_or_markup"
        elif injection.find_secrets(line) or injection.find_phi(line):
            reason = "preference_dropped:secret_or_id"
        elif _banned_in_text(line):
            reason = "preference_dropped:banned_wording"
        elif len(lines) >= MAX_REWORD_PREFERENCES:
            reason = "preference_dropped:over_cap"
        if reason:
            dropped.append(reason)
        else:
            lines.append(line)
    return PreferenceClean(tuple(lines), tuple(dropped), flagged)


@dataclass(frozen=True)
class RewordInput:
    """One fixed plan item handed to the model: its id, its fixed text and its source id."""

    id: str
    text: str
    source_id: str


@dataclass
class RewordValidation:
    texts: dict[str, str] = field(default_factory=dict)
    """id -> accepted text, only for items that passed every check (the text may equal the original)."""
    reasons: dict[str, list[str]] = field(default_factory=dict)
    """id -> reason ids, only for items that failed."""
    reply_problems: list[str] = field(default_factory=list)
    """Whole-reply problems (malformed, unknown, duplicate or missing ids): nothing is accepted."""
    reworded: frozenset[str] = frozenset()
    index: dict[str, int] = field(default_factory=dict)
    lint_events: list[SafetyEvent] = field(default_factory=list)
    lint_hits: int = 0

    @property
    def ok(self) -> bool:
        return not self.reply_problems and not self.reasons


def _negation_dropped(original: str, text: str) -> bool:
    return sum(w in _NEGATORS for w in _words(text)) < sum(w in _NEGATORS for w in _words(original))


def _negation_added(original: str, text: str) -> bool:
    return sum(w in _NEGATORS for w in _words(text)) > sum(w in _NEGATORS for w in _words(original))


def _hedge_problems(original: str, text: str) -> list[str]:
    before, after = set(_words(original)), set(_words(text))
    out: list[str] = []
    for group in _HEDGE_GROUPS:
        if before & group and not after & group:
            out.append("hedge_dropped")
    if _SUBSTITUTION.search(_norm_text(original).casefold()) and not _SUBSTITUTION.search(_norm_text(text).casefold()):
        out.append("hedge_dropped")
    if before & _REFERRAL and not after & _REFERRAL:
        out.append("referral_dropped")
    if bool(before & _MORE) != bool(after & _MORE) or bool(before & _LESS) != bool(after & _LESS):
        out.append("direction_changed")
    if after & (_ABSOLUTES - before):
        out.append("absolute_added")
    return list(dict.fromkeys(out))


def _new_banned_verbs(original: str, text: str) -> list[str]:
    low_text, low_original = _norm_text(text).casefold(), _norm_text(original).casefold()
    return [name for name, p in _BANNED_VERBS if p.search(low_text) and not p.search(low_original)]


def _new_lexicon_terms(original: str, text: str, allowed: str) -> list[str]:
    """`food_added`, `exercise_added` and `time_added` for words the original and the person's own text lack."""
    out: list[str] = []
    for name, lexicon in (("time_added", _TIME), ("food_added", _FOOD), ("exercise_added", _EXERCISE)):
        have = {_term(w, lexicon) for w in _words(allowed) if w.isalpha()}
        if any(t is not None and t not in have for t in (_term(w, lexicon) for w in _words(text) if w.isalpha())):
            out.append(name)
    return out


def _new_content_words(text: str, allowed: str) -> list[str]:
    """Content words that neither the item's own text nor the neutral wording list explain (a heuristic)."""
    known = {_key(w) for w in _words(allowed + " " + _NEUTRAL) if w.isalpha()}
    return [w for w in trace.term_trace_problems(text, allowed + " " + _NEUTRAL) if _key(w) not in known]


def _allergen_problem(original: str, text: str, profile: Any) -> str | None:
    """Fail closed. The person's allergens are checked again on the reworded text; with allergies unknown (or an allergy
    note we could not match) no new food word may appear at all."""
    if not isinstance(profile, plan_gates.AllergenProfile):
        return "allergen_unchecked"
    check = plan_gates.check_allergens(text, profile)
    if not check.safe:
        return "allergen_unchecked" if check.reason == "filter_error" else "allergen"
    if profile.hide_examples:
        before = {_term(w, _FOOD) for w in _words(original)}
        if any(is_food_term(w) and _term(w, _FOOD) not in before for w in _words(text)):
            return "allergen_unchecked"
    return None


def _item_reasons(original: str, raw: str, allowed: str, profile: Any, lint: _Lint) -> list[str]:
    text = _norm_text(raw)
    if not text:
        return ["empty"]
    reasons: list[str] = []
    if injection.strip_invisible(raw) != raw:
        reasons.append("invisible_chars")
    if len(text) > REWORD_LENGTH_FACTOR * len(_norm_text(original)):
        reasons.append("length")
    if trace.unsupported_numbers(text, allowed):
        reasons.append("number_added")
    reasons.extend(_new_lexicon_terms(original, text, allowed))
    if _new_banned_verbs(original, text):
        reasons.append("banned_verb")
    if _negation_dropped(original, text):
        reasons.append("negation_dropped")
    if _negation_added(original, text):
        reasons.append("negation_added")
    reasons.extend(_hedge_problems(original, text))
    if injection.scan_markers(text) and not injection.scan_markers(original):
        reasons.append("instruction_in_output")
    if any(ch in _MARKUP and ch not in original for ch in text):
        reasons.append("markup")
    if _LINK.search(text) and not _LINK.search(original):
        reasons.append("link_in_output")
    if injection.find_secrets(text) or injection.find_phi(text):
        reasons.append("secret_or_id")
    family = lint.check(text, "ask")
    if family:
        reasons.append(f"lint:{family}")
    if any(p.search(text) and not p.search(original) for _l, p in BANNED_TEXT):
        reasons.append("banned_wording")
    problem = _allergen_problem(original, text, profile)
    if problem:
        reasons.append(problem)
    if _new_content_words(text, allowed):
        reasons.append("term_not_in_item")
    return list(dict.fromkeys(reasons))


def validate_plan_reword(
    data: Any, items: Sequence[RewordInput], preferences: Sequence[str], allergens: Any
) -> RewordValidation:
    """Per-item checks of a `plan_reword` reply. A reply whose ids are not exactly the input set is rejected whole."""
    res = RewordValidation(index={i.id: n for n, i in enumerate(items)})
    raw_items = data.get("items") if isinstance(data, Mapping) else None
    if not isinstance(raw_items, list):
        res.reply_problems.append("malformed")
        return res
    parsed: list[tuple[str, str]] = []
    for raw in raw_items:
        if not isinstance(raw, Mapping) or not isinstance(raw.get("id"), str) or not isinstance(raw.get("text"), str):
            res.reply_problems.append("malformed")
            return res
        parsed.append((raw["id"], raw["text"]))
    ids = [i for i, _t in parsed]
    known = {i.id for i in items}
    if any(i not in known for i in ids):
        res.reply_problems.append("unknown_id")
    if len(set(ids)) != len(ids):
        res.reply_problems.append("duplicate_id")
    if known - set(ids):
        res.reply_problems.append("missing_id")
    if res.reply_problems:
        return res
    lint = _Lint()
    by_id = dict(parsed)
    reworded: set[str] = set()
    for inp in items:
        # H10: no licence from preferences. Only the item's own text explains a number, food, exercise or time word.
        # (`preferences` stays in the signature: it shapes order and tone in the prompt, never what is accepted.)
        reasons = _item_reasons(inp.text, by_id[inp.id], inp.text, allergens, lint)
        if reasons:
            res.reasons[inp.id] = reasons
            continue
        res.texts[inp.id] = _norm_text(by_id[inp.id])
        if res.texts[inp.id] != _norm_text(inp.text):
            reworded.add(inp.id)
    res.reworded = frozenset(reworded)
    res.lint_events, res.lint_hits = lint.events, lint.hits
    return res


def plan_reword_problems(res: RewordValidation) -> list[str]:
    """Retry hints for the model: reason ids only, never the user's text or the bad reply."""
    out = [f"reply: {p}" for p in res.reply_problems]
    for ident, reasons in res.reasons.items():
        if not _NO_RETRY.intersection(reasons):  # attack text or an unchecked allergen never earns a hint
            out.extend(f"item {res.index[ident]}: {r}" for r in reasons)
    return out[:8]
