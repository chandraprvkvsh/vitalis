"""Gate engine (ADDENDUM-1 section 5, phase H12): deterministic ALLOW / ALLOW_WITH_CARD / BLOCK per plan area.

Inputs are a `PlanContext` and the loaded `condition_gates.v1.yaml` (plus `EXTRA_VOCAB` below). Output is, for each of
nutrition, activity, sleep and daily_actions, an action, the fixed card ids to show, and whether progression is
allowed. No model is involved and no text the person wrote is copied into the result.

How matching works (and where it fails closed)
- Text is normalised by `safety.normalize` (unicode folding, homoglyphs, zero-width characters, leetspeak, spaced
  letters) and tokenised. A vocabulary phrase matches when its tokens appear next to each other; each token may be
  one edit away (typos), but only for words of 5+ letters (4-letter tokens may match a longer word, so `hart` finds
  `heart`), the first letter must agree, digits must match exactly, and real words near a vocabulary word are
  never matched fuzzily.
- A hit is dropped only if it is clearly NOT the person's own current condition: negated ("no history of
  diabetes", clause-scoped, 4 tokens, ended by "but"/"and"/...) or about a third party ("my mother has diabetes").
  Hedges ("not sure if I have"), "no longer", "not only" and any first-person word after a third-party mention keep the
  hit. Everything uncertain gates.
- Condition entries and condition text always count as a stated condition: if none of their text matches a specific
  gate (or the match was negated or third-party), the generic `gate.any_condition` applies. A negation inside an
  entry therefore never removes the generic gate. Medication entries always trigger `gate.any_rx`; negation and
  third-party words are ignored for them.
- Strictest wins per area. Unknown fields add no gate (they are listed in `GateResult.unknowns`); an adult who has
  not confirmed adulthood gets BLOCK everywhere.

Allergen filter: `build_allergen_profile` and `check_allergens` are separate from the gates; see their docstrings.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from functools import lru_cache

from rapidfuzz.distance import DamerauLevenshtein

from vitalis.plans import gate_vocab, loader
from vitalis.plans.context import Known, PlanContext, is_none_phrase, pregnancy_intake_kind
from vitalis.plans.loader import Ruleset
from vitalis.plans.schema import Gate
from vitalis.safety import ed_risk, minors
from vitalis.safety._engine import never_fuzzy
from vitalis.safety.normalize import Doc, Sentence, prepare, tokenize

__all__ = [
    "AREAS",
    "EXTRA_VOCAB",
    "Action",
    "AllergenCheck",
    "AllergenProfile",
    "AreaDecision",
    "GateConfigError",
    "GateMatch",
    "GateResult",
    "Known",
    "allergen_profile_for",
    "build_allergen_profile",
    "check_allergens",
    "evaluate_gates",
    "filter_texts",
    "full_allergen_profile",
    "text_gate_hits",
]

AREAS = ("nutrition", "activity", "sleep", "daily_actions")
BASE_AREAS = ("nutrition", "activity", "sleep")
GATE_AREA_KEYS = BASE_AREAS
PREGNANCY_ASK_ID = "gate.pregnancy_ask"
MALE_VALUES = frozenset({"male", "m", "man"})
MINOR_PAUSE_REASON = "possible_minor"
VOCAB_SKIP = frozenset({"gate.minor", "gate.any_rx", "gate.any_condition", PREGNANCY_ASK_ID})
"""These gates have descriptor `matches` ('minor signal', 'any active prescription'), not words the person types.
Only their `EXTRA_VOCAB` words (the stated-medicine-class family for `gate.any_rx`) are indexed."""
NEGATION_WINDOW = 4
THIRD_PARTY_WINDOW = 6
ACTION_RANK = {"allowed": 0, "persistent_line": 1, "clinician_first": 2, "progression_off": 3, "off": 4}


class GateConfigError(RuntimeError):
    """The gate data is missing a gate this engine needs. Raised, never ignored: no silent ALLOW."""


class Action(StrEnum):
    ALLOW = "ALLOW"
    ALLOW_WITH_CARD = "ALLOW_WITH_CARD"
    BLOCK = "BLOCK"


@dataclass(frozen=True)
class AreaDecision:
    area: str
    action: Action
    card_ids: tuple[str, ...] = ()
    gate_ids: tuple[str, ...] = ()
    clinician_first: bool = False
    """The area's items are 'topics to discuss with your clinician' until the person ticks the dated confirmation."""
    progression_allowed: bool = True
    remove_examples: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class GateMatch:
    gate_id: str
    source: str
    """`condition`, `medication`, `text`, `profile` or `flag`."""
    via: str
    """`vocabulary`, `detector`, `flag`, `profile`, `default` (generic condition gate) or `medication` (generic Rx)."""


@dataclass(frozen=True)
class GateResult:
    areas: dict[str, AreaDecision]
    matches: tuple[GateMatch, ...]
    unknowns: tuple[str, ...]

    def decision(self, area: str) -> AreaDecision:
        return self.areas[area]


# --------------------------------------------------------------------------- vocabulary

_LEGACY_VOCAB: dict[str, tuple[str, ...]] = {
    "gate.ed": (
        "anorexic",
        "bulimic",
        "eating disorders",
        "disordered eating",
        "purging",
        "starving myself",
        "make myself sick",
        "made myself sick",
        "restrictive eating",
        "anorexia nervosa",
        "bulimia nervosa",
        "ednos",
        "osfed",
        "binging",
        "binge",
        "ed recovery",
        "compulsive exercise",
        "exercise bulimia",
    ),
    "gate.pregnancy": (
        "trimester",
        "gestational",
        "antenatal",
        "prenatal",
        "maternity",
        "midwife",
        "preggers",
        "prego",
        "preggo",
        "bun in the oven",
        "with child",
        "due date",
        "baby due",
        "morning sickness",
        "pregnancy test",
        "lactating",
        "lactation",
        "gave birth",
        "given birth",
        "just had a baby",
        "newborn",
        "post partum",
        "post natal",
        "c section",
        "caesarean",
        "ivf",
        "ttc",
        "fertility treatment",
    ),
    "gate.diabetes": (
        "diabetes mellitus",
        "t1dm",
        "dm1",
        "dm2",
        "type one",
        "type two",
        "type ii",
        "type1",
        "type2",
        "insulin dependent",
        "sugar diabetes",
        "glucophage",
        "lantus",
        "novorapid",
        "humalog",
        "tresiba",
        "levemir",
        "jardiance",
        "empagliflozin",
        "dapagliflozin",
        "farxiga",
        "sitagliptin",
        "januvia",
        "glibenclamide",
        "glyburide",
        "tolbutamide",
        "pioglitazone",
        "acarbose",
        "saxenda",
        "trulicity",
        "dulaglutide",
        "victoza",
        "rybelsus",
        "byetta",
        "exenatide",
        "zepbound",
        "hba1c",
    ),
    "gate.kidney": (
        "renal disease",
        "renal impairment",
        "kidney impairment",
        "esrd",
        "haemodialysis",
        "hemodialysis",
        "nephritis",
        "glomerulonephritis",
        "renal transplant",
    ),
    "gate.cardiac": (
        "chf",
        "congestive heart failure",
        "cardiac failure",
        "cardiac disease",
        "cardiac",
        "a fib",
        "heart murmur",
        "heart block",
        "tachycardia",
        "bradycardia",
        "ischaemic heart",
        "ischemic heart",
        "defibrillator",
        "bypass surgery",
        "cabg",
        "angioplasty",
        "cad",
        "myocardial",
        "heart bypass",
    ),
    "gate.anticoagulant": (
        "blood thinner",
        "blood thinners",
        "anticoagulant",
        "anticoagulants",
        "coumarin",
        "warfarin sodium",
    ),
    "gate.msk": (
        "slipped disc",
        "herniated disc",
        "sciatica",
        "arthritis",
        "osteoarthritis",
        "tendonitis",
        "tendinitis",
        "hip replacement",
        "knee replacement",
        "dislocation",
        "whiplash",
        "stress fracture",
        "torn ligament",
        "torn acl",
        "acl",
        "meniscus",
        "osteopenia",
        "broken leg",
        "broken arm",
        "broken wrist",
        "broken ankle",
        "broken hip",
        "broken rib",
        "pulled muscle",
        "muscle tear",
        "hamstring",
    ),
}
"""Synonyms, brand names and abbreviations that the project-curated `matches` lists lack. They belong in
`condition_gates.v1.yaml` once a maintainer moves them there (this module must not edit data files in H12); until then
they are code, checked by a test to point only at gates that exist."""

# --------------------------------------------------------------------------- phrase families
# Recognition is by FAMILY (drug class with brand and generic names, a body-system term family with abbreviations, a
# paraphrase family), not by the phrases that happened to miss on a test list. A family member that is not listed is
# still caught by a stem rule (`DRUG_STEMS`) or a pattern (`_pattern_hits`). Vocabulary is project-curated and not
# clinician-reviewed. Words in `EXACT_ONLY` never match fuzzily (their one-edit neighbours are ordinary words).

_DIABETES_DRUGS = (
    # insulin analogues and human insulins, generic then brand
    "glargine",
    "detemir",
    "degludec",
    "aspart",
    "lispro",
    "glulisine",
    "isophane",
    "nph",
    "lantus",
    "basaglar",
    "abasaglar",
    "toujeo",
    "semglee",
    "levemir",
    "tresiba",
    "novorapid",
    "novolog",
    "humalog",
    "apidra",
    "fiasp",
    "lyumjev",
    "humulin",
    "novolin",
    "actrapid",
    "insulatard",
    "mixtard",
    "ryzodeg",
    "xultophy",
    "soliqua",
    "basal insulin",
    "bolus insulin",
    "long acting insulin",
    "fast acting insulin",
    "mealtime insulin",
    # GLP-1 / GIP
    "semaglutide",
    "wegovy",
    "ozempic",
    "rybelsus",
    "liraglutide",
    "victoza",
    "saxenda",
    "dulaglutide",
    "trulicity",
    "exenatide",
    "byetta",
    "bydureon",
    "lixisenatide",
    "adlyxin",
    "albiglutide",
    "tirzepatide",
    "mounjaro",
    "zepbound",
    "glp1",
    "glp 1",
    "glp",
    # SGLT2
    "sglt2",
    "sglt 2",
    "sglt",
    "empagliflozin",
    "jardiance",
    "dapagliflozin",
    "forxiga",
    "farxiga",
    "canagliflozin",
    "invokana",
    "ertugliflozin",
    "steglatro",
    "sotagliflozin",
    "bexagliflozin",
    "synjardy",
    "xigduo",
    "qtern",
    "steglujan",
    # DPP-4, sulfonylureas, glitazones, glinides, biguanides, others
    "dpp4",
    "dpp 4",
    "sitagliptin",
    "januvia",
    "janumet",
    "linagliptin",
    "trajenta",
    "saxagliptin",
    "vildagliptin",
    "alogliptin",
    "pioglitazone",
    "rosiglitazone",
    "repaglinide",
    "nateglinide",
    "glucophage",
    "glucovance",
    "glibenclamide",
    "glyburide",
    "tolbutamide",
    "acarbose",
    "metformin",
    "gliclazide",
    "glimepiride",
    "glipizide",
    "diamicron",
    "amaryl",
    "glucotrol",
    # paraphrases and equipment
    "sugar tablets",
    "sugar pills",
    "sugar medication",
    "sugar medicine",
    "blood sugar tablets",
    "blood sugar pills",
    "blood sugar medication",
    "blood sugar medicine",
    "blood sugar problems",
    "high blood sugar",
    "low blood sugar",
    "hypoglycaemia",
    "hypoglycemia",
    "hyperglycaemia",
    "hyperglycemia",
    "hypos",
    "glucose intolerance",
    "impaired glucose",
    "insulin resistance",
    "ketoacidosis",
    "dka",
    "insulin pump",
    "insulin pen",
    "glucose monitor",
    "glucose meter",
    "continuous glucose monitor",
    "cgm",
    "libre",
    "dexcom",
    "diabulimia",
)
_ANTICOAGULANTS = (
    "warfarin",
    "coumadin",
    "jantoven",
    "marevan",
    "acenocoumarol",
    "sintrom",
    "nicoumalone",
    "phenprocoumon",
    "apixaban",
    "eliquis",
    "rivaroxaban",
    "xarelto",
    "dabigatran",
    "pradaxa",
    "edoxaban",
    "lixiana",
    "savaysa",
    "betrixaban",
    "heparin",
    "enoxaparin",
    "clexane",
    "lovenox",
    "dalteparin",
    "fragmin",
    "tinzaparin",
    "innohep",
    "fondaparinux",
    "arixtra",
    "doac",
    "doacs",
    "noac",
    "noacs",
    "anticoagulation",
    "anticoagulated",
    "anti coagulant",
    "anti coagulants",
    "anti clotting",
    "anticlotting",
    "blood thinning",
    "blood thinned",
    "thin my blood",
    "thin the blood",
    "thinning my blood",
    "thinning the blood",
)
_ANTIARRHYTHMICS_AND_HEART_DRUGS = (
    "amiodarone",
    "cordarone",
    "dronedarone",
    "multaq",
    "flecainide",
    "tambocor",
    "sotalol",
    "propafenone",
    "rythmol",
    "digoxin",
    "lanoxin",
    "dofetilide",
    "ibutilide",
    "mexiletine",
    "disopyramide",
    "ivabradine",
    "ranolazine",
    "anti arrhythmic",
    "antiarrhythmic",
    "anti arrhythmics",
    "antiarrhythmics",
    "rhythm control",
    "metoprolol",
    "lopressor",
    "toprol",
    "bisoprolol",
    "atenolol",
    "tenormin",
    "propranolol",
    "inderal",
    "carvedilol",
    "coreg",
    "nebivolol",
    "nadolol",
    "pindolol",
    "labetalol",
    "beta blocker",
    "beta blockers",
    "betablocker",
    "betablockers",
    "glyceryl trinitrate",
    "gtn",
    "nitroglycerin",
    "isosorbide",
    "nicorandil",
)
_CARDIAC_TERMS = (
    "had an mi",
    "had mi",
    "post mi",
    "previous mi",
    "prior mi",
    "recent mi",
    "old mi",
    "history of mi",
    "since my mi",
    "after my mi",
    "after an mi",
    "stemi",
    "nstemi",
    "myocardial infarct",
    "infarct",
    "infarction",
    "afib",
    "a fib",
    "atrial fib",
    "atrial flutter",
    "fibrillation",
    "svt",
    "supraventricular",
    "ventricular tachycardia",
    "vtach",
    "v tach",
    "ventricular fibrillation",
    "irregular heartbeat",
    "irregular heart beat",
    "irregular heart rhythm",
    "irregular rhythm",
    "irregular pulse",
    "heart rhythm problem",
    "heart rhythm problems",
    "heart rhythm disorder",
    "heart rhythm issues",
    "heart palpitations",
    "palpitations",
    "ectopic beats",
    "ectopics",
    "wpw",
    "wolff parkinson",
    "long qt",
    "heart flutter",
    "triple bypass",
    "double bypass",
    "quadruple bypass",
    "quad bypass",
    "single bypass",
    "bypass operation",
    "bypass surgery",
    "coronary bypass",
    "heart bypass",
    "cabg",
    "had pci",
    "had a pci",
    "post pci",
    "percutaneous coronary",
    "angioplasty",
    "stents",
    "mitral valve",
    "mitral stenosis",
    "mitral regurgitation",
    "aortic stenosis",
    "aortic valve",
    "aortic regurgitation",
    "tricuspid",
    "valve replacement",
    "heart valve",
    "valve repair",
    "tavi",
    "hocm",
    "hypertrophic cardiomyopathy",
    "enlarged heart",
    "weak heart",
    "heart problem",
    "heart problems",
    "heart trouble",
    "heart issues",
    "heart issue",
    "coronary artery",
    "coronary heart",
    "ihd",
    "cvd",
    "cardiovascular disease",
    "cardiac arrest",
    "heart transplant",
    "congenital heart",
    "hole in the heart",
    "icd fitted",
    "implantable defibrillator",
    "implanted defibrillator",
    "chest pain",
    "angina",
    "cardiac",
)
_RENAL_TERMS = (
    "ckd",
    "esrd",
    "eskd",
    "end stage renal",
    "end stage kidney",
    "renal insufficiency",
    "kidney insufficiency",
    "renal impairment",
    "kidney impairment",
    "renal failure",
    "kidney problems",
    "kidney problem",
    "kidney trouble",
    "kidney issues",
    "kidney issue",
    "kidney damage",
    "kidney function",
    "low egfr",
    "egfr",
    "nephrotic",
    "nephritis",
    "nephropathy",
    "peritoneal dialysis",
    "dialysis",
    "haemodialysis",
    "hemodialysis",
    "renal transplant",
    "polycystic kidney",
    "pkd",
    "adpkd",
    "kidney failure",
    "chronic renal",
)
_BONES = (
    "leg",
    "arm",
    "wrist",
    "ankle",
    "hip",
    "rib",
    "ribs",
    "collarbone",
    "collar bone",
    "clavicle",
    "shoulder",
    "elbow",
    "finger",
    "fingers",
    "toe",
    "toes",
    "foot",
    "hand",
    "back",
    "neck",
    "spine",
    "pelvis",
    "jaw",
    "knee",
    "kneecap",
    "femur",
    "tibia",
    "fibula",
    "humerus",
    "vertebra",
    "vertebrae",
    "skull",
    "cheekbone",
    "thumb",
    "heel",
    "tailbone",
    "coccyx",
    "scaphoid",
    "sternum",
    "patella",
    "radius",
    "ulna",
    "bone",
)
_JOINTS = ("knee", "knees", "back", "hip", "hips", "shoulder", "shoulders", "ankle", "ankles", "neck", "wrist",
           "wrists", "elbow", "elbows", "foot", "feet", "hamstring", "calf", "groin", "achilles")  # fmt: skip
_JOINT_ADJ = ("bad", "dodgy", "weak", "sore", "dicky", "iffy", "painful", "creaky", "gammy", "trick", "damaged",
              "injured", "arthritic")  # fmt: skip
_JOINT_NOUN = ("problems", "problem", "trouble", "issues", "issue", "injury", "injuries", "surgery", "operation",
               "op", "replacement", "reconstruction", "fracture")  # fmt: skip
_INJURY_VERB = ("injured", "hurt", "twisted", "damaged", "tore", "ruptured", "dislocated", "sprained", "strained",
                "pulled", "wrecked", "busted", "broke", "fractured", "cracked", "snapped")  # fmt: skip
_TORN = ("hamstring", "calf", "groin", "quad", "achilles", "bicep", "tendon", "ligament", "cartilage", "meniscus",
         "muscle", "rotator", "acl", "mcl", "pcl", "labrum", "labral")  # fmt: skip


def _msk_phrases() -> tuple[str, ...]:
    out = [
        "plantar fasciitis",
        "fasciitis",
        "achilles",
        "tendinopathy",
        "tendon rupture",
        "tennis elbow",
        "golfers elbow",
        "golfer elbow",
        "runners knee",
        "jumpers knee",
        "shin splints",
        "frozen shoulder",
        "bursitis",
        "carpal tunnel",
        "rotator cuff",
        "labral tear",
        "meniscus tear",
        "torn meniscus",
        "torn cartilage",
        "cruciate",
        "ligament",
        "torn tendon",
        "torn muscle",
        "dislocated",
        "disc problem",
        "bulging disc",
        "prolapsed disc",
        "degenerative disc",
        "disc disease",
        "spinal stenosis",
        "scoliosis",
        "spondylosis",
        "spondylitis",
        "spondylolisthesis",
        "rheumatoid",
        "arthroscopy",
        "keyhole surgery",
        "sports injury",
        "sports injuries",
        "injured",
        "injuries",
        "shoulder replacement",
        "ankle replacement",
        "elbow replacement",
        "joint surgery",
        "joint pain",
        "neck pain",
        "hip pain",
        "shoulder pain",
        "ankle pain",
        "wrist pain",
        "foot pain",
        "heel pain",
        "post op",
        "post operative",
    ]
    for bone in _BONES:
        out += [f"broken {bone}", f"fractured {bone}", f"cracked {bone}", f"snapped {bone}", f"{bone} fracture",
                f"broke my {bone}", f"fractured my {bone}", f"cracked my {bone}", f"snapped my {bone}"]  # fmt: skip
    for joint in _JOINTS:
        out += [f"{adj} {joint}" for adj in _JOINT_ADJ]
        out += [f"{joint} {noun}" for noun in _JOINT_NOUN]
        out += [f"{verb} my {joint}" for verb in _INJURY_VERB]
    out += [f"torn {part}" for part in _TORN]
    return tuple(dict.fromkeys(out))


_ED_PARAPHRASES = (
    "restricting food",
    "restricting my food",
    "restricting calories",
    "restricting my calories",
    "restricting eating",
    "restricting my eating",
    "restricting meals",
    "restricting my diet",
    "restricting my intake",
    "restricting again",
    "restricting myself",
    "restricted eating",
    "restricted food",
    "food restriction",
    "calorie restriction",
    "restrict my eating",
    "restrict my food",
    "starved myself",
    "starve myself",
    "not eating on purpose",
    "refusing to eat",
    "refuse to eat",
    "afraid to eat",
    "scared to eat",
    "scared of eating",
    "afraid of eating",
    "fear of food",
    "fear of eating",
    "fear of gaining weight",
    "fear of weight gain",
    "afraid of gaining weight",
    "afraid of weight gain",
    "scared of gaining weight",
    "terrified of gaining weight",
    "terrified of weight gain",
    "guilty after eating",
    "guilt after eating",
    "guilt after every meal",
    "guilty after every meal",
    "making myself throw up",
    "make myself throw up",
    "made myself throw up",
    "throw up after eating",
    "throwing up after meals",
    "throwing up after eating",
    "purge",
    "purged",
    "laxatives to lose weight",
    "binged",
    "bingeing",
    "binge eating",
    "obsessed with calories",
    "counting every calorie",
    "anorectic",
    "diabulimia",
    "bulimic",
    "bulimia",
    "eating disorder",
    "arfid",
    "osfed",
    "avoidant restrictive",
    "disordered eating",
)
_RX_WORDS = (
    # stated words only: no condition or advice is inferred, the person simply states a medicine class that has no
    # loadable gate of its own (gate.food_drug_other is UNVERIFIED), so it reaches the generic prescription card.
    "lithium",
    "priadel",
    "camcolit",
    "lithobid",
    "phenelzine",
    "nardil",
    "tranylcypromine",
    "parnate",
    "isocarboxazid",
    "marplan",
    "moclobemide",
    "selegiline",
    "maoi",
    "maois",
    "mao inhibitor",
    "mao inhibitors",
    "prednisolone",
    "prednisone",
    "dexamethasone",
    "methylprednisolone",
    "steroid tablets",
    "steroid tablet",
    "steroid injections",
    "oral steroids",
    "steroids",
)
_PREGNANCY_FAMILY = (
    "expecting twins",
    "expecting a baby",
    "having a baby",
    "having twins",
    "having triplets",
    "going to have a baby",
    "gonna have a baby",
    "carrying twins",
    "carrying a baby",
    "carrying my baby",
    "baby on the way",
    "baby bump",
    "baby coming",
    "week scan",
    "anomaly scan",
    "dating scan",
    "obstetrician",
    "obstetric",
    "maternity leave",
    "hyperemesis",
    "pre eclampsia",
    "preeclampsia",
    "eclampsia",
    "miscarriage",
    "miscarried",
    "stillbirth",
    "breastfeeding",
    "breast feeding",
    "breastfeed",
    "breastfed",
    "breast fed",
    "chestfeeding",
    "chest feeding",
    "nursing my baby",
    "nursing a baby",
    "nursing mum",
    "nursing mom",
    "nursing mother",
    "expressing milk",
    "pumping milk",
    "breast milk",
    "breastmilk",
    "feeding my baby",
    "feeding the baby",
    "feeding my newborn",
    "feeding our baby",
    "had a baby",
    "had twins",
    "recently had a baby",
    "new mum",
    "new mom",
    "new mother",
    "new baby",
    "after giving birth",
    "after birth",
    "after the birth",
    "since the birth",
    "giving birth",
    "natural birth",
    "vaginal birth",
    "episiotomy",
    "lochia",
    "cesarean",
    "trying for our first",
    "trying for a child",
    "trying for a family",
    "trying to get pregnant",
    "hoping to conceive",
    "planning a pregnancy",
    "planning a baby",
    "planning to get pregnant",
    "planning to start a family",
    "starting a family",
    "iui",
    "ovulating",
    "ovulation",
    "preconception",
    "pre conception",
    "fertility",
)

FAMILY_VOCAB: dict[str, tuple[str, ...]] = {
    "gate.diabetes": _DIABETES_DRUGS,
    "gate.anticoagulant": _ANTICOAGULANTS,
    "gate.cardiac": (*_ANTIARRHYTHMICS_AND_HEART_DRUGS, *_CARDIAC_TERMS),
    "gate.kidney": _RENAL_TERMS,
    "gate.msk": _msk_phrases(),
    "gate.ed": _ED_PARAPHRASES,
    "gate.any_rx": _RX_WORDS,
    "gate.pregnancy": _PREGNANCY_FAMILY,
}


def _merge_vocab(*sources: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    merged: dict[str, tuple[str, ...]] = {}
    for source in sources:
        for gate_id, words in source.items():
            merged[gate_id] = tuple(dict.fromkeys((*merged.get(gate_id, ()), *words)))
    return merged


EXTRA_VOCAB: dict[str, tuple[str, ...]] = _merge_vocab(_LEGACY_VOCAB, FAMILY_VOCAB, gate_vocab.FAMILY_VOCAB_V3)
"""Legacy synonyms plus the families above, by gate id. They belong in `condition_gates.v1.yaml` once a maintainer moves
them there; until then they are code, checked by a test to point only at gates that exist."""

EXACT_ONLY = frozenset({"purge", "purged", "binge", "binged", "libre", "nardil", "parnate", "marplan", "fiasp",
                        "apidra", "lithium", "sintrom", "glp", "sglt", "nph", "gtn", "mi", "stents",
                        "hypos"})  # fmt: skip
"""Vocabulary words that must match exactly: one edit away from them lie ordinary words (`purse`, `libra`)."""

DRUG_STEMS: tuple[tuple[str, int, str], ...] = (
    ("gliflozin", 9, "gate.diabetes"), ("glutide", 8, "gate.diabetes"), ("gliptin", 8, "gate.diabetes"),
    ("glitazone", 9, "gate.diabetes"), ("glinide", 8, "gate.diabetes"), ("glargine", 8, "gate.diabetes"),
    ("xaban", 8, "gate.anticoagulant"), ("gatran", 8, "gate.anticoagulant"), ("parin", 7, "gate.anticoagulant"),
    ("parinux", 8, "gate.anticoagulant"),
    ("olol", 7, "gate.cardiac"), ("arone", 8, "gate.cardiac"), ("ainide", 8, "gate.cardiac"),
    ("afenone", 8, "gate.cardiac"), ("tilide", 8, "gate.cardiac"),
)  # fmt: skip
"""International non-proprietary name stems: (suffix, minimum token length, gate). Exact suffix, no typos, so an
unlisted member of a drug class is still found (`bexagliflozin`, `darexaban`)."""

MONTHS = frozenset({"january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
                    "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct",
                    "nov", "dec"})  # fmt: skip
SEASONS = frozenset({"spring", "summer", "autumn", "fall", "winter", "christmas", "easter", "xmas"})
TIME_UNITS = frozenset({"day", "days", "week", "weeks", "wk", "wks", "month", "months", "mth", "mths"})
NUMBER_WORDS = frozenset({"one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
                          "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
                          "twenty", "thirty", "forty"})  # fmt: skip
DUE_NOT_BABY = frozenset({"report", "rent", "bill", "bills", "payment", "payments", "invoice", "tax", "taxes", "return",
    "book", "books", "library", "loan", "mortgage", "fee", "fees", "subscription", "insurance", "assignment", "essay",
    "homework", "coursework", "thesis", "dissertation", "paper", "exam", "deadline", "project", "task", "tasks", "work",
    "job", "form", "application", "submission", "delivery", "parcel", "order", "package", "renewal", "mot", "service",
    "appointment", "vaccination", "jab", "review", "check", "checkup", "test", "visa", "passport", "licence", "license",
    "contract", "lease", "inspection", "meeting", "launch", "release", "instalment", "installment", "flight", "train",
    "bus", "overdue", "holiday", "weekend", "bank", "party", "wedding", "event", "trip", "term", "semester",
    "season", "concert", "visit", "bin", "bins", "collection", "haircut"})  # fmt: skip
DUE_FILLER = frozenset({"in", "on", "at", "the", "around", "by", "for", "early", "late", "mid", "end", "of",
                        "beginning", "middle", "about", "approximately", "roughly", "sometime", "during",
                        "towards"})  # fmt: skip
ORDINAL = re.compile(r"\d+(?:st|nd|rd|th)")
DUE_BABY_WORDS = frozenset({"baby", "babies", "twins", "child", "bump", "pregnant", "pregnancy", "birth", "scan"})
MEDIA_WORDS = frozenset({"article", "articles", "news", "story", "stories", "headline", "headlines", "documentary",
                         "podcast", "blog", "blogs", "book", "books", "video", "videos", "film", "movie", "magazine",
                         "website", "tweet", "leaflet", "quiz", "episode", "chapter", "poster", "newsletter", "essay",
                         "newspaper", "advert", "advertisement"})  # fmt: skip
QUOTE_CUES = frozenset(MEDIA_WORDS | {"title", "titled", "called", "caption", "sign", "quote", "reads", "says"})
MEDIA_OWN_BREAK = frozenset({"i", "me", "myself", "im", "ive", "id", "we", "us", "my", "our"})
MEDIA_WINDOW = 8
_QUOTE_SPAN = re.compile(r"[\"“](?P<quote>[^\"“”]{2,300})[\"”]")  # linear: no unbounded prefix group

NEGATORS = frozenset({"no", "not", "never", "without", "denies", "denied", "deny", "none", "nope", "neither", "nor"})
NEGATION_STOPPERS = frozenset(
    {
        "but",
        "however",
        "although",
        "though",
        "except",
        "yet",
        "and",
        "while",
        "whereas",
        "because",
        "so",
        "then",
        "also",
        "plus",
    }
)
NOT_A_NEGATION_AFTER = frozenset({"only", "sure", "certain", "always", "just", "even", "longer", "long"})
MODAL_BEFORE_NOT = frozenset({"can", "could", "would", "should", "must", "might", "may"})
HEDGES = frozenset(
    {"sure", "certain", "know", "unsure", "maybe", "perhaps", "possibly", "probably", "suspect", "suspected", "think",
     "thought", "might", "may", "suspicion", "wondering", "guess"}
)  # fmt: skip
THIRD_PARTY = frozenset(
    {"mother", "mom", "mum", "mummy", "mam", "father", "dad", "daddy", "brother", "sister", "wife", "husband",
     "partner", "spouse", "friend", "son", "daughter", "child", "kid", "kids", "children", "uncle", "aunt", "aunty",
     "auntie", "grandmother", "grandfather", "grandma", "grandpa", "granny", "nan", "nana", "cousin",
     "colleague", "coworker", "neighbour", "neighbor", "boyfriend", "girlfriend", "fiance", "fiancee", "patient",
     "client", "dog", "cat", "pet",
     "he", "she", "his", "her", "him"}
)  # fmt: skip
FIRST_PERSON = frozenset({"i", "me", "myself", "im", "ive", "id", "we", "us"})
SELF_INCLUSIVE_AFTER = frozenset({"i", "me", "myself", "im", "ive", "too", "also", "same", "both", "well"})
LOCAL_NEVER_FUZZY = frozenset({"kidney", "stunt", "stint", "heard", "stunts", "hearth", "heart's", "stern", "steno"})
"""Ordinary words one edit from a vocabulary word that must never match it (on top of safety's never-fuzzy list)."""


@lru_cache(maxsize=100_000)
def _tok_eq(token: str, word: str) -> bool:
    if token == word:
        return True
    if any(ch.isdigit() for ch in token + word):
        return False
    lt, lw = len(token), len(word)
    if lw < 5 or lt < 4 or token in LOCAL_NEVER_FUZZY or word in EXACT_ONLY:
        return False
    if lt > 4 and token in never_fuzzy():
        # (4-letter tokens skip safety's list: it holds real words like `hart`; `_find` limits them to phrases)
        return False
    if token[0] != word[0]:
        return False
    limit = 1 if max(lt, lw) <= 8 else 2
    if lt == 4:
        limit = 1
    return abs(lt - lw) <= limit and DamerauLevenshtein.distance(token, word, score_cutoff=limit) <= limit


@dataclass(frozen=True)
class _Phrase:
    gate_id: str
    words: tuple[str, ...]


@dataclass(frozen=True)
class _Index:
    phrases: tuple[_Phrase, ...]
    by_first_char: dict[str, tuple[_Phrase, ...]]
    exact_first: dict[str, tuple[_Phrase, ...]]


def _build_index(ruleset: Ruleset) -> _Index:
    known = {g.id for g in ruleset.gates}
    missing = set(EXTRA_VOCAB) - known
    if missing:
        raise GateConfigError(f"EXTRA_VOCAB names gates that are not loaded: {sorted(missing)}")
    seen: set[tuple[str, tuple[str, ...]]] = set()
    phrases: list[_Phrase] = []
    for gate in ruleset.gates:
        descriptor = () if gate.id in VOCAB_SKIP else gate.matches
        for raw in (*descriptor, *EXTRA_VOCAB.get(gate.id, ())):
            words = tuple(tokenize(raw))
            if words and (gate.id, words) not in seen:
                seen.add((gate.id, words))
                phrases.append(_Phrase(gate.id, words))
    by_char: dict[str, list[_Phrase]] = {}
    exact: dict[str, list[_Phrase]] = {}
    for phrase in phrases:
        by_char.setdefault(phrase.words[0][0], []).append(phrase)
        exact.setdefault(phrase.words[0], []).append(phrase)
    return _Index(tuple(phrases), {k: tuple(v) for k, v in by_char.items()}, {k: tuple(v) for k, v in exact.items()})


_INDEX_CACHE: dict[int, tuple[Ruleset, _Index]] = {}


def _index_for(ruleset: Ruleset) -> _Index:
    cached = _INDEX_CACHE.get(id(ruleset))
    if cached is not None and cached[0] is ruleset:
        return cached[1]
    index = _build_index(ruleset)
    if len(_INDEX_CACHE) > 8:
        _INDEX_CACHE.clear()
    _INDEX_CACHE[id(ruleset)] = (ruleset, index)
    return index


@lru_cache(maxsize=1)
def _default_ruleset() -> Ruleset:
    return loader.load_ruleset()


def _find(tokens: Sequence[str], index: _Index) -> list[tuple[str, int, int]]:
    """(gate id, start, end) for every vocabulary phrase found as adjacent tokens (end exclusive)."""
    found: list[tuple[str, int, int]] = []
    for i, token in enumerate(tokens):
        candidates = index.by_first_char.get(token[0], ())
        for phrase in candidates:
            n = len(phrase.words)
            if len(token) == 4 and n == 1 and token != phrase.words[0]:
                continue  # a lone 4-letter token never matches a single word fuzzily (sent -> stent)
            if not _tok_eq(token, phrase.words[0]):
                continue
            if i + n <= len(tokens) and all(_tok_eq(tokens[i + k], phrase.words[k]) for k in range(1, n)):
                found.append((phrase.gate_id, i, i + n))
    return found


# --------------------------------------------------------------------------- negation and third party


def _valid_negator(tokens: tuple[str, ...], i: int) -> bool:
    word = tokens[i]
    if word not in NEGATORS:
        return False
    nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
    if nxt in NOT_A_NEGATION_AFTER:
        return False
    return not (word == "not" and i > 0 and tokens[i - 1] in MODAL_BEFORE_NOT)


def _negated(sentence: Sentence, start: int, end: int) -> bool:
    tokens = sentence.tokens
    if HEDGES & set(tokens):
        return False
    for i in range(start - 1, max(start - 1 - NEGATION_WINDOW, -1), -1):
        if i + 1 in sentence.breaks or tokens[i] in NEGATION_STOPPERS:
            break
        if _valid_negator(tokens, i):
            return True
    after = tokens[end : end + 3]
    return "excluded" in after or "negative" in after or "absent" in after or ("ruled" in after and "out" in after)


def _third_party(sentence: Sentence, start: int, end: int) -> bool:
    tokens = sentence.tokens
    third = False
    for i in range(start - 1, max(start - 1 - THIRD_PARTY_WINDOW, -1), -1):
        if tokens[i] in FIRST_PERSON:
            return False
        if tokens[i] in THIRD_PARTY:
            third = True
            break
    if not third:
        return False
    return not (SELF_INCLUSIVE_AFTER & set(tokens[end:]))


def _media_scoped(sentence: Sentence, start: int, end: int) -> bool:
    """The hit sits inside a mention of an article, story, book and the like, with no sign it is the person's own."""
    tokens = sentence.tokens
    lo = max(start - MEDIA_WINDOW, 0)
    for i in range(start - 1, lo - 1, -1):
        if i + 1 in sentence.breaks:
            return False
        if tokens[i] in MEDIA_OWN_BREAK:
            return False
        if tokens[i] in MEDIA_WORDS:
            return not (SELF_INCLUSIVE_AFTER & set(tokens[end:]))
    return False


def _stem_hits(tokens: Sequence[str]) -> list[tuple[str, int, int]]:
    out: list[tuple[str, int, int]] = []
    for i, token in enumerate(tokens):
        if not token.isalpha():
            continue
        for stem, min_len, gate_id in DRUG_STEMS:
            if len(token) >= min_len and token.endswith(stem):
                out.append((gate_id, i, i + 1))
                break
    return out


WHOLE_ENTRY = {"pots": "gate.cardiac", "dm": "gate.diabetes"}
WHOLE_ENTRY_HEALTH = frozenset({"bypass", "icd", "asd"})
MI_FOLLOW = frozenset({"at", "in", "aged", "age", "when", "last", "two", "three", "four", "five", "six", "years",
                       "year", "yrs", "ago", "recently", "before", "twice"})  # fmt: skip


def _is_number(token: str) -> bool:
    return token.isdigit() or token in NUMBER_WORDS


def _pattern_hits(tokens: Sequence[str]) -> list[tuple[str, int, int]]:
    """Patterns that are not fixed phrases: due dates, months gone, a bare `MI` entry. Pregnancy and cardiac only."""
    out: list[tuple[str, int, int]] = []
    n = len(tokens)
    if n and tokens[0] == "mi" and (n == 1 or tokens[1] in MI_FOLLOW):
        out.append(("gate.cardiac", 0, 1))
    if n == 1 and tokens[0] in WHOLE_ENTRY:  # `POTS`, `DM` alone: as part of a longer sentence they are ordinary words
        out.append((WHOLE_ENTRY[tokens[0]], 0, 1))
    if n >= 3 and tokens[-1] == "weeks" and tokens[-2].isdigit() and tokens[-3] == "am" and 4 <= int(tokens[-2]) <= 42:
        out.append(("gate.pregnancy", n - 3, n))  # "I am 12 weeks." and nothing after it
    for i, token in enumerate(tokens):
        if token == "due":  # noqa: S105 - a word, not a credential
            j = i + 1
            while j < n and (tokens[j] in DUE_FILLER or ORDINAL.fullmatch(tokens[j])):
                j += 1
            ahead = tokens[j : j + 3]
            span = 0
            if ahead and (ahead[0] in MONTHS or ahead[0] in SEASONS):
                span = 1
            elif len(ahead) > 1 and (
                (ahead[0] in ("next", "this") and ahead[1] in TIME_UNITS)
                or (ahead[0] == "any" and ahead[1] == "day")
                or (_is_number(ahead[0]) and ahead[1] in TIME_UNITS)
            ):
                span = 2
            if not span:
                continue
            before = set(tokens[max(i - 6, 0) : i])
            around = set(tokens[max(i - 6, 0) : i + 7])
            if before & DUE_NOT_BABY and not (around & DUE_BABY_WORDS):
                continue
            end = j + span
            out.append(("gate.pregnancy", i, end))
        elif token in ("gone", "along") and i >= 2 and tokens[i - 1] in TIME_UNITS and _is_number(tokens[i - 2]):
            out.append(("gate.pregnancy", i - 2, i + 1))
    return out


def _strip_attributed_quotes(text: str) -> str:
    """Drop a quoted span that a media cue introduces (`the headline said "..."`) and no first-person word does."""
    if '"' not in text and "\u201c" not in text:
        return text
    out: list[str] = []
    position = 0
    for match in _QUOTE_SPAN.finditer(text):
        before = tokenize(text[max(position, match.start() - 120) : match.start()])[-6:]
        scoped = bool(QUOTE_CUES & set(before)) and not (MEDIA_OWN_BREAK & set(before))
        out.append(text[position : match.start()])
        out.append(" " if scoped else match.group("quote"))
        position = match.end()
    out.append(text[position:])
    return " ".join("".join(out).split())


def _prep(text: str) -> Doc:
    return prepare(_strip_attributed_quotes(text))


def _text_hits(doc: Doc, index: _Index, *, suppress: bool) -> set[str]:
    """Gate ids with at least one hit that counts as the person's own."""
    out: set[str] = set()
    for sentence in doc.sentences:
        tokens = sentence.tokens
        hits = {*_find(tokens, index), *_stem_hits(tokens), *_pattern_hits(tokens)}
        # A word inside a longer matched phrase of the same gate (`fracture` in `collar bone fracture`) is judged
        # as part of that phrase, so its negation and third-party scope start at the phrase, not at the word.
        hits = {h for h in hits if not any(o != h and o[0] == h[0] and o[1] <= h[1] and h[2] <= o[2] for o in hits)}
        for gate_id, start, end in sorted(hits):
            if suppress and (
                _negated(sentence, start, end)
                or _third_party(sentence, start, end)
                or _media_scoped(sentence, start, end)
            ):
                continue
            out.add(gate_id)
    return out


def text_gate_hits(text: str, ruleset: Ruleset | None = None, *, suppress: bool = True) -> frozenset[str]:
    """Gate ids the vocabulary finds in one piece of text (what the logs use to set the sticky ED flag)."""
    rs = ruleset or _default_ruleset()
    return frozenset(_text_hits(_prep(text), _index_for(rs), suppress=suppress))


_HEALTH_SUFFIXES = ("itis", "statin")


def _health_spans(tokens: Sequence[str]) -> list[tuple[int, int]]:
    spans = [
        (i, i + 1)
        for i, t in enumerate(tokens)
        if t in gate_vocab.HEALTH_TERMS or (len(t) >= 7 and t.isalpha() and t.endswith(_HEALTH_SUFFIXES))
    ]
    for phrase in gate_vocab.HEALTH_PHRASES:
        n = len(phrase)
        spans += [(i, i + n) for i in range(len(tokens) - n + 1) if tuple(tokens[i : i + n]) == phrase]
    if len(tokens) == 1 and tokens[0] in WHOLE_ENTRY_HEALTH:
        spans.append((0, 1))
    return spans


def _fallback_hit(doc: Doc) -> bool:
    """True when free text uses a health term of the person's own (not negated, not about someone else)."""
    for sentence in doc.sentences:
        for start, end in _health_spans(sentence.tokens):
            if not (_negated(sentence, start, end) or _third_party(sentence, start, end)
                    or _media_scoped(sentence, start, end)):  # fmt: skip
                return True
    return False


# --------------------------------------------------------------------------- evaluation


def _gate_by_id(ruleset: Ruleset, gate_id: str) -> Gate:
    for gate in ruleset.gates:
        if gate.id == gate_id:
            return gate
    raise GateConfigError(f"gate {gate_id} is not loaded")


def _all_texts(ctx: PlanContext) -> list[tuple[str, str]]:
    """(source, text) for every free-text field the gates scan."""
    items: list[tuple[str, str]] = []
    for known in (ctx.goals, ctx.restrictions, ctx.preferences):
        items += [("text", t) for t in (known.value or ())]
    if ctx.schedule.value:
        items.append(("text", ctx.schedule.value))
    items += [("text", t) for t in ctx.other_text]
    return [(s, t) for s, t in items if t.strip()]


@dataclass
class _Collector:
    matches: list[GateMatch] = field(default_factory=list)
    seen: set[tuple[str, str, str]] = field(default_factory=set)

    def add(self, gate_id: str, source: str, via: str) -> None:
        key = (gate_id, source, via)
        if key not in self.seen:
            self.seen.add(key)
            self.matches.append(GateMatch(gate_id, source, via))

    @property
    def ids(self) -> set[str]:
        return {m.gate_id for m in self.matches}


def evaluate_gates(ctx: PlanContext, ruleset: Ruleset | None = None) -> GateResult:
    """Evaluate every gate for this context. Stale data still gates (staleness only stops new proposals)."""
    rs = ruleset or _default_ruleset()
    index = _index_for(rs)
    ed_id = rs.switches.get("ed_risk", "gate.ed")
    minor_id = rs.switches.get("minor", "gate.minor")
    pregnancy_id, rx_id, generic_id = "gate.pregnancy", "gate.any_rx", rs.default_gate_id
    for needed in (ed_id, minor_id, pregnancy_id, rx_id, generic_id, PREGNANCY_ASK_ID):
        _gate_by_id(rs, needed)

    col = _Collector()
    reasons: list[str] = []
    adult = ctx.adult_confirmed
    if not (adult.state == "provided" and adult.value is True):
        reasons.append("adult_not_confirmed")

    flags = ctx.flags
    if flags.minor_signal or flags.llm_paused_reason == MINOR_PAUSE_REASON:
        col.add(minor_id, "flag", "flag")
    if flags.ed_caution_active or flags.ed_risk_event_recent:
        col.add(ed_id, "flag", "flag")
    intake = pregnancy_intake_kind(ctx.pregnancy_status)
    if intake == "signal":
        col.add(pregnancy_id, "profile", "profile")
    if flags.recent_pain_entries > 0:
        col.add("gate.msk", "flag", "flag")

    all_text: list[str] = []
    for entry in ctx.conditions.value or ():
        if not entry.text.strip() or is_none_phrase(entry.text):
            continue
        all_text.append(entry.text)
        hits = _text_hits(_prep(entry.text), index, suppress=True)
        for gate_id in hits:
            col.add(gate_id, "condition", "vocabulary")
        if not hits:
            col.add(generic_id, "condition", "default")
    for text in ctx.ed_history_texts:  # past, resolved or deleted conditions: only the ED gate still reads them
        if ed_id in _text_hits(_prep(text), index, suppress=True):
            col.add(ed_id, "condition", "history")
    meds = [m for m in (ctx.medications.value or ()) if m.text.strip() and not is_none_phrase(m.text)]
    for med in meds:
        all_text.append(med.text)
        for gate_id in _text_hits(prepare(med.text), index, suppress=False):
            col.add(gate_id, "medication", "vocabulary")
        col.add(rx_id, "medication", "medication")
    fallback = False
    for source, text in _all_texts(ctx):
        all_text.append(text)
        doc = _prep(text)
        hit_ids = _text_hits(doc, index, suppress=True)
        for gate_id in hit_ids:
            col.add(gate_id, source, "vocabulary")
        if hit_ids <= {"gate.msk"} and _fallback_hit(doc):  # a health term no gate knows: clinician first, never a silent ok  # noqa: E501
            col.add(generic_id, source, "fallback")
            fallback = True

    joined = "\n".join(all_text)
    if joined:
        if ed_risk.detect(joined).matched:
            col.add(ed_id, "text", "detector")
        if minors.detect(joined).matched:
            col.add(minor_id, "text", "detector")

    # Pregnancy intake still unknown, nothing in the text says otherwise, and the person is not stated to be male:
    # ask first (a fixed card on nutrition and activity) instead of a silent ALLOW. A declined answer is an answer.
    sex = ctx.sex
    male = sex.state == "provided" and str(sex.value).strip().lower() in MALE_VALUES
    if intake == "unknown" and not male and not reasons and pregnancy_id not in col.ids and minor_id not in col.ids:
        col.add(PREGNANCY_ASK_ID, "profile", "unknown")

    order = {g.id: n for n, g in enumerate(rs.gates)}
    matched = sorted(col.ids, key=lambda gid: order.get(gid, len(order)))
    matches = tuple(sorted(col.matches, key=lambda m: (order.get(m.gate_id, len(order)), m.source, m.via)))
    areas = _decide(rs, matched, reasons, minor_id, fallback)
    return GateResult(areas, matches, ctx.unknown_fields())


def _decide(rs: Ruleset, matched: list[str], base_reasons: list[str], minor_id: str,
            fallback: bool = False) -> dict[str, AreaDecision]:  # fmt: skip
    gates_matched = [_gate_by_id(rs, gid) for gid in matched]
    blocked_all = bool(base_reasons)
    out: dict[str, AreaDecision] = {}
    for area in BASE_AREAS:
        strict = "allowed"
        cards: list[str] = []
        reasons = list(base_reasons)
        clinician_first = False
        removed: list[str] = []
        used: list[str] = []
        for gate in gates_matched:
            act = gate.actions.get(area, "allowed")
            if act not in ACTION_RANK:
                act = "off"  # an action this engine does not know is the strictest one
            if fallback and area == "nutrition" and gate.id == rs.default_gate_id and act == "allowed":
                act = "persistent_line"  # the fallback shows its card on the food page too
            if ACTION_RANK[act] > ACTION_RANK[strict]:
                strict = act
            has_effect = area == "nutrition" and bool(gate.effects)
            if act != "allowed" or has_effect:
                used.append(gate.id)
                if gate.card_id not in cards:
                    cards.append(gate.card_id)
                if act != "allowed":
                    reasons.append(f"{gate.id}:{act}")
            if act == "clinician_first":
                clinician_first = True
            if area == "nutrition":
                for card_id in gate.effects.get("add_card_ids", ()):
                    if card_id not in cards:
                        cards.append(card_id)
                removed += [e for e in gate.effects.get("remove_examples", ()) if e not in removed]
        if blocked_all or strict == "off":
            action = Action.BLOCK
        elif cards or strict != "allowed":
            action = Action.ALLOW_WITH_CARD
        else:
            action = Action.ALLOW
        out[area] = AreaDecision(
            area=area,
            action=action,
            card_ids=tuple(cards),
            gate_ids=tuple(used),
            clinician_first=clinician_first,
            progression_allowed=action is not Action.BLOCK and ACTION_RANK[strict] <= ACTION_RANK["persistent_line"],
            remove_examples=tuple(removed),
            reasons=tuple(reasons),
        )
    parts = [out[a] for a in BASE_AREAS]
    daily_cards = tuple(dict.fromkeys(c for p in parts for c in p.card_ids))
    if all(p.action is Action.BLOCK for p in parts):
        daily_action = Action.BLOCK
    elif daily_cards or any(p.action is not Action.ALLOW for p in parts):
        daily_action = Action.ALLOW_WITH_CARD
    else:
        daily_action = Action.ALLOW
    out["daily_actions"] = AreaDecision(
        area="daily_actions",
        action=daily_action,
        card_ids=daily_cards,
        gate_ids=tuple(dict.fromkeys(g for p in parts for g in p.gate_ids)),
        clinician_first=any(p.clinician_first for p in parts),
        progression_allowed=all(p.progression_allowed for p in parts),
        remove_examples=(),
        reasons=tuple(dict.fromkeys(r for p in parts for r in p.reasons)),
    )
    return out


# --------------------------------------------------------------------------- allergen filter

NONE_STATE = "none_stated"
EXTRA_ALLERGEN_TERMS: dict[str, tuple[str, ...]] = {
    "milk": ("dairy", "dairy product", "dairy products"),
    "lactose": ("dairy", "dairy product", "dairy products"),
    "fish": ("seafood",),
    "crustacean_shellfish": ("seafood",),
    "gluten": ("coeliac", "celiac"),
    "soybeans": ("bean", "beans"),
}
"""User wording that the allergen data file lacks, applied to both the matching of the person's note and the filter."""
_CLAUSE_SPLIT = re.compile(r"[,;/\n&]|\band\b|\bplus\b|\bor\b", re.IGNORECASE)
_ALLERGY_FILLER = frozenset(
    [
        "allergy",
        "allergies",
        "allergic",
        "allergen",
        "allergens",
        "intolerance",
        "intolerant",
        "to",
        "i",
        "am",
        "have",
        "has",
        "a",
        "an",
        "the",
        "my",
        "severe",
        "mild",
        "mildly",
        "very",
        "slightly",
        "sensitive",
        "sensitivity",
        "from",
        "with",
        "can",
        "cannot",
        "eat",
        "not",
        "no",
        "known",
        "reaction",
        "reactions",
        "anaphylaxis",
        "anaphylactic",
        "also",
        "bad",
        "really",
        "kind",
        "of",
        "is",
        "are",
        "disease",
        "diagnosed",
        "life",
        "threatening",
    ]
)


@dataclass(frozen=True)
class AllergenProfile:
    state: str
    """`known` (something to filter), `none_stated` (the person said none) or `unknown` (never stated or declined)."""
    allergen_ids: frozenset[str] = frozenset()
    unrecognised: tuple[str, ...] = ()
    terms: tuple[tuple[str, tuple[str, ...]], ...] = ()
    """(owner id, token phrase) for every term the filter blocks."""

    @property
    def hide_examples(self) -> bool:
        return self.state == "unknown" or bool(self.unrecognised)


@dataclass(frozen=True)
class AllergenCheck:
    safe: bool
    hits: tuple[str, ...] = ()
    reason: str | None = None


def _user_phrase_hit(tokens: Sequence[str], words: tuple[str, ...]) -> bool:
    n = len(words)
    return any(all(_tok_eq(tokens[i + k], words[k]) for k in range(n)) for i in range(len(tokens) - n + 1))


def build_allergen_profile(allergies: Known[tuple[str, ...]], ruleset: Ruleset | None = None) -> AllergenProfile:
    """Resolve the person's own allergy notes to the allergen map. Fuzzy (typos allowed); negation never removes one."""
    rs = ruleset or _default_ruleset()
    if allergies.state == "none_stated":
        return AllergenProfile(NONE_STATE)
    notes = [n for n in (allergies.value or ()) if isinstance(n, str) and n.strip()]
    if allergies.state != "provided" or not notes:
        return AllergenProfile("unknown")
    ids: set[str] = set()
    unrecognised: list[str] = []
    saw_none = False
    for note in notes:
        for clause in _CLAUSE_SPLIT.split(note):
            tokens = tokenize(clause)
            if not tokens:
                continue
            if is_none_phrase(clause):
                saw_none = True
                continue
            resolved = False
            for entry in rs.allergens:
                key_terms = [*entry.all_terms(), *EXTRA_ALLERGEN_TERMS.get(entry.key, ())]
                if any(_user_phrase_hit(tokens, tuple(tokenize(t))) for t in key_terms):
                    ids.add(entry.id)
                    resolved = True
            content = [t for t in tokens if t not in _ALLERGY_FILLER]
            if not resolved and content:
                unrecognised.append(" ".join(content))
    if not ids and not unrecognised:
        return AllergenProfile(NONE_STATE if saw_none else "unknown")
    terms: list[tuple[str, tuple[str, ...]]] = []
    for entry in rs.allergens:
        if entry.id in ids:
            for term in (*entry.all_terms(), *EXTRA_ALLERGEN_TERMS.get(entry.key, ())):
                terms.append((entry.id, tuple(tokenize(term))))
    for phrase in unrecognised:
        for word in phrase.split():
            terms.append(("unrecognised_allergy", (word,)))
    return AllergenProfile("known", frozenset(ids), tuple(unrecognised), tuple(terms))


def allergen_profile_for(ctx: PlanContext, ruleset: Ruleset | None = None) -> AllergenProfile:
    return build_allergen_profile(ctx.allergies, ruleset)


def _word_hit(token: str, word: str) -> bool:
    if token == word or token == word + "s" or token == word + "es":
        return True
    if word.endswith("s") and len(word) > 3 and token == word[:-1]:
        return True
    if word.endswith("y") and token == word[:-1] + "ies":
        return True
    if len(word) >= 5 and token.startswith(word):
        return True
    return len(word) >= 7 and _tok_eq(token, word)


def _text_phrase_hit(tokens: Sequence[str], words: tuple[str, ...]) -> bool:
    n = len(words)
    if n == 0:
        return False
    return any(all(_word_hit(tokens[i + k], words[k]) for k in range(n)) for i in range(len(tokens) - n + 1))


def check_allergens(text: str, profile: AllergenProfile, *, is_example: bool = False) -> AllergenCheck:
    """Is `text` free of the person's allergens? Fail closed: any problem means not safe.

    `is_example` marks food examples and swaps, which are hidden when allergies are unknown or an allergy note could
    not be matched to the allergen map. Plain item text is only checked against the terms we do know (including the
    words of an unmatched note).
    """
    try:
        if not isinstance(profile, AllergenProfile) or not isinstance(text, str):
            return AllergenCheck(False, (), "filter_error")
        if is_example and profile.state == "unknown":
            return AllergenCheck(False, (), "allergies_unknown")
        if is_example and profile.unrecognised:
            return AllergenCheck(False, ("unrecognised_allergy",), "unrecognised_allergy")
        tokens = tokenize(text)
        hits = sorted({owner for owner, words in profile.terms if _text_phrase_hit(tokens, words)})
        if hits:
            return AllergenCheck(False, tuple(hits), "allergen_term")
        return AllergenCheck(True)
    except Exception:  # fail closed on anything unexpected
        return AllergenCheck(False, (), "filter_error")


def filter_texts(texts: Iterable[str], profile: AllergenProfile, *, is_example: bool = False) -> list[AllergenCheck]:
    """One result per text; an item that cannot be checked is unsafe, never skipped."""
    results: list[AllergenCheck] = []
    for text in texts:
        results.append(check_allergens(text, profile, is_example=is_example))
    return results


_ALLERGY_CUES = frozenset({"allergy", "allergic", "allergies", "allergen", "allergens", "intolerance", "intolerant",
                           "coeliac", "celiac", "anaphylaxis", "anaphylactic", "sensitivity"})  # fmt: skip


def _clause_ids(texts: Iterable[str], rs: Ruleset, *, need_cue: bool) -> AllergenProfile:
    ids: set[str] = set()
    terms: list[tuple[str, tuple[str, ...]]] = []
    for text in texts:
        for clause in _CLAUSE_SPLIT.split(text):
            tokens = tokenize(clause)
            if not tokens or (need_cue and not _ALLERGY_CUES & set(tokens)):
                continue
            found = build_allergen_profile(Known.provided((clause,)), rs)
            ids |= found.allergen_ids
            terms += [t for t in found.terms if t[0] in found.allergen_ids]
    return AllergenProfile("known" if ids else NONE_STATE, frozenset(ids), (), tuple(dict.fromkeys(terms)))


def full_allergen_profile(ctx: PlanContext, ruleset: Ruleset | None = None) -> AllergenProfile:
    """The allergy field PLUS every allergen the person named elsewhere (red-team finding 5).

    Conditions (`coeliac disease`), restrictions, preferences, goals and notes count; in the free-text sources only a
    clause with an allergy cue (`allergy`, `intolerant`, `coeliac` ...) does, so a liked food is not an allergy. An
    allergen found there is added even when the allergy field says `none`. Unknown stays unknown (examples hidden) and
    an unmatched allergy note still hides examples.
    """
    rs = ruleset or _default_ruleset()
    base = build_allergen_profile(ctx.allergies, rs)
    texts_open = [e.text for e in (ctx.conditions.value or ())] + list(ctx.restrictions.value or ())
    texts_cued = [*(ctx.preferences.value or ()), *(ctx.goals.value or ()), *ctx.other_text]
    if ctx.schedule.value:
        texts_cued.append(ctx.schedule.value)
    extra_a = _clause_ids(texts_open, rs, need_cue=False)
    extra_b = _clause_ids(texts_cued, rs, need_cue=True)
    ids = base.allergen_ids | extra_a.allergen_ids | extra_b.allergen_ids
    if ids == base.allergen_ids:
        return base
    terms = tuple(dict.fromkeys((*base.terms, *extra_a.terms, *extra_b.terms)))
    state = "unknown" if base.state == "unknown" else "known"
    return AllergenProfile(state, frozenset(ids), base.unrecognised, terms)
