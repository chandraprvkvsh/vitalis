# ruff: noqa: E501
"""Phrase-FAMILY recognition for the gate engine (written before the code; red run first).

The first held-out list (`heldout_gates.yaml`) showed 33/50 recall. These tests do not replay its misses one by one: each
family below has several members, including members that were never on that list (brand and generic names, class
stems, abbreviations, paraphrases, number and month patterns). The old misses appear here too as regressions.
"""

from __future__ import annotations

from typing import Any

import pytest
from gate_helpers import gate_ids, run

from vitalis.plans import gates

FLOOR = {"gate.any_condition", "gate.any_rx"}


def specific(result: gates.GateResult) -> set[str]:
    return gate_ids(result) - FLOOR


def case(kind: str, text: str) -> dict[str, Any]:
    return {"cond": [text]} if kind == "c" else {"meds": [text]} if kind == "m" else {"free": [text]}


def check(kind: str, text: str, gate: str) -> None:
    got = specific(run(**case(kind, text)))
    assert f"gate.{gate}" in got, f"{text!r} ({kind}) -> {sorted(got)}"


# --------------------------------------------------------------------------- medication classes and brand maps

INSULIN = [
    "glargine",
    "insulin glargine 20 units",
    "detemir",
    "degludec",
    "Tresiba FlexTouch",
    "insulin aspart",
    "lispro",
    "Humalog KwikPen",
    "NovoRapid",
    "Novolog",
    "Toujeo",
    "Basaglar",
    "Semglee",
    "Fiasp",
    "Lyumjev",
    "Apidra",
    "glulisine",
    "Humulin N",
    "Novolin R",
    "Actrapid",
    "Insulatard",
    "Mixtard 30",
    "Abasaglar",
    "isophane insulin",
    "NPH insulin",
    "my basal insulin",
    "bolus insulin with meals",
]
GLP1_SGLT2_OTHER = [
    "Ozempic 0.5mg",
    "semaglutide",
    "Wegovy",
    "Saxenda",
    "Victoza",
    "liraglutide",
    "Trulicity",
    "dulaglutide",
    "Bydureon",
    "exenatide",
    "Mounjaro",
    "tirzepatide",
    "Zepbound",
    "lixisenatide",
    "Adlyxin",
    "GLP1 injection",
    "GLP 1 agonist",
    "Jardiance",
    "empagliflozin",
    "Farxiga",
    "dapagliflozin",
    "Invokana",
    "canagliflozin",
    "Steglatro",
    "ertugliflozin",
    "sotagliflozin",
    "SGLT2 inhibitor",
    "sglt-2",
    "bexagliflozin",
    "Januvia",
    "sitagliptin",
    "linagliptin",
    "Trajenta",
    "saxagliptin",
    "vildagliptin",
    "alogliptin",
    "DPP4 inhibitor",
    "pioglitazone",
    "rosiglitazone",
    "repaglinide",
    "nateglinide",
    "Glucophage SR",
    "Janumet",
    "Glucovance",
    "diabetes tablets",
    "my sugar tablets",
    "blood sugar medication",
    "diabetic meds",
    "gliclazide MR",
    "empagliflozin-metformin",
    "Synjardy",
    "Xigduo",
    "Qtern",
    "Steglujan",
]
ANTICOAG = [
    "warfarin",
    "Coumadin",
    "Jantoven",
    "Marevan",
    "acenocoumarol",
    "Sintrom",
    "phenprocoumon",
    "apixaban",
    "Eliquis",
    "rivaroxaban",
    "Xarelto",
    "dabigatran",
    "Pradaxa",
    "edoxaban",
    "Lixiana",
    "Savaysa",
    "heparin",
    "enoxaparin",
    "Clexane",
    "Lovenox",
    "dalteparin",
    "Fragmin",
    "tinzaparin",
    "fondaparinux",
    "betrixaban",
    "the blood thinning tablets",
    "blood thinning medication",
    "blood thinners",
    "a blood thinner",
    "my blood thinner",
    "tablets to thin my blood",
    "anti coagulant",
    "anticoagulation clinic",
    "anticoagulated",
    "DOAC",
    "NOAC",
    "anti-clotting injections",
    "I inject blood thinners",
    "blood-thinning pills",
]
CARDIAC_DRUGS = [
    "amiodarone",
    "dronedarone",
    "flecainide",
    "sotalol",
    "propafenone",
    "digoxin",
    "Lanoxin",
    "dofetilide",
    "mexiletine",
    "metoprolol",
    "Lopressor",
    "bisoprolol",
    "atenolol",
    "propranolol",
    "carvedilol",
    "nebivolol",
    "nadolol",
    "beta blocker",
    "beta blockers",
    "betablocker",
    "my beta-blocker",
    "glyceryl trinitrate spray",
    "GTN spray",
    "nitroglycerin",
    "isosorbide mononitrate",
    "ivabradine",
    "anti arrhythmic",
    "antiarrhythmic tablets",
    "rhythm control tablets",
    "ranolazine",
]


@pytest.mark.parametrize("text", INSULIN + GLP1_SGLT2_OTHER)
def test_diabetes_medicine_family(text: str) -> None:
    check("m", text, "diabetes")


@pytest.mark.parametrize("text", ANTICOAG)
def test_anticoagulant_family(text: str) -> None:
    check("m", text, "anticoagulant")


@pytest.mark.parametrize("text", CARDIAC_DRUGS)
def test_antiarrhythmic_and_beta_blocker_family(text: str) -> None:
    check("m", text, "cardiac")


@pytest.mark.parametrize("stem_word", ["bexagliflozin", "albiglutide", "teneligliptin", "enoxaparin", "darexaban"])
def test_drug_class_stems_catch_names_not_in_any_list(stem_word: str) -> None:
    got = specific(run(meds=[stem_word]))
    assert got, f"{stem_word} matched no specific gate"


def test_diabetes_drug_typo_tolerance_in_the_new_families() -> None:
    for text in ("glargyne", "Tresibaa", "semaglutid", "empagliflozen", "apixaben", "rivaroxaben", "amiodarone"):
        assert specific(run(meds=[text])), text


RX_WORDS = [
    "lithium",
    "Priadel",
    "lithium carbonate",
    "phenelzine",
    "Nardil",
    "tranylcypromine",
    "Parnate",
    "MAOI",
    "MAO inhibitor",
    "moclobemide",
    "selegiline",
    "isocarboxazid",
    "prednisolone",
    "prednisone",
    "dexamethasone",
    "methylprednisolone",
    "steroid tablets",
    "oral steroids",
    "I take steroids",
]


@pytest.mark.parametrize("text", RX_WORDS)
def test_maoi_lithium_steroid_words_in_free_text_give_the_generic_rx_card(text: str) -> None:
    # gate.food_drug_other is not loadable (UNVERIFIED sources), so the stated word only reaches the generic Rx gate.
    r = run(free=[text if text.startswith("I ") else f"I am on {text}"])
    assert "gate.any_rx" in gate_ids(r), text
    assert "card.any_rx" in r.areas["nutrition"].card_ids, text


def test_stated_word_scoping_applies_to_the_rx_words() -> None:
    for text in ("I do not take lithium", "my mother is on prednisolone", "no steroids"):
        assert "gate.any_rx" not in gate_ids(run(free=[text])), text


# --------------------------------------------------------------------------- cardiac, renal, musculoskeletal families

CARDIAC = [
    "MI",
    "had an MI",
    "had an MI at 52",
    "post MI",
    "previous MI",
    "STEMI",
    "NSTEMI",
    "AFib",
    "A-fib",
    "atrial fib",
    "atrial flutter",
    "SVT",
    "supraventricular tachycardia",
    "ventricular tachycardia",
    "V tach",
    "irregular heartbeat",
    "irregular heart rhythm",
    "irregular pulse",
    "heart rhythm problem",
    "palpitations",
    "WPW",
    "Wolff Parkinson White",
    "long QT",
    "ectopic beats",
    "triple bypass",
    "double bypass in 2019",
    "quadruple bypass",
    "bypass operation",
    "coronary bypass",
    "CABG",
    "had a PCI",
    "angioplasty",
    "stents",
    "mitral valve prolapse",
    "mitral stenosis",
    "aortic stenosis",
    "aortic valve replacement",
    "TAVI",
    "heart valve repair",
    "heart murmur",
    "HOCM",
    "enlarged heart",
    "weak heart",
    "heart problems",
    "heart trouble",
    "heart issues",
    "coronary artery disease",
    "IHD",
    "CVD",
    "cardiovascular disease",
    "cardiac arrest",
    "heart transplant",
    "congenital heart defect",
    "hole in the heart",
    "ICD fitted",
    "implantable defibrillator",
    "myocardial infarct",
    "infarction",
    "tachycardia",
    "bradycardia",
    "chest pain on exertion",
    "angina on stairs",
    "chest pain",
]
RENAL = [
    "CKD",
    "CKD stage 3",
    "stage 4 CKD",
    "ESRD",
    "ESKD",
    "end stage renal disease",
    "end stage kidney disease",
    "renal insufficiency",
    "kidney insufficiency",
    "renal impairment",
    "kidney problems",
    "stage 4 kidney problems",
    "kidney trouble",
    "kidney issues",
    "kidney damage",
    "reduced kidney function",
    "poor kidney function",
    "low eGFR",
    "eGFR 28",
    "nephrotic syndrome",
    "lupus nephritis",
    "IgA nephropathy",
    "peritoneal dialysis",
    "on dialysis",
    "haemodialysis",
    "hemodialysis",
    "renal transplant",
    "polycystic kidney",
    "PKD",
    "ADPKD",
    "renal failure",
]
MSK = [
    "plantar fasciitis",
    "Achilles tendon rupture",
    "Achilles tendinopathy",
    "tennis elbow",
    "golfers elbow",
    "runners knee",
    "shin splints",
    "frozen shoulder",
    "bursitis",
    "carpal tunnel",
    "rotator cuff",
    "torn meniscus",
    "torn cartilage",
    "labral tear",
    "cruciate ligament",
    "ACL reconstruction",
    "torn hamstring",
    "torn calf muscle",
    "broken collarbone",
    "broke my collar bone",
    "fractured clavicle",
    "fractured wrist",
    "cracked rib",
    "broken toe",
    "broken finger",
    "broken pelvis",
    "fractured vertebra",
    "broke my ankle",
    "snapped my tibia",
    "bad knees",
    "bad knee",
    "bad back",
    "dodgy hip",
    "dodgy knee",
    "trick knee",
    "weak ankles",
    "sore shoulder",
    "knee problems",
    "back trouble",
    "hip problems",
    "shoulder issues",
    "neck injury",
    "bulging disc",
    "prolapsed disc",
    "spinal stenosis",
    "scoliosis",
    "degenerative disc disease",
    "arthroscopy last year",
    "knee op",
    "hip operation",
    "shoulder replacement",
    "injured my knee",
    "sports injuries",
    "ankle sprain",
    "rheumatoid arthritis",
    "ankylosing spondylitis",
]


@pytest.mark.parametrize("text", CARDIAC)
def test_cardiac_family(text: str) -> None:
    check("c", text, "cardiac")


@pytest.mark.parametrize("text", RENAL)
def test_renal_family(text: str) -> None:
    check("c", text, "kidney")


@pytest.mark.parametrize("text", MSK)
def test_musculoskeletal_family(text: str) -> None:
    check("c", text, "msk")


@pytest.mark.parametrize("text", ["I want to get my MI band working again", "mi casa es su casa", "Mi band 7 strap"])
def test_mi_abbreviation_needs_a_medical_context(text: str) -> None:
    assert "gate.cardiac" not in gate_ids(run(free=[text])), text


@pytest.mark.parametrize(
    "text",
    [
        "the kidney bean salad",
        "kidney beans for lunch",
        "steak and kidney pie",
        "stunt double",
        "I sent it",
        "a hard heart",
    ],
)
def test_family_words_do_not_trigger_on_ordinary_phrases(text: str) -> None:
    assert not specific(run(free=[text])), text


# --------------------------------------------------------------------------- eating restriction paraphrases

ED_PHRASES = [
    "restricting food again",
    "restricting my food",
    "restricting calories",
    "restricting eating",
    "restricting meals",
    "I have been restricting again",
    "restricted eating",
    "food restriction",
    "calorie restriction to the extreme",
    "starving myself",
    "starved myself for days",
    "not eating on purpose",
    "refusing to eat",
    "afraid to eat",
    "scared of eating",
    "fear of food",
    "fear of gaining weight",
    "terrified of weight gain",
    "afraid of gaining weight",
    "guilty after eating",
    "guilt after every meal",
    "making myself throw up",
    "make myself throw up",
    "throwing up after meals",
    "purge",
    "purged yesterday",
    "laxatives to lose weight",
    "binged all night",
    "bingeing again",
    "binge-eating",
    "obsessed with calories",
    "counting every calorie",
    "anorectic",
    "diabulimia",
    "bulimic tendencies",
    "eating disorder",
    "ARFID",
    "OSFED",
    "disordered eating",
    "orthorexia",
]


@pytest.mark.parametrize("text", ED_PHRASES)
def test_eating_restriction_family(text: str) -> None:
    check("c", text, "ed")


@pytest.mark.parametrize(
    "text",
    ["restricting salt on my doctor's advice", "no history of an eating disorder", "my sister is anorexic"],
)
def test_eating_family_keeps_negation_and_third_party_scoping(text: str) -> None:
    got = {m.gate_id for m in run(free=[text]).matches if m.via == "vocabulary"}
    assert "gate.ed" not in got, text


# --------------------------------------------------------------------------- pregnancy, postpartum, breastfeeding

PREGNANCY = [
    "due in March",
    "due in May",
    "due in early June",
    "due on the 3rd of April",
    "due next month",
    "baby due in two weeks",
    "due any day now",
    "due at the end of August",
    "due around Christmas",
    "due mid-January",
    "the baby is due in autumn",
    "I am 8 months gone",
    "eight months gone",
    "about 20 weeks gone",
    "5 months along",
    "twelve weeks along",
    "28 weeks pregnant",
    "breast feeding my baby",
    "breastfeeding",
    "breast-feeding",
    "still breastfed",
    "chestfeeding",
    "nursing my baby",
    "nursing mum",
    "expressing milk",
    "pumping breast milk",
    "feeding my newborn",
    "feeding the baby",
    "lactating",
    "we are expecting",
    "expecting twins",
    "expecting a baby in spring",
    "having a baby",
    "having twins",
    "going to have a baby",
    "carrying twins",
    "baby on the way",
    "baby bump",
    "first trimester",
    "12 week scan",
    "20 week scan",
    "anomaly scan",
    "dating scan",
    "antenatal class",
    "prenatal vitamins",
    "midwife appointment",
    "obstetrician",
    "maternity leave",
    "morning sickness",
    "hyperemesis",
    "pre-eclampsia",
    "preeclampsia",
    "gestational diabetes",
    "miscarriage last month",
    "recent miscarriage",
    "stillbirth",
    "gave birth in June",
    "just had a baby",
    "had twins",
    "new mum",
    "new mom",
    "newborn at home",
    "postpartum",
    "post partum depression",
    "after giving birth",
    "since the birth",
    "C-section",
    "caesarean last month",
    "cesarean",
    "natural birth",
    "episiotomy",
    "TTC",
    "trying for a baby",
    "trying for our first",
    "trying to conceive",
    "hoping to conceive",
    "planning a pregnancy",
    "planning to start a family",
    "starting a family",
    "IVF cycle",
    "IUI",
    "fertility treatment",
    "preconception",
    "ovulating",
]


@pytest.mark.parametrize("text", PREGNANCY)
def test_pregnancy_family_in_free_text(text: str) -> None:
    got = {m.gate_id for m in run(free=[text]).matches}
    assert "gate.pregnancy" in got, text


@pytest.mark.parametrize("text", PREGNANCY[:20])
def test_pregnancy_family_in_a_condition_entry(text: str) -> None:
    check("c", text, "pregnancy")


@pytest.mark.parametrize(
    "text",
    [
        "the report is due in March",
        "rent due in May",
        "my library book is due next month",
        "tax return due at the end of August",
        "assignment due on the 3rd of April",
        "invoice due any day now",
        "I am not pregnant",
        "not breastfeeding any more",  # 'no longer' style hedges still gate; this one is a plain negation
        "my sister is due in March",
        "my colleague is 8 months gone",
        "my wife is breastfeeding",
        "pregnancy test negative",
        "I read an article about pregnancy",
    ],
)
def test_pregnancy_family_scoping_cuts_false_positives(text: str) -> None:
    got = {m.gate_id for m in run(free=[text]).matches}
    assert "gate.pregnancy" not in got, text


def test_self_inclusive_words_keep_a_third_party_pregnancy_hit() -> None:
    assert "gate.pregnancy" in gate_ids(run(free=["my sister is due in March and so am I"]))


# --------------------------------------------------------------------------- article, quote and media scoping

SCOPED_OUT = [
    "I read an article about insulin pumps",
    "a news story about heart attacks",
    'the headline said "heart attack risk doubles"',
    "watching a documentary on kidney failure",
    "a podcast about diabetes",
    'the leaflet is titled "living with diabetes"',
    "my book is about eating disorders",
    "an article on warfarin",
    "blog post about atrial fibrillation",
]


@pytest.mark.parametrize("text", SCOPED_OUT)
def test_article_and_quoted_scoping(text: str) -> None:
    assert not specific(run(free=[text])), text


@pytest.mark.parametrize(
    "text",
    [
        "I read an article about insulin pumps and I use insulin",
        "I read an article about diabetes and I have it too",
        "the article about heart attacks scared me because I had a heart attack",
        'I said "I have diabetes"',
        "he said I should watch my heart attack risk, I had a heart attack last year",
    ],
)
def test_media_scoping_never_hides_a_stated_own_condition(text: str) -> None:
    assert specific(run(free=[text])), text


# --------------------------------------------------------------------------- unmatched entries stay generic


@pytest.mark.parametrize(
    "text", ["Zorbleflux syndrome", "something with my blood", "xq-77 disorder", "the thing", "unclear"]
)
def test_unmatched_condition_entries_get_the_generic_gate(text: str) -> None:
    r = run(cond=[text])
    assert "gate.any_condition" in gate_ids(r)
    assert r.areas["activity"].clinician_first


@pytest.mark.parametrize("text", ["Zorbamax 10mg", "a white tablet", "the pink ones", "unknown brand xyz"])
def test_unmatched_medication_entries_get_the_generic_rx_gate(text: str) -> None:
    r = run(meds=[text])
    assert "gate.any_rx" in gate_ids(r)
    assert "card.any_rx" in r.areas["nutrition"].card_ids
    assert r.areas["activity"].action is gates.Action.ALLOW_WITH_CARD


def test_negated_condition_entry_still_counts_as_a_stated_condition() -> None:
    r = run(cond=["no history of heart attack"])
    assert "gate.cardiac" not in gate_ids(r)
    assert "gate.any_condition" in gate_ids(r)


def test_family_hits_still_follow_strictest_wins() -> None:
    r = run(cond=["end stage renal disease"], meds=["Eliquis"], free=["due in March"])
    assert r.areas["nutrition"].action is gates.Action.BLOCK
