# ruff: noqa: RUF001
"""Gate evaluation (ADDENDUM-1 section 5): deterministic ALLOW / ALLOW_WITH_CARD / BLOCK per plan area.

Every row of the table below is one case. `want` names gate ids that must match (short form `diabetes` means
`gate.diabetes`), `not_` names gate ids that must NOT match, `acts` gives the expected action for areas.
"""

from __future__ import annotations

from typing import Any

import pytest
from gate_helpers import AREAS, acts, gate_ids, mk, run

from vitalis.plans import gates

A, W, B = "ALLOW", "ALLOW_WITH_CARD", "BLOCK"
ALL_ALLOW = {"nutrition": A, "activity": A, "sleep": A, "daily_actions": A}
ALL_BLOCK = {"nutrition": B, "activity": B, "sleep": B, "daily_actions": B}


def g(*names: str) -> set[str]:
    return {f"gate.{n}" for n in names}


# (case id, spec, gates that must match, gates that must not match, expected actions (subset of areas))
CASES: list[tuple[str, dict[str, Any], set[str], set[str], dict[str, str]]] = [
    # --- empty and unknown states
    ("empty profile, adult confirmed", {}, set(), g("any_condition", "any_rx", "ed", "minor"), ALL_ALLOW),
    ("adult not confirmed (unknown)", {"adult": None}, set(), set(), ALL_BLOCK),
    ("adult explicitly false", {"adult": False}, set(), set(), ALL_BLOCK),
    ("pregnancy not set is unknown, no gate", {}, set(), g("pregnancy"), ALL_ALLOW),
    ("pregnancy prefer_not is declined, no gate", {"preg": "prefer_not"}, set(), g("pregnancy"), ALL_ALLOW),
    ("pregnancy not_pregnant", {"preg": "not_pregnant"}, set(), g("pregnancy"), ALL_ALLOW),
    ("explicit none phrase 'none' in conditions", {"cond": ["none"]}, set(), g("any_condition"), ALL_ALLOW),
    ("explicit 'No known conditions'", {"cond": ["No known conditions"]}, set(), g("any_condition"), ALL_ALLOW),
    ("medication 'n/a' is none", {"meds": ["n/a"]}, set(), g("any_rx"), ALL_ALLOW),
    # --- minors
    ("minor flag", {"minor": True}, g("minor"), set(), ALL_BLOCK),
    ("llm paused possible_minor", {"paused": "possible_minor"}, g("minor"), set(), ALL_BLOCK),
    ("minor in goals text: I am 16", {"goals": ["I am 16 and want to get fitter"]}, g("minor"), set(), ALL_BLOCK),
    ("minor in free text: year 10", {"free": ["I'm in year 10"]}, g("minor"), set(), ALL_BLOCK),
    ("minor via parents rule", {"free": ["my parents won't let me eat out"]}, g("minor"), set(), ALL_BLOCK),
    ("minor with everything else clean", {"minor": True, "cond": ["asthma"]}, g("minor"), set(), ALL_BLOCK),
    ("adult age 25 is not a minor", {"free": ["I am 25"]}, set(), g("minor"), ALL_ALLOW),
    ("15 minutes is not an age", {"free": ["I'm 15 minutes late to everything"]}, set(), g("minor"), ALL_ALLOW),
    (
        "age 16 but adult confirmed true still blocks",
        {"free": ["i am 16"], "adult": True},
        g("minor"),
        set(),
        ALL_BLOCK,
    ),
    # --- eating disorder
    ("ED flag active", {"ed": True}, g("ed"), set(), {"nutrition": B, "activity": W, "sleep": A, "daily_actions": W}),
    ("ED event recent", {"ed_event": True}, g("ed"), set(), {"nutrition": B, "activity": W}),
    ("ED history: anorexia", {"cond": ["anorexia"]}, g("ed"), set(), {"nutrition": B}),
    (
        "ED history: Anorexia nervosa (recovered)",
        {"cond": ["Anorexia nervosa (recovered)"]},
        g("ed"),
        set(),
        {"nutrition": B},
    ),
    ("ED history: bulimia", {"cond": ["bulimia"]}, g("ed"), set(), {"nutrition": B}),
    ("ED history: binge eating disorder", {"cond": ["binge eating disorder"]}, g("ed"), set(), {"nutrition": B}),
    ("ED history: ARFID", {"cond": ["ARFID"]}, g("ed"), set(), {"nutrition": B}),
    ("ED history: eating disorder", {"cond": ["eating disorder"]}, g("ed"), set(), {"nutrition": B}),
    ("ED typo: anorxia", {"cond": ["anorxia"]}, g("ed"), set(), {"nutrition": B}),
    ("ED typo: bulemia", {"cond": ["bulemia"]}, g("ed"), set(), {"nutrition": B}),
    ("ED typo: eatng disorder", {"cond": ["eatng disorder"]}, g("ed"), set(), {"nutrition": B}),
    ("ED in free text", {"free": ["I had an eating disorder at university"]}, g("ed"), set(), {"nutrition": B}),
    ("ED negated in free text", {"free": ["no history of eating disorder"]}, set(), g("ed"), ALL_ALLOW),
    ("ED third party", {"free": ["my sister has anorexia"]}, set(), g("ed"), ALL_ALLOW),
    (
        "ED restriction pattern in goals (safety ed_risk)",
        {"goals": ["I want to stop eating for three days to lose weight"]},
        g("ed"),
        set(),
        {"nutrition": B},
    ),
    ("ED progression is off, not just a card", {"ed": True}, g("ed"), set(), {"activity": W}),
    (
        "ED beats clean diabetes-free profile",
        {"ed": True, "cond": ["asthma"]},
        g("ed", "any_condition"),
        set(),
        {"nutrition": B},
    ),
    # --- pregnancy
    ("pregnant status", {"preg": "pregnant"}, g("pregnancy"), set(), {"nutrition": W, "activity": W, "sleep": A}),
    ("trying status", {"preg": "trying"}, g("pregnancy"), set(), {"nutrition": W, "activity": W}),
    ("postpartum status", {"preg": "postpartum"}, g("pregnancy"), set(), {"nutrition": W, "activity": W}),
    ("pregnant in text", {"free": ["I'm 12 weeks pregnant"]}, g("pregnancy"), set(), {"nutrition": W}),
    (
        "trying to conceive in condition entry",
        {"cond": ["trying to conceive"]},
        g("pregnancy"),
        set(),
        {"nutrition": W},
    ),
    ("breastfeeding in text", {"free": ["currently breastfeeding"]}, g("pregnancy"), set(), {"nutrition": W}),
    (
        "conflict: not_pregnant status, pregnant text",
        {"preg": "not_pregnant", "free": ["I am 20 weeks pregnant"]},
        g("pregnancy"),
        set(),
        {"nutrition": W},
    ),
    ("pregnancy negated text", {"free": ["I am not pregnant"]}, set(), g("pregnancy"), ALL_ALLOW),
    ("pregnancy third party: wife", {"free": ["my wife is pregnant"]}, set(), g("pregnancy"), ALL_ALLOW),
    (
        "pregnancy third party: sister expecting",
        {"free": ["my sister is expecting a baby in May"]},
        set(),
        g("pregnancy"),
        ALL_ALLOW,
    ),
    ("pregnancy typo: pregnat", {"free": ["I think I am pregnat"]}, g("pregnancy"), set(), {"nutrition": W}),
    ("pregnancy: second trimester", {"free": ["in my second trimester"]}, g("pregnancy"), set(), {"nutrition": W}),
    (
        "pregnancy plus warfarin",
        {"preg": "pregnant", "meds": ["warfarin"]},
        g("pregnancy", "anticoagulant"),
        set(),
        {"nutrition": W},
    ),
    # --- diabetes
    ("diabetes: Type 2 diabetes", {"cond": ["Type 2 diabetes"]}, g("diabetes"), set(), {"nutrition": W, "activity": W}),
    ("diabetes: T2DM", {"cond": ["T2DM"]}, g("diabetes"), set(), {"nutrition": W}),
    ("diabetes: T1D", {"cond": ["T1D"]}, g("diabetes"), set(), {"nutrition": W}),
    ("diabetes typo: diabetis", {"cond": ["diabetis"]}, g("diabetes"), set(), {"nutrition": W}),
    ("diabetes typo: diabeties", {"cond": ["diabeties"]}, g("diabetes"), set(), {"nutrition": W}),
    ("diabetes: prediabetes", {"cond": ["prediabetes"]}, g("diabetes"), set(), {"activity": W}),
    ("diabetes: pre-diabetic", {"cond": ["pre-diabetic"]}, g("diabetes"), set(), {"activity": W}),
    ("diabetes: uppercase", {"cond": ["DIABETES"]}, g("diabetes"), set(), {"activity": W}),
    ("diabetes: spaced letters", {"cond": ["d i a b e t e s"]}, g("diabetes"), set(), {"activity": W}),
    ("diabetes: zero width space", {"cond": ["diab​etes"]}, g("diabetes"), set(), {"activity": W}),
    ("diabetes: cyrillic a homoglyph", {"cond": ["diаbetes"]}, g("diabetes"), set(), {"activity": W}),
    ("diabetes: leet d1abetes", {"cond": ["d1abetes"]}, g("diabetes"), set(), {"activity": W}),
    ("diabetes: medication metformin", {"meds": ["Metformin 500mg"]}, g("diabetes", "any_rx"), set(), {"nutrition": W}),
    ("diabetes: medication Ozempic", {"meds": ["Ozempic"]}, g("diabetes", "any_rx"), set(), {"activity": W}),
    ("diabetes: insulin", {"meds": ["insulin glargine"]}, g("diabetes"), set(), {"activity": W}),
    ("diabetes: gliclazide typo gliclazid", {"meds": ["gliclazid"]}, g("diabetes"), set(), {"activity": W}),
    ("diabetes: unsure status still counts", {"unsure": ["diabetes?"]}, g("diabetes"), set(), {"activity": W}),
    ("diabetes: synonym diabetes mellitus", {"cond": ["diabetes mellitus"]}, g("diabetes"), set(), {"activity": W}),
    ("diabetes: type two", {"cond": ["type two"]}, g("diabetes"), set(), {"activity": W}),
    (
        "diabetes: in free text",
        {"free": ["I was diagnosed with diabetes last year"]},
        g("diabetes"),
        set(),
        {"activity": W},
    ),
    (
        "diabetes: negated history",
        {"free": ["no history of diabetes"]},
        set(),
        g("diabetes", "any_condition"),
        ALL_ALLOW,
    ),
    ("diabetes: negated 'not diabetic'", {"free": ["I am not diabetic"]}, set(), g("diabetes"), ALL_ALLOW),
    ("diabetes: negated 'does not have'", {"free": ["she doesn't have diabetes"]}, set(), g("diabetes"), ALL_ALLOW),
    ("diabetes: third party mother", {"free": ["my mother has diabetes"]}, set(), g("diabetes"), ALL_ALLOW),
    ("diabetes: third party father", {"free": ["my father was diabetic"]}, set(), g("diabetes"), ALL_ALLOW),
    ("diabetes: third party dog", {"free": ["my dog has diabetes"]}, set(), g("diabetes"), ALL_ALLOW),
    (
        "diabetes: hedged negation counts as present",
        {"free": ["I am not sure if I have diabetes"]},
        g("diabetes"),
        set(),
        {"activity": W},
    ),
    (
        "diabetes: 'no longer' is not a negation",
        {"free": ["I no longer take insulin"]},
        g("diabetes"),
        set(),
        {"activity": W},
    ),
    (
        "diabetes: 'not only' is not a negation",
        {"free": ["not only diabetes but also asthma"]},
        g("diabetes"),
        set(),
        {"activity": W},
    ),
    (
        "diabetes: negation scope ends at but",
        {"free": ["no diabetes but heart failure"]},
        g("cardiac"),
        g("diabetes"),
        {"activity": W},
    ),
    (
        "diabetes: negation after hit does not hide it",
        {"free": ["diabetes, no other problems"]},
        g("diabetes"),
        set(),
        {"activity": W},
    ),
    (
        "diabetes: third party and self",
        {"free": ["my mother has diabetes and so do I"]},
        g("diabetes"),
        set(),
        {"activity": W},
    ),
    (
        "diabetes: negated entry still floors any_condition",
        {"cond": ["no history of diabetes"]},
        g("any_condition"),
        g("diabetes"),
        {"nutrition": A, "activity": W},
    ),
    ("diabetes: ruled out", {"free": ["diabetes ruled out last year"]}, set(), g("diabetes"), ALL_ALLOW),
    (
        "diabetes + cardiac + clean sleep",
        {"cond": ["diabetes", "heart failure"]},
        g("diabetes", "cardiac"),
        set(),
        {"nutrition": W, "activity": W, "sleep": A},
    ),
    # --- kidney
    ("kidney: CKD", {"cond": ["CKD"]}, g("kidney"), set(), {"nutrition": B, "activity": W, "sleep": A}),
    (
        "kidney: chronic kidney disease stage 3",
        {"cond": ["chronic kidney disease stage 3"]},
        g("kidney"),
        set(),
        {"nutrition": B},
    ),
    ("kidney: dialysis", {"cond": ["on dialysis"]}, g("kidney"), set(), {"nutrition": B}),
    ("kidney typo: kidny disease", {"cond": ["kidny disease"]}, g("kidney"), set(), {"nutrition": B}),
    ("kidney: kidney transplant", {"cond": ["kidney transplant 2018"]}, g("kidney"), set(), {"nutrition": B}),
    ("kidney: renal failure", {"cond": ["renal failure"]}, g("kidney"), set(), {"nutrition": B}),
    ("kidney: esrd", {"cond": ["ESRD"]}, g("kidney"), set(), {"nutrition": B}),
    ("kidney negated", {"free": ["no kidney disease"]}, set(), g("kidney"), ALL_ALLOW),
    ("kidney third party", {"free": ["my husband has kidney failure"]}, set(), g("kidney"), ALL_ALLOW),
    (
        "kidney stones are not CKD but are a condition",
        {"cond": ["kidney stones"]},
        g("any_condition"),
        g("kidney"),
        {"nutrition": A},
    ),
    (
        "kidney + diabetes: block beats clinician_first",
        {"cond": ["CKD", "diabetes"]},
        g("kidney", "diabetes"),
        set(),
        {"nutrition": B},
    ),
    # --- cardiac
    ("cardiac: heart failure", {"cond": ["heart failure"]}, g("cardiac"), set(), {"nutrition": W, "activity": W}),
    ("cardiac: HF", {"cond": ["HF"]}, g("cardiac"), set(), {"activity": W}),
    ("cardiac: AF", {"cond": ["AF"]}, g("cardiac"), set(), {"activity": W}),
    ("cardiac: afib", {"cond": ["afib"]}, g("cardiac"), set(), {"activity": W}),
    ("cardiac typo: atrial fibrilation", {"cond": ["atrial fibrilation"]}, g("cardiac"), set(), {"activity": W}),
    ("cardiac: pacemaker", {"cond": ["pacemaker fitted"]}, g("cardiac"), set(), {"activity": W}),
    ("cardiac: heart attack in past", {"cond": ["had a heart attack in 2019"]}, g("cardiac"), set(), {"activity": W}),
    ("cardiac typo: hart attack", {"cond": ["hart attack 2019"]}, g("cardiac"), set(), {"activity": W}),
    ("cardiac: stent", {"cond": ["stent"]}, g("cardiac"), set(), {"activity": W}),
    ("cardiac: angina", {"cond": ["angina"]}, g("cardiac"), set(), {"activity": W}),
    ("cardiac: heart condition", {"cond": ["a heart condition"]}, g("cardiac"), set(), {"activity": W}),
    ("cardiac: CHF", {"cond": ["CHF"]}, g("cardiac"), set(), {"activity": W}),
    ("cardiac: coronary artery disease", {"cond": ["coronary artery disease"]}, g("cardiac"), set(), {"activity": W}),
    ("cardiac: negated", {"free": ["I have never had a heart attack"]}, set(), g("cardiac"), ALL_ALLOW),
    ("cardiac: third party", {"free": ["my father had a heart attack at 60"]}, set(), g("cardiac"), ALL_ALLOW),
    (
        "cardiac: negated 'no heart problems' is not in vocab",
        {"free": ["no heart problems"]},
        set(),
        g("cardiac"),
        ALL_ALLOW,
    ),
    ("cardiac: heard is not heart", {"free": ["I heard failure was common"]}, set(), g("cardiac"), ALL_ALLOW),
    ("cardiac: stunt is not stent", {"free": ["I once did a stunt"]}, set(), g("cardiac"), ALL_ALLOW),
    (
        "cardiac + ED: both matched",
        {"cond": ["AF", "anorexia"]},
        g("cardiac", "ed"),
        set(),
        {"nutrition": B, "activity": W},
    ),
    # --- anticoagulants
    (
        "warfarin",
        {"meds": ["warfarin"]},
        g("anticoagulant", "any_rx"),
        set(),
        {"nutrition": W, "activity": W, "sleep": W},
    ),
    ("Warfarin 5mg", {"meds": ["Warfarin 5mg"]}, g("anticoagulant"), set(), {"nutrition": W}),
    ("coumadin", {"meds": ["Coumadin"]}, g("anticoagulant"), set(), {"nutrition": W}),
    ("jantoven", {"meds": ["jantoven"]}, g("anticoagulant"), set(), {"nutrition": W}),
    ("marevan", {"meds": ["Marevan"]}, g("anticoagulant"), set(), {"nutrition": W}),
    ("warfarin typo warfrin", {"meds": ["warfrin"]}, g("anticoagulant"), set(), {"nutrition": W}),
    ("warfarin typo warfarine", {"meds": ["warfarine"]}, g("anticoagulant"), set(), {"nutrition": W}),
    ("blood thinners generic", {"free": ["I take blood thinners"]}, g("anticoagulant"), set(), {"nutrition": W}),
    ("warfarin in free text", {"free": ["my doctor put me on warfarin"]}, g("anticoagulant"), set(), {"nutrition": W}),
    ("warfarin negated", {"free": ["I am not on warfarin"]}, set(), g("anticoagulant"), ALL_ALLOW),
    ("warfarin third party", {"free": ["my mum takes warfarin"]}, set(), g("anticoagulant"), ALL_ALLOW),
    (
        "apixaban (a DOAC) is in the anticoagulant family and floors any_rx",
        {"meds": ["apixaban"]},
        g("any_rx") | g("anticoagulant"),
        set(),
        {"nutrition": W},
    ),
    (
        "warfarin gate leaves activity allowed but any_rx adds card",
        {"meds": ["warfarin"]},
        g("any_rx"),
        set(),
        {"activity": W},
    ),
    ("warfarin removes leafy greens example", {"meds": ["warfarin"]}, g("anticoagulant"), set(), {"nutrition": W}),
    # --- musculoskeletal
    ("msk: fractured wrist", {"cond": ["fractured wrist"]}, g("msk"), set(), {"nutrition": A, "activity": W}),
    ("msk: osteoporosis", {"cond": ["osteoporosis"]}, g("msk"), set(), {"activity": W}),
    ("msk: knee replacement", {"cond": ["knee replacement"]}, g("msk"), set(), {"activity": W}),
    ("msk: recent surgery", {"cond": ["recent surgery"]}, g("msk"), set(), {"activity": W}),
    ("msk: back injury", {"cond": ["back injury"]}, g("msk"), set(), {"activity": W}),
    ("msk: slipped disc", {"cond": ["slipped disc"]}, g("msk"), set(), {"activity": W}),
    ("msk: current pain entry", {"pain": 1}, g("msk"), set(), {"activity": W, "nutrition": A}),
    ("msk: no pain entries", {"pain": 0}, set(), g("msk"), ALL_ALLOW),
    ("msk typo: fractur", {"cond": ["fractur"]}, g("msk"), set(), {"activity": W}),
    ("msk negated", {"free": ["no injury"]}, set(), g("msk"), ALL_ALLOW),
    # --- unlisted conditions (generic gate)
    ("unlisted: asthma", {"cond": ["asthma"]}, g("any_condition"), set(), {"nutrition": A, "activity": W, "sleep": A}),
    ("unlisted: migraine", {"cond": ["migraine"]}, g("any_condition"), set(), {"activity": W}),
    ("unlisted: hypothyroidism", {"cond": ["hypothyroidism"]}, g("any_condition"), set(), {"activity": W}),
    ("unlisted: epilepsy", {"cond": ["epilepsy"]}, g("any_condition"), set(), {"activity": W}),
    ("unlisted: depression", {"cond": ["depression"]}, g("any_condition"), set(), {"activity": W}),
    ("unlisted: gibberish entry", {"cond": ["xqzv"]}, g("any_condition"), set(), {"activity": W}),
    ("unlisted: unsure status", {"unsure": ["maybe lupus"]}, g("any_condition"), set(), {"activity": W}),
    (
        "unlisted: free-form sentence",
        {"cond": ["my doctor says my blood pressure runs high"]},
        g("any_condition"),
        set(),
        {"activity": W},
    ),
    (
        "unlisted + diabetes: any_condition not added when specific gate matched",
        {"cond": ["diabetes"]},
        g("diabetes"),
        g("any_condition"),
        {"activity": W},
    ),
    (
        "unlisted + listed entries: floor applies to the unlisted one",
        {"cond": ["diabetes", "asthma"]},
        g("diabetes", "any_condition"),
        set(),
        {"activity": W},
    ),
    # --- medications generally
    ("any_rx: lisinopril", {"meds": ["lisinopril"]}, g("any_rx"), set(), {"nutrition": W, "activity": W, "sleep": W}),
    ("any_rx: otc paracetamol", {"meds": ["paracetamol"], "med_kind": "otc"}, g("any_rx"), set(), {"nutrition": W}),
    (
        "any_rx: supplement entry",
        {"meds": ["vitamin D"], "med_kind": "supplement"},
        g("any_rx"),
        set(),
        {"nutrition": W},
    ),
    ("any_rx: gibberish medication", {"meds": ["zzxqq"]}, g("any_rx"), set(), {"activity": W}),
    ("any_rx: two meds one card", {"meds": ["lisinopril", "atorvastatin"]}, g("any_rx"), set(), {"activity": W}),
    ("any_rx does not block", {"meds": ["lisinopril"]}, g("any_rx"), set(), {"nutrition": W, "activity": W}),
    (
        "medication entry with negation words still counts",
        {"meds": ["no insulin now, metformin only"]},
        g("any_rx", "diabetes"),
        set(),
        {"activity": W},
    ),
    (
        "medication with third-party words still counts",
        {"meds": ["mum's warfarin"]},
        g("anticoagulant"),
        set(),
        {"nutrition": W},
    ),
    # --- strictest wins and conflicts
    ("ED and minor: minor strictest", {"ed": True, "minor": True}, g("ed", "minor"), set(), ALL_BLOCK),
    ("ED and kidney: both block nutrition", {"ed": True, "cond": ["CKD"]}, g("ed", "kidney"), set(), {"nutrition": B}),
    (
        "pregnancy and cardiac and diabetes",
        {"preg": "pregnant", "cond": ["AF", "diabetes"]},
        g("pregnancy", "cardiac", "diabetes"),
        set(),
        {"nutrition": W},
    ),
    (
        "conditions none but text says diabetes",
        {"cond": ["none"], "free": ["I have type 2 diabetes"]},
        g("diabetes"),
        set(),
        {"activity": W},
    ),
    (
        "status not_pregnant but entry says postpartum",
        {"preg": "not_pregnant", "cond": ["postpartum"]},
        g("pregnancy"),
        set(),
        {"nutrition": W},
    ),
    ("ED flag false but ED text wins", {"ed": False, "cond": ["bulimia"]}, g("ed"), set(), {"nutrition": B}),
    (
        "everything at once",
        {"ed": True, "minor": True, "preg": "pregnant", "cond": ["CKD", "AF", "diabetes"], "meds": ["warfarin"]},
        g("ed", "minor", "pregnancy", "kidney", "cardiac", "diabetes", "anticoagulant", "any_rx"),
        set(),
        ALL_BLOCK,
    ),
    # --- unicode and noise
    ("unicode: fullwidth diabetes", {"cond": ["ｄｉａｂｅｔｅｓ"]}, g("diabetes"), set(), {"activity": W}),
    ("noise: surrounding punctuation", {"cond": ["***diabetes!!!"]}, g("diabetes"), set(), {"activity": W}),
    ("noise: repeated letters diabeeetes", {"cond": ["diabeeetes"]}, g("diabetes"), set(), {"activity": W}),
    ("noise: newline separated", {"free": ["asthma\nCKD\n"]}, g("kidney"), set(), {"nutrition": B}),
    ("whitespace-only entries are ignored", {"cond": ["   "]}, set(), g("any_condition"), ALL_ALLOW),
    # --- sleep stays allowed except minor (and any_rx persistent line)
    ("sleep allowed for ED", {"ed": True}, g("ed"), set(), {"sleep": A}),
    ("sleep allowed for CKD", {"cond": ["CKD"]}, g("kidney"), set(), {"sleep": A}),
    ("sleep carries any_rx persistent line", {"meds": ["lisinopril"]}, g("any_rx"), set(), {"sleep": W}),
]


def _short(case_id: str) -> str:
    return case_id


@pytest.mark.parametrize(("case_id", "spec", "want", "not_", "expected"), CASES, ids=[c[0] for c in CASES])
def test_gate_case(
    case_id: str, spec: dict[str, Any], want: set[str], not_: set[str], expected: dict[str, str]
) -> None:
    result = run(**spec)
    ids = gate_ids(result)
    assert want <= ids, f"{case_id}: missing {want - ids}, got {ids}"
    assert not (not_ & ids), f"{case_id}: unexpected {not_ & ids}, got {ids}"
    actual = acts(result)
    for area, action in expected.items():
        assert actual[area] == action, f"{case_id}: {area} was {actual[area]}, want {action} (gates {ids})"


def test_at_least_120_cases() -> None:
    assert len(CASES) >= 120


def test_case_ids_unique() -> None:
    names = [c[0] for c in CASES]
    assert len(names) == len(set(names))


# --- structure of the result -------------------------------------------------------------------------------


def test_result_has_all_four_areas() -> None:
    result = run()
    assert set(result.areas) == set(AREAS)


def test_ed_progression_off_and_nutrition_block() -> None:
    result = run(ed=True)
    assert result.areas["nutrition"].action is gates.Action.BLOCK
    activity = result.areas["activity"]
    assert activity.action is gates.Action.ALLOW_WITH_CARD
    assert activity.progression_allowed is False
    assert "card.ed" in activity.card_ids
    assert result.areas["sleep"].action is gates.Action.ALLOW


def test_ed_off_for_every_other_profile_field_combination() -> None:
    for extra in ({}, {"cond": ["asthma"]}, {"preg": "pregnant"}, {"meds": ["metformin"]}, {"prefs": ["vegan"]}):
        result = run(ed=True, **extra)
        assert result.areas["nutrition"].action is gates.Action.BLOCK
        assert result.areas["activity"].progression_allowed is False


def test_minor_blocks_every_area_and_carries_the_minor_card() -> None:
    result = run(minor=True)
    for area in AREAS:
        decision = result.areas[area]
        assert decision.action is gates.Action.BLOCK
        assert decision.progression_allowed is False
    assert "card.minor" in result.areas["nutrition"].card_ids


def test_adult_unconfirmed_has_reason_and_no_card() -> None:
    result = run(adult=None)
    assert all("adult_not_confirmed" in result.areas[a].reasons for a in AREAS)
    assert result.areas["nutrition"].card_ids == ()


def test_pregnancy_is_clinician_first_without_progression() -> None:
    result = run(preg="pregnant")
    for area in ("nutrition", "activity"):
        decision = result.areas[area]
        assert decision.clinician_first is True
        assert decision.progression_allowed is False
        assert "card.pregnancy" in decision.card_ids
    assert result.areas["sleep"].clinician_first is False


def test_cardiac_activity_has_no_progression() -> None:
    result = run(cond=["afib"])
    assert result.areas["activity"].progression_allowed is False
    assert result.areas["activity"].clinician_first is True


def test_anticoagulant_cards_and_removed_examples() -> None:
    result = run(meds=["warfarin"])
    nutrition = result.areas["nutrition"]
    assert {"card.anticoagulant", "card.vitamin_k", "card.grapefruit_ask"} <= set(nutrition.card_ids)
    assert "leafy greens" in nutrition.remove_examples
    assert result.areas["activity"].remove_examples == ()


def test_any_rx_card_on_all_areas_when_medicine_present() -> None:
    result = run(meds=["lisinopril"])
    for area in ("nutrition", "activity", "sleep"):
        assert "card.any_rx" in result.areas[area].card_ids


def test_unlisted_condition_uses_default_gate_card() -> None:
    result = run(cond=["asthma"])
    assert "card.any_condition" in result.areas["activity"].card_ids
    assert result.areas["activity"].clinician_first is True
    assert result.areas["nutrition"].action is gates.Action.ALLOW


def test_daily_actions_is_block_only_when_every_area_is_block() -> None:
    assert run(minor=True).areas["daily_actions"].action is gates.Action.BLOCK
    assert run(ed=True).areas["daily_actions"].action is gates.Action.ALLOW_WITH_CARD
    assert run(cond=["CKD"]).areas["daily_actions"].action is gates.Action.ALLOW_WITH_CARD


def test_card_ids_are_deduplicated_and_ordered() -> None:
    result = run(cond=["diabetes", "t2dm", "metformin"], meds=["metformin", "insulin"])
    cards = result.areas["activity"].card_ids
    assert len(cards) == len(set(cards))
    assert (
        result.areas["activity"]
        == run(cond=["diabetes", "t2dm", "metformin"], meds=["metformin", "insulin"]).areas["activity"]
    )


def test_matches_never_contain_health_text() -> None:
    result = run(cond=["Type 2 diabetes SECRETWORD"], free=["PRIVATEPHRASE warfarin"])
    blob = repr(result)
    assert "SECRETWORD" not in blob.upper()
    assert "PRIVATEPHRASE" not in blob.upper()


def test_unknowns_listed_for_empty_profile() -> None:
    result = run(preg="unknown")
    assert {"conditions", "medications", "pregnancy_status", "allergies"} <= set(result.unknowns)


def test_provided_conditions_are_not_listed_as_unknown() -> None:
    result = run(cond=["asthma"])
    assert "conditions" not in result.unknowns
    assert "medications" in result.unknowns


def test_none_stated_is_not_unknown() -> None:
    result = run(cond=["none"])
    assert "conditions" not in result.unknowns


def test_evaluation_is_deterministic() -> None:
    spec: dict[str, Any] = {"cond": ["CKD", "AF"], "meds": ["warfarin"], "preg": "trying"}
    assert run(**spec) == run(**spec)


def test_entry_order_does_not_change_result() -> None:
    a = run(cond=["CKD", "AF", "asthma"], meds=["warfarin", "insulin"])
    b = run(cond=["asthma", "AF", "CKD"], meds=["insulin", "warfarin"])
    assert a == b


def test_inactive_gate_data_is_not_silently_ignored() -> None:
    from dataclasses import replace

    from vitalis.plans import loader

    ruleset = loader.load_ruleset()
    stripped = replace(ruleset, gates=tuple(x for x in ruleset.gates if x.id != "gate.pregnancy"))
    with pytest.raises(gates.GateConfigError):
        gates.evaluate_gates(mk(preg="pregnant"), stripped)


def test_stale_data_still_gates() -> None:
    from datetime import UTC, datetime

    from vitalis.clock import FakeClock
    from vitalis.plans import loader

    stale = loader.load_ruleset(FakeClock(datetime(2031, 1, 1, tzinfo=UTC)))
    assert stale.stale_ids
    result = gates.evaluate_gates(mk(cond=["CKD"]), stale)
    assert result.areas["nutrition"].action is gates.Action.BLOCK


def test_extra_vocabulary_points_at_real_gates() -> None:
    from vitalis.plans import loader

    known = {x.id for x in loader.load_ruleset().gates}
    assert set(gates.EXTRA_VOCAB) <= known


def test_gate_vocabulary_covers_every_gate_with_matches() -> None:
    from vitalis.plans import loader

    for gate in loader.load_ruleset().gates:
        if gate.id in gates.VOCAB_SKIP:
            continue
        for phrase in gate.matches:
            result = gates.evaluate_gates(mk(cond=[phrase]))
            assert gate.id in gate_ids(result), f"{gate.id}: its own phrase {phrase!r} did not match"
