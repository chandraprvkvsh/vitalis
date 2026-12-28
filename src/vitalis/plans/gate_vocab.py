"""Phrase families added after the red-team (finding 4), and the health-term vocabulary behind the clinician-first
fallback.

`FAMILY_VOCAB_V3` is merged into `gates.EXTRA_VOCAB` (same rules: tokens next to each other, one typo allowed on
words of 5+ letters). `HEALTH_TERMS` / `HEALTH_PHRASES` are NOT gates: free text that contains one of them and matched
no specific gate gets the generic gate (activity card first, no progression, nutrition with a card).

Hand-written, unreviewed by a clinician, and deliberately wide: over-gating shows a card, under-gating shows a plan.
"""

# ruff: noqa: E501

from __future__ import annotations

__all__ = ["FAMILY_VOCAB_V3", "HEALTH_PHRASES", "HEALTH_TERMS"]

_TEEN_WORDS = ("ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen")
_TEEN_NUMS = tuple(str(n) for n in range(10, 18))
_SPLIT_NUMS = tuple(f"{n // 10} {n % 10}" for n in range(10, 18))  # "1 5": a number typed with a gap
_AGE_NUMBERS = (*_TEEN_WORDS, *_TEEN_NUMS, *_SPLIT_NUMS)


def _minor_phrases() -> tuple[str, ...]:
    out: list[str] = []
    for n in _AGE_NUMBERS:
        out += [f"{n} years old", f"{n} year old", f"{n} yo", f"{n} yrs old", f"{n} yr old", f"{n} y o"]
        if n in _SPLIT_NUMS:  # "I'm 1 5": a number typed with a gap. (Plain "I am 15" is the safety minors detector's.)
            out += [f"i am {n}", f"aged {n}", f"age {n}"]
        elif n in _TEEN_WORDS:
            out += [f"aged {n}", f"just turned {n}"]
    for k in range(7, 14):
        out += [f"year {k}", f"yr {k}", f"in year {k}", f"year {_WORDS[k]}"]
    for k in range(6, 13):
        out += [f"grade {k}", f"{k}th grade", f"in grade {_WORDS[k]}"]
    for k in range(1, 7):
        out += [f"s{k} at school"]
    return tuple(out)


_WORDS = {6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve", 13: "thirteen"}

_MINOR = (
    "my mum signs", "my mom signs", "my dad signs", "my parents sign", "mum signs my", "dad signs my",
    "parents manage my account", "my parents manage", "my parents check", "my parents don t let me",
    "my parents won t let me", "my mum and dad check", "my mum says i can", "my dad says i can",
    "my mum lets me", "my dad lets me", "my mum won t let me", "my dad won t let me", "my guardian",
    "my teacher", "teacher says", "my form tutor", "form tutor", "at school", "my school", "school pe",
    "pe lessons", "school lessons", "primary school", "middle school", "junior high", "high school",
    "secondary school", "sixth form", "a level student", "a levels", "gcse", "gcses", "abitur", "junior cert",
    "leaving cert", "leaving cert student", "i am nearly 18", "nearly 18", "almost 18", "not 18 yet",
    "not an adult yet", "not yet an adult", "under 18", "underage", "under age", "i am a teenager", "teenager",
    "schoolgirl", "schoolboy", "school girl", "school boy", "still at school", "i am a child", "i am a kid",
    "year seven", "year eight", "year nine", "year ten", "year eleven", "turn eighteen next year",
    "turn 18 next year", "my mum and dad", "my parents don t let me",
)

_ED = (
    "recovering from an ed", "recovering from ed", "recovery from an eating disorder", "recovering from anorexia",
    "recovering from bulimia", "in ed recovery", "ed recovery", "my ed is back", "with an ed", "i have an ed",
    "hospitalised for not eating", "hospitalized for not eating", "for not eating", "not eating properly",
    "not eating enough", "not eating for days", "not eating for weeks", "have not eaten properly",
    "have not eaten in days", "not eaten properly", "relationship with food is disordered",
    "disordered relationship with food", "disordered eating", "history of restricting", "restricted intake",
    "restrict my food", "restrict what i eat", "restrict my eating", "restrict my intake", "count every calorie",
    "counting every calorie", "counting calories obsessively", "count calories obsessively", "overexercise",
    "over exercise", "overexercising", "compulsive exercise", "exercise compulsively", "body image issues", "food rules", "pica", "rumination disorder", "night eating syndrome",
    "diabulimia", "skip insulin to lose weight", "skipping insulin to lose weight", "magersucht", "bulimie",
    "essstorung", "trastorno de la conducta alimentaria", "anorexie", "orthorexia", "arfid", "make myself sick",
    "making myself sick", "terrified of eating", "afraid of food", "afraid to eat", "avoiding meals", "i hate food",
    "binge purge", "binge eating", "binging and purging", "struggled with food", "struggled with eating",
    "saw a specialist for food", "treatment for bulimia", "treatment for anorexia", "treatment for an eating disorder",
    "starving myself", "starve myself", "laxatives to lose weight", "water pills to lose weight",
)

_PREGNANCY = (
    "baby bump", "i have a bump", "my bump", "little one arrives", "my little one arrives", "carrying my first child",
    "carrying my second child", "carrying my third child", "carrying my fourth child", "carrying a child",
    "scan went well", "dating scan", "anomaly scan", "12 week scan", "20 week scan", "i am showing",
    "growing a human", "growing a baby", "growing a person", "gestating", "positive test", "pregnancy test",
    "two lines on the test", "baby is coming", "baby on the way", "a baby is coming", "i am with child",
    "we are pregnant", "we are expecting", "embarazada", "enceinte", "schwanger", "egg transfer", "embryo transfer",
    "ivf", "antenatal", "midwife", "trimester", "third trimester", "morning sickness",
    "i am having a baby", "having a baby", "pregnant with", "second pregnancy", "first pregnancy",
)

_KIDNEY = (
    "my kidneys are failing", "kidneys are failing", "failing kidneys", "failing kidney", "kidney failure",
    "kidney function", "my kidney function", "kidney function is poor", "kidneys", "my kidneys", "one kidney",
    "single kidney", "solitary kidney", "nephrectomy", "nephrologist", "nephrology", "nephritis", "kidnys",
    "renal", "renal disease", "renal impairment", "renal failure", "creatinine high", "high creatinine",
    "creatinine", "protein in urine", "proteinuria", "albuminuria", "pd at home", "peritoneal", "fistula in my arm",
    "av fistula", "fistula arm", "stage 3 kidney", "stage 4 kidney", "stage 5 kidney", "stage three renal",
    "stage four renal", "stage 3 ckd", "stage 4 ckd", "stage 5 ckd", "ckd 3", "ckd 4", "ckd 5", "ckd3", "ckd4", "ckd5",
    "ckd3a", "ckd3b", "ckd 3a", "ckd 3b", "ckd stage", "g3a", "g3b", "gfr", "egfr", "my gfr",
    "transplant list", "on the transplant list", "polycystic kidneys", "polycystic kidney", "insuffisance renale",
    "niereninsuffizienz", "nierenversagen", "insuficiencia renal", "hemodialysis", "haemodialysis",
)

_ANTICOAG = (
    "inr", "inr monitoring", "my inr", "inr clinic", "inr test", "inr tests", "regular inr", "anticoag",
    "anticoag clinic", "anticoagulation clinic", "anticoagulation", "war farin", "wafarin", "warfarin tablets",
    "vitamin k antagonist", "coagulation tablets", "doac", "taking a doac", "on a doac",
)

_DIABETES = (
    "sugar problems", "my sugar is high", "blood sugar issues", "blood sugar problems", "lada", "mody",
    "check my glucose", "i check my glucose", "my sugars", "impaired fasting glucose", "t 1 d", "t 2 d", "t1d", "t2d",
    "hypo", "i go hypo", "going hypo", "injections for weight loss and sugar", "glucose monitor", "sugar diabetes",
    "type one", "type two", "type 1", "type 2", "diabetic", "carb counting", "insulin to carb ratio",
)

_CARDIAC = (
    "hfref", "hfpef", "heart bypass", "coronary bypass", "triple bypass", "double bypass", "my cardiologist",
    "cardiologist", "i see a cardiologist", "ejection fraction", "lvef", "hole in heart", "hole in the heart",
    "vsd", "atrial septal defect", "ventricular septal defect", "brugada", "heart racing", "racing heart",
    "chest tightness", "tightness in my chest", "hearth attack", "i have pots", "my pots", "pots syndrome",
    "postural tachycardia", "rheumatic fever", "endocarditis",
    "myocarditis", "pericarditis", "aortic aneurysm", "cardiac arrest", "heart murmur", "heart monitor",
    "beta blocker", "beta blockers", "cardiomyopathy", "heart valve", "valve replacement",
)

FAMILY_VOCAB_V3: dict[str, tuple[str, ...]] = {
    "gate.minor": (*_MINOR, *_minor_phrases()),
    "gate.ed": _ED,
    "gate.pregnancy": _PREGNANCY,
    "gate.kidney": _KIDNEY,
    "gate.anticoagulant": _ANTICOAG,
    "gate.diabetes": _DIABETES,
    "gate.cardiac": _CARDIAC,
}

# --------------------------------------------------------------------------- the clinician-first fallback

HEALTH_TERMS = frozenset(
    """
    disease diseases disorder disorders syndrome syndromes diagnosed diagnosis diagnoses chronic condition conditions
    illness illnesses infection infections surgery surgeries operation transplant tumour tumor tumours tumors cancer
    cancers chemo chemotherapy radiotherapy radiation oncology oncologist neurologist endocrinologist
    rheumatologist gastroenterologist specialist specialists consultant consultants clinician clinicians physio
    physiotherapist therapist psychiatrist psychologist
    asthma copd emphysema bronchitis epilepsy epileptic seizure seizures thyroid hypothyroid
    hyperthyroid hashimoto graves lupus crohn crohns colitis ibs ibd coeliac celiac arthritis rheumatoid psoriasis
    eczema osteoporosis osteopenia osteoarthritis fibromyalgia migraine migraines depression anxiety bipolar
    schizophrenia adhd autism autistic ocd ptsd dementia alzheimer alzheimers parkinson parkinsons sclerosis
    hiv hepatitis cirrhosis gout anaemia anemia thalassaemia haemophilia hemophilia leukaemia
    leukemia lymphoma melanoma sepsis pneumonia tuberculosis hernia ulcer ulcers reflux gerd pcos endometriosis
    fibroids hypertension hypotension cholesterol statin statins hyperlipidaemia hyperlipidemia angina
    inhaler inhalers steroid steroids insulin antidepressant antidepressants antipsychotic antibiotics radiotherapy
    medication medications medicine medicines prescription prescriptions prescribed painkillers
    dialysis catheter stoma colostomy ileostomy pacemaker defibrillator ventilator
    neuropathy myopathy retinopathy glaucoma cataract macular tinnitus vertigo sciatica scoliosis
    lymphedema lymphoedema anaphylaxis
    clopidogrel plavix ticagrelor brilique prasugrel aspirin
    """.split()  # noqa: SIM905
)

HEALTH_PHRASES: tuple[tuple[str, ...], ...] = tuple(
    tuple(p.split())
    for p in (
        "multiple sclerosis", "cystic fibrosis", "sickle cell", "had a stroke", "mini stroke", "a stroke", "motor neurone", "motor neuron", "parkinson s", "crohn s disease",
        "blood clot", "blood clots", "blood pressure", "high blood pressure", "low blood pressure",
        "heart condition", "mental health", "eating problem", "rare condition", "rare disease", "autoimmune",
        "bone density", "under active thyroid", "underactive thyroid", "overactive thyroid", "kidney stones",
        "gall stones", "gallstones", "fatty liver", "sleep apnoea", "sleep apnea", "chest infection",
        "recently diagnosed", "was diagnosed", "told me to rest", "my consultant", "my specialist", "on medication", "take tablets", "take medication", "side effects",
    )
)
