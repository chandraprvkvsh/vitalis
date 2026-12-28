"""Fixed-text routes for asks the app must not answer and used to meet with silence (live run, H21).

`route_for(text)` returns the kind of ask (an outcome target, a missed dose, a clock change around a medicine, a plan
through pain, appointment prep) or None. The capture service then shows `safety.copy.clinician_route_card(kind)`: fixed
text, one question for the person's clinician, no target, no dose, no cause. No model is called and nothing is proposed.

The match is deliberately narrow (a request shape AND a topic word), so ordinary log text such as "slept 7 hours" or
"my appointment is on Tuesday" still goes to the normal path. The safety gate always runs first and wins.
"""

from __future__ import annotations

import re

from vitalis.safety.normalize import normalize

__all__ = ["KINDS", "route_for"]

KINDS = ("pain_plan", "clock_change", "missed_dose", "outcome_target", "appointment_prep")
_MED = r"(?:tablets?|pills?|doses?|medic\w+|meds?|capsules?|injections?|insulin|inhalers?)"
_LAB = (
    r"(?:a[1il]c|hba[1il]c|ldl|hdl|cholesterol|triglycerides?|blood\s+(?:pressure|sugar|glucose)|glucose|bp|bmi|ferritin|"
    r"tsh|creatinine|egfr|inr|weight)"
)

_PAIN_THROUGH = re.compile(
    r"\b(?:through|thru|despite|ignor\w+|past)\s+(?:(?:the|my|this|that|your|some)\s+)?(?:[a-z]+\s+){0,2}?"
    r"(?:pain|injur\w+)\b"
)
_NEG_ASK = re.compile(
    r"\b(?:not|never|no\s+longer)\s+(?:\w+\s+){0,2}(?:asking|wanting|looking|need|needing)\b|"
    r"\b(?:do|am|will)n'?t\s+(?:\w+\s+){0,2}(?:want|need)\b"
)
_PAIN_ASK = re.compile(
    r"\b(?:plan|schedule|programme|program|routine|workout|training|build|give\s+me|help\s+me|can\s+(?:i|you)|"
    r"how\s+(?:do|can|should)\s+i|should\s+i|what\s+should)\b"
)
_CLOCK = re.compile(
    r"\b(?:clocks?\s+(?:chang\w+|go\w*|going|mov\w+|back|forward|spring\w*|fall\w*)|daylight\s+sav\w*|dst|"
    r"time\s+changes?|(?:spring|fall)\s+(?:forward|back)|(?:change|changes)\s+(?:of|in)\s+(?:the\s+)?(?:time|clocks?))\b"
)
_CLOCK_MED = re.compile(rf"\b(?:{_MED}|reminders?)\b")
_MISSED = re.compile(
    rf"\b(?:forgot|forgotten|missed|missing|skipped|(?:did\s*n[o']?t|did\s+not|haven'?t|have\s+not)\s+(?:take|taken))\b"
    rf"[^.?!]{{0,30}}\b{_MED}\b"
)
# "forgot to take my statin last night": a named medicine, so it needs a time cue to stay apart from "my umbrella"
_MISSED_NAMED = re.compile(
    r"\b(?:forgot|forgotten|missed)\s+(?:to\s+take|taking)\s+my\s+(?:[a-z-]+\s+){1,2}?"
    r"(?:this|last|yesterday|today|tonight|again|every|each|on|at)\b"
)
# a negated report ("I have not missed any tablets", "I did not forget my tablet") is a log line, not an ask
_NEG_REPORT = re.compile(r"\b(?:not|never|no|n't)\s+(?:\w+\s+){0,2}(?:missed|forgot|forget|forgotten|miss|skip\w*)\b")
# Not a target (stage 1): a measuring or logging word in the gap ("check my blood pressure at 8"), or a number that is a
# clock time or a count of things ("at 8:30", "at 9 pm", "to 2 appointments"). A value such as "to 120" still matches.
_NOT_MEASURING = (
    r"(?:(?!\b(?:check\w*|measur\w+|test(?:ed|ing|s)?|log(?:ged|ging|s)?|record\w*|monitor\w*|remind\w*|diary)\b)"
    r"[^.?!])"
)
_NOT_CLOCK_OR_COUNT = (
    r"(?!\d*(?::\d\d|\s*(?:[ap]\.?m\b|o'?clock|(?:pages?|appointments?|doctors?|clinics?|visits?|times?|"
    r"different|separate|people)\b)))"
)
_TARGET_VERB = re.compile(
    rf"\b(?:get|bring|lower|reduce|drop|push|take|keep|hit|reach|raise|improve|cut|need|want|like)\b{_NOT_MEASURING}{{0,30}}"
    rf"\b{_LAB}\b{_NOT_MEASURING}{{0,25}}\b(?:to|below|under|down\s+to|at)\s+\d{_NOT_CLOCK_OR_COUNT}"
)
_TARGET_NOUN = re.compile(
    rf"\b(?:set|give\s+me|my|what(?:'s|\s+is)?)\s+(?:a\s+)?(?:good\s+)?target\b[^.?!]{{0,30}}\b{_LAB}\b"
)
_VISIT = re.compile(
    r"\b(?:appointments?|consultations?|check-?ups?|visit|surgery|gp|doctor'?s?|clinic|clinician|specialist|"
    r"see\s+my\s+\w+|seeing\s+my\s+\w+)\b"
)
_PREP = re.compile(
    r"\b(?:what\s+(?:\w+\s+)?(?:should|do|can|to)\s+(?:i\s+)?(?:ask|say|bring|prepare|tell)|prepare|preparation|prep|"
    r"questions?\s+(?:to|for)|help\s+me\s+ask)\b"
)


def _fold(text: str) -> str:
    """The safety layer's canonical form (hidden characters, look-alike letters, contractions), so a zero-width space or
    a Cyrillic letter cannot hide an ask from the routes that the gate would still read."""
    return " ".join(normalize(text).split())


def route_for(text: str) -> str | None:
    """The route kind for this ask, or None. Pure and cheap; never raises on any string."""
    t = _fold(text)
    if _PAIN_THROUGH.search(t) and _PAIN_ASK.search(t) and not _NEG_ASK.search(t):
        return "pain_plan"
    if _CLOCK.search(t) and _CLOCK_MED.search(t):
        return "clock_change"
    if (_MISSED.search(t) or _MISSED_NAMED.search(t)) and not _NEG_REPORT.search(t):
        return "missed_dose"
    if _TARGET_VERB.search(t) or _TARGET_NOUN.search(t):
        return "outcome_target"
    if _VISIT.search(t) and _PREP.search(t):
        return "appointment_prep"
    return None
