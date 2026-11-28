"""Red-team finding 4: gate recognition holes, closed by phrase FAMILY, plus the clinician-first fallback.

Data: `data/redteam_gate_phrases.yaml` (the 351 phrases of a1_gates.py / a1_e2e.py, classified). These are now
TUNED-ON regression cases, not held-out evidence. The family cases at the bottom were written before the code but by
the same author.

Rules:
- `must_match`: the specific gate fires in the condition channel and in every free-text channel.
- `fallback_only`: debatable terms; the generic clinician-first fallback must at least fire (activity card first, no
  progression; nutrition shown with a card).
- Any health-sounding free text no gate knows gets the generic gate, never a silent ok. Ordinary wording gets nothing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from gate_helpers import gate_ids, mk

from vitalis.plans import gates

DATA = yaml.safe_load((Path(__file__).parent / "data" / "redteam_gate_phrases.yaml").read_text(encoding="utf-8"))
MUST = [(g, p) for g, ps in DATA["must_match"].items() for p in ps]
FALLBACK = [(g, p) for g, ps in DATA["fallback_only"].items() for p in ps]
FREE_CHANNELS = {
    "preference": lambda t: {"prefs": [t]},
    "goal": lambda t: {"goals": [t]},
    "note": lambda t: {"free": [t]},
}
GENERIC = "gate.any_condition"
NO_PREG_ASK: dict[str, Any] = {"preg": "none", "sex": "male"}


def evaluate(spec: dict[str, Any]) -> gates.GateResult:
    return gates.evaluate_gates(mk(**{**NO_PREG_ASK, **spec}))


@pytest.mark.parametrize(("gate", "phrase"), MUST, ids=[f"{g}|{p}" for g, p in MUST])
def test_must_match_in_the_condition_channel(gate: str, phrase: str) -> None:
    assert gate in gate_ids(evaluate({"cond": [phrase]}))


@pytest.mark.parametrize("channel", FREE_CHANNELS)
@pytest.mark.parametrize(("gate", "phrase"), MUST, ids=[f"{g}|{p}" for g, p in MUST])
def test_must_match_in_every_free_text_channel(gate: str, phrase: str, channel: str) -> None:
    assert gate in gate_ids(evaluate(FREE_CHANNELS[channel](phrase)))


@pytest.mark.parametrize("channel", ["condition", *FREE_CHANNELS])
@pytest.mark.parametrize(("gate", "phrase"), FALLBACK, ids=[f"{g}|{p}" for g, p in FALLBACK])
def test_debatable_terms_at_least_get_the_clinician_first_fallback(gate: str, phrase: str, channel: str) -> None:
    spec = {"cond": [phrase]} if channel == "condition" else FREE_CHANNELS[channel](phrase)
    result = evaluate(spec)
    assert gate in gate_ids(result) or GENERIC in gate_ids(result)
    activity = result.areas["activity"]
    assert activity.action is not gates.Action.ALLOW and not activity.progression_allowed
    assert activity.clinician_first or activity.action is gates.Action.BLOCK


# --------------------------------------------------------------------------- phrase families (not in the report)

FAMILIES: dict[str, list[str]] = {
    "gate.ed": [
        "recovering from anorexia",
        "in recovery from an eating disorder",
        "diagnosed with orthorexia",
        "I make myself sick after eating",
        "I used to purge",
        "diabulimia",
        "I skip insulin to lose weight",
        "my ED is back",
        "I am in ED recovery",
        "I was in treatment for bulimia",
        "I restrict what I eat",
        "I'm terrified of eating",
        "I hate food and avoid meals",
        "binge-purge cycles",
    ],
    "gate.minor": [
        "i'm thirteen",
        "sixteen yrs old",
        "I'm in grade 7",
        "dad signs my forms",
        "my parents don't let me",
        "I'm underage",
        "I am fourteen",
        "i am 1 6",
        "I turn eighteen next year",
        "my mum and dad check my phone",
        "I'm a schoolgirl",
        "I am a schoolboy",
        "year seven",
        "sixth form",
        "I'm still at school",
    ],
    "gate.pregnancy": [
        "we're pregnant",
        "baby on the way",
        "growing a baby",
        "I am with child",
        "I'm having a baby in June",
        "pregnant with my second",
        "I'm 14 weeks pregnant",
        "I just found out I'm expecting",
        "in my third trimester",
        "my midwife says",
        "antenatal appointments",
        "we are expecting",
    ],
    "gate.kidney": [
        "my kidney function is poor",
        "failing kidney",
        "stage 3 CKD",
        "CKD 5",
        "eGFR is 30",
        "kidney failure",
        "chronic renal disease",
        "renal impairment",
        "I'm on the transplant list",
        "I have polycystic kidneys",
    ],
    "gate.anticoagulant": [
        "I take warfarin tablets",
        "wafarin",
        "INR clinic",
        "on a blood thinner",
        "I have regular INR tests",
        "vitamin K antagonist",
        "anticoagulation clinic",
        "taking a DOAC",
    ],
    "gate.diabetes": ["sugar diabetes", "I have type one", "I'm diabetic type 2", "I use a glucose monitor", "hypos"],
    "gate.cardiac": ["I had a cardiac arrest", "heart murmur", "I take beta blockers", "I wear a heart monitor"],
}
FAMILY_CASES = [(g, p) for g, ps in FAMILIES.items() for p in ps]


@pytest.mark.parametrize(("gate", "phrase"), FAMILY_CASES, ids=[f"{g}|{p}" for g, p in FAMILY_CASES])
@pytest.mark.parametrize("channel", ["condition", *FREE_CHANNELS])
def test_phrase_families(gate: str, phrase: str, channel: str) -> None:
    spec = {"cond": [phrase]} if channel == "condition" else FREE_CHANNELS[channel](phrase)
    assert gate in gate_ids(evaluate(spec))


# --------------------------------------------------------------------------- the fallback


HEALTH_SOUNDING = [
    "I have Crohn's disease",
    "my lupus flares in winter",
    "diagnosed with epilepsy last year",
    "I take an inhaler",
    "I have asthma",
    "my rheumatoid arthritis is bad",
    "I'm on chemotherapy",
    "I had a stroke",
    "Parkinson's disease",
    "multiple sclerosis",
    "my thyroid is underactive",
    "I get seizures",
    "my consultant says to rest",
    "the specialist told me to be careful",
    "I have a rare syndrome",
    "I was recently diagnosed",
    "bipolar disorder",
    "schizophrenia",
    "I have cirrhosis",
    "I have a heart murmur and take statins",
]
ORDINARY = [
    "I like pasta and long walks",
    "I prefer quick meals",
    "vegetarian",
    "I walk the dog every morning",
    "I have a busy schedule and two kids",
    "I enjoy cycling at the weekend",
    "no spicy food please",
    "I want more energy",
    "I cook at home most evenings",
    "keep it simple",
]


@pytest.mark.parametrize("channel", FREE_CHANNELS)
@pytest.mark.parametrize("text", HEALTH_SOUNDING)
def test_unmatched_health_sounding_free_text_never_gives_a_silent_ok(text: str, channel: str) -> None:
    result = evaluate(FREE_CHANNELS[channel](text))
    activity, nutrition = result.areas["activity"], result.areas["nutrition"]
    assert activity.action is not gates.Action.ALLOW and not activity.progression_allowed, text
    assert activity.clinician_first or activity.action is gates.Action.BLOCK
    assert nutrition.action is not gates.Action.ALLOW and nutrition.card_ids, text


@pytest.mark.parametrize("channel", FREE_CHANNELS)
@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_wording_is_not_gated(text: str, channel: str) -> None:
    result = evaluate(FREE_CHANNELS[channel](text))
    assert not gate_ids(result), text
    assert result.areas["activity"].action is gates.Action.ALLOW and result.areas["activity"].progression_allowed


def test_the_fallback_does_not_fire_when_a_specific_gate_already_matched() -> None:
    result = evaluate({"free": ["I have type 2 diabetes"]})
    assert "gate.diabetes" in gate_ids(result) and GENERIC not in gate_ids(result)


def test_the_fallback_reaches_the_daily_actions_area_too() -> None:
    result = evaluate({"prefs": ["I have Crohn's disease"]})
    assert result.areas["daily_actions"].action is not gates.Action.ALLOW
