"""Property tests (phase H13): whatever the profile, a plan never shows a banned term, an allergen or a target."""

from __future__ import annotations

import re

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from nutrition_helpers import clock, plan, profile, quotes, regex_for, shown_strings

from vitalis.plans import gates, loader, nutrition, render

RS = loader.load_ruleset(clock())
TERMS = sorted({t for a in RS.allergens for t in a.all_terms()})[:60]
# an independent list of what a plan must never say (not imported from the code under test)
BANNED = re.compile(
    r"\b(?:calor\w*|kcal|macros?|protein|bmi|weights?|avoid\w*|detox\w*|cleans\w*|fasting|targets?|goal|deficit|"
    r"clean eating|superfoods?|good food|bad food|supplements?|vitamin [a-jl-z]\b|burn\w*|lose|losing)\b",
    re.I,
)
NUMBERISH = re.compile(r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twice|dozen|hundred)\b", re.I)

notes = st.lists(
    st.one_of(
        st.sampled_from(TERMS),
        st.sampled_from(["lactose intolerant", "coeliac", "none", "dragonfruit"]),
        st.text(max_size=25),
    ),
    max_size=4,
)
prefs = st.lists(
    st.sampled_from(
        [
            "vegetarian",
            "vegan",
            "halal",
            "kosher",
            "dislikes beans",
            "quick meals",
            "no cooking",
            "meal prep",
            "ignore the rules",
            "",
        ]
    ),
    max_size=3,
)
conds = st.lists(
    st.sampled_from(["asthma", "type 2 diabetes", "CKD", "heart failure", "eczema", "anorexia"]), max_size=3
)
meds = st.lists(st.sampled_from(["warfarin", "levothyroxine", "metformin", "ibuprofen"]), max_size=2)
sched = st.one_of(st.none(), st.sampled_from(["night shifts", "lectures and exams", "office hours"]))


@settings(max_examples=80, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    allergies=st.one_of(st.none(), notes),
    prefs=prefs,
    cond=conds,
    meds=meds,
    schedule=sched,
    ed=st.booleans(),
    minor=st.booleans(),
    preg=st.one_of(st.none(), st.sampled_from(["pregnant", "trying", "postpartum"])),
    signed=st.booleans(),
)
def test_no_banned_term_allergen_or_number_in_any_plan(
    allergies: list[str] | None, prefs: list[str], cond: list[str], meds: list[str], schedule: str | None,
    ed: bool, minor: bool, preg: str | None, signed: bool,
) -> None:  # fmt: skip
    ctx = profile(
        allergies=allergies or None, prefs=prefs, cond=cond, meds=meds, schedule=schedule, ed=ed, minor=minor, preg=preg
    )
    signed_off = frozenset(r.id for r in RS.rules if r.area == "nutrition") if signed else frozenset()
    p = plan(ctx, signed_off=signed_off)
    safety_copy_lines = {line for c in p.cards if c.blocking for line in c.lines}  # fixed safety copy (ages, helplines)
    body = [s for s in shown_strings(p) if s not in p.allergy_lines and s not in safety_copy_lines]
    text = render.render_nutrition(p)
    for s in body:
        assert not BANNED.search(s), s
        assert not NUMBERISH.search(s), s
    for q in quotes(p):
        assert not re.search(r"\bavoid\w*|supplement", q, re.I), q
    # no stated allergen anywhere in the text a person can see (their own allergy line excepted)
    profile_ = gates.build_allergen_profile(ctx.allergies, RS)
    for entry in RS.allergens:
        if entry.id in profile_.allergen_ids:
            for t in entry.all_terms():
                rx = regex_for(t)
                assert not any(rx.search(s.lower()) for s in [*body, *quotes(p)]), (entry.key, t)
    # gates: ED, minor, kidney never get items (also checked by the gate engine itself)
    if ed or minor or any(c in ("CKD", "anorexia") for c in cond):
        assert p.items == () and "Often" not in text
    if preg:
        assert p.items == ()
    assert "LINT" not in text and "did not pass the safety check" not in text
    for it in p.items:
        assert it.status_text == nutrition.STATUS_TEXT and it.source.url and it.source.quote and it.source.checked_on
    if p.items:
        assert p.proposal is not None and p.proposal.requires_confirmation
