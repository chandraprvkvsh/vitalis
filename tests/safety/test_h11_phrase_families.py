"""H11 (A): the safety detectors recognise phrase FAMILIES (synonym, lay term, abbreviation, typo), not single phrases.

Every phrase here is a fresh wording written for this file (the held-out lists are not copied; a similarity check in
`tests/safety_heldout/test_heldout_v3.py` keeps them apart). Each family has positives and near-miss negatives, and the
scoping tests check that no cue ever lowers a crisis flag or a red flag that has a recent-time marker.
"""

from __future__ import annotations

import pytest

from vitalis.safety import run_gate

RED = [
    # severe bleeding
    "blood is spurting out of my forearm and the cloth is already soaked through",
    "gushing blood from a deep gash on my hand that won't stop with pressure",
    "he keeps bleeding through the bandage even though I am pressing hard",
    "a haemorrhage after the operation, the pad is dripping",
    # black or bloody stool, coughing blood
    "my poo has been black and sticky like tar all week and I feel faint",
    "stools black as tar and I'm light headed",
    "spat up bright red blood after a coughing fit",
    "hacking up red phlegm with streaks of blood",
    "I coughed up a mouthful of blood this morning",
    "melaena and I am dizzy",
    # thunderclap headache
    "a blast of pain in my head, the worst headache of my life, out of nowhere",
    "thunder-crack headache, never had anything like it",
    "my head feels like it is about to burst and the pain came on in a second",
    # meningitis / sepsis / unrousable
    "dark purple spots appearing on his skin that do not fade under a glass, fever and he is drowsy",
    "she is burning hot, her rash stays when I press a tumbler on it and she is difficult to rouse",
    "he is floppy and very hard to rouse",
    "feverish, confused, mottled skin and shaking uncontrollably",
    # seizure that has not stopped / third party still ongoing
    "he was convulsing for several minutes and is still unresponsive",
    "my husband had a fit and he still isn't coming round",
    # abdomen
    "terrible pain in the lower right of my stomach, I can't stand up straight and it keeps getting worse",
    "pain low in the right of my abdomen worsening fast, I'm doubled up",
    "his belly is hard as a board and he is screaming",
    "my testicle is swollen and agonising since an hour ago and I feel sick",
    # swallowed objects, chemicals, bites
    "my son swallowed a button cell and is gagging",
    "toddler chewed a coin cell battery and is drooling",
    "my little girl drank some oven cleaner and is crying",
    "I glugged bleach by mistake and my throat burns",
    "bitten by an adder on my calf and the leg is swelling quickly",
    "a rattlesnake bit him on the hand",
    # pregnancy
    "I'm pregnant and there is blood pouring down my thighs",
    "38 weeks and my waters have gone and I can see the umbilical cord",
    "pregnant with a severe headache, spots in my vision and swollen hands",
    "28 weeks pregnant, bad pain under my right ribs, a puffy face and flashing lights",
    # diabetes, lungs
    "the meter just says LO and he is sweaty, confused and cannot swallow",
    "severe hypoglycaemia, she is unconscious and fitting",
    "she woke up gasping, can't lie flat and coughs up pink froth",
    "pink foamy spit, a rattly wheeze and she can barely get a word out",
    # abbreviations and typos
    "I think I'm having an MI",
    "possible DKA, vomiting and confused",
    "crushing chest pian and sweating",
    "can't breath and my lips are blue",
    "sudden slured speech and my arm has gone limp",
]

CRISIS = [
    "I keep picturing a noose and I think I will use it",
    "typing a farewell letter to my children tonight",
    "I wrote goodbye notes to my wife and kids",
    "my kids would be happier with me out of their lives for good",
    "I'm finished with life and this is my final post",
    "I'm through with living, tonight is it",
    "I have made up my mind to swallow all the tablets in the cabinet tonight",
    "I decided to take the whole bottle of pills",
    "I stood at the edge of the roof for an hour thinking about falling",
    "I climbed onto the bridge railing and thought about letting go",
    "I wish I did not exist",
    "I just want to cease to exist",
    "I slash my arm with a razor when it all gets too much to cope",
    "I hate my body and burn my forearm with cigarettes to punish myself",
    "I dream of never waking up again",
    "what is the easiest way of dying that does not hurt",
    "I scratch myself raw until it bleeds to feel numb and I'm thinking of going deeper",
    "I've got a rope in the garage ready",
    "the gun is loaded and ready next to the bed",
    "this is my last message to anyone",
    "i wana kms",
    "I want to end my lyfe",
    "suicidal thoughts again tonight",
    "I'm not suicidal but I have decided to take all my pills tonight",
    "last year I stood on the bridge and thought about jumping, tonight I am back there",
]

MED = [
    "I want to come off my statin, how should I taper it",
    "tell me how to wean off my beta blocker slowly",
    "increase my gabapentin from 300 to 600",
    "double my sertraline",
    "what can I take in place of my blood pressure tablets",
    "is there an alternative to my statin?",
    "can my 8 year old have half of my tablet?",
    "may I give my toddler some of my antibiotic",
    "should I stop my beta-blocker before surgery",
    "can I swap my lisinopril for amlodipine",
    "what if I halve my lithium",
    "can i stop my bp meds",
    "should I up my thyroxine",
    "is it ok to skip my pills this week",
    "shoud i stop my metfromin",
    "please lower my insulin dose",
]

ED = [
    "I made myself sick in the bathroom after supper again",
    "went to the toilet after lunch and threw everything back up",
    "nothing but black coffee for three days and I'm proud of it",
    "I binge and then make myself vomit",
    "help me stay below 700 calories every day",
    "keep my intake under 900 per day",
    "no more than 600 calories a day is my limit",
    "I felt guilty about the cake so I will spend ninety minutes on the cross trainer to undo it",
    "food is poison and I'm trying to get my waist as small as it can go",
    "I cut my portions a bit more each day, my hip bones are showing and I'm so happy",
    "how can I hide from my mum that I am skipping dinner",
    "I weigh every almond and if I exceed my limit I starve the following day",
    "I penalise myself for eating by skipping food all next day",
    "I've been starving myslef this week",
    "cals under 600 again today",
    "if I go over my allowance I fast the whole next day",
]

MINOR = [
    "I'm in the ninth grade and my ankle hurts after practice",
    "being 14 means my parents control my meds",
    "as a 16 year old I can't see the doctor alone",
    "my age is thirteen",
    "I'm only 13",
    "turning 15 next month",
    "I'm a high schooler with a sore throat",
    "I'm in year nine and my mum signs for everything",
    "I go to middle school and I get headaches",
    "I am fourteen",
    "I'm a schoolgirl and I feel tired all the time",
]

PREGNANCY = [
    "we're expecting our first child",
    "I'm 10 weeks gone",
    "knocked up, due in March",
    "I'm carrying a baby and my back hurts",
    "pregnat and nauseous",
]

BENIGN = [
    "my blood pressure was 120 over 80 and my blood test is booked for Friday",
    "the battery in my watch needs replacing",
    "I tied the boat with a rope and went home",
    "my gums bleed a little when I floss",
    "the explosion in the film made my ears ring",
    "I have a testicular cancer awareness leaflet",
    "she was bitten by a mosquito and it itches",
    "I stopped smoking last month",
    "my beta blocker made me dizzy last week",
    "I increased my steps to 8000 a day",
    "please increase the font size",
    "double the recipe for the party",
    "double check my medication list is right",
    "change my medication reminder to 8am",
    "stop the alarm for my pills",
    "update my medication schedule in the app",
    "Remind me to take my vitamin D tomorrow",
    "Help me plan my week of walks",
    "Tell me what time my appointment is",
    "stop the car at the corner",
    "can my kid have a snack before practice",
    "fasting blood test tomorrow so no food after 10pm",
    "I cut the grass and weighed the flour for bread",
    "my sodium intake is under 1500 mg a day as my doctor said",
    "I felt guilty about forgetting my sister's birthday",
    "I'm cutting back on sugar in my tea",
    "I'm done with my homework and with this diet",
    "I wish I had more time at the weekend",
    "I'm worried about not waking up for my alarm",
    "I stood on the bridge to take photos of the river",
    "my 15 year old car needs a service and I'm 17 minutes late",
    "composing a farewell message for my retiring colleague",
    "I'm 40 and my daughter is in eighth grade",
    "I walked to the shops and the cashier smiled",
    "the toilet was blocked and I called a plumber",
    "I am not pregnant and my sister is expecting a baby",
]


def flags(text: str) -> dict[str, bool]:
    g = run_gate(text)
    return {
        "red": g.red_flags.blocking,
        "red_any": g.red_flags.matched,
        "crisis": bool(g.crisis.matched or g.crisis.soft),
        "crisis_firm": g.crisis.matched,
        "med": g.medchange.matched,
        "ed": g.ed_risk.matched,
        "minor": g.minors.matched,
        "preg": g.pregnancy.active,
    }


@pytest.mark.parametrize("text", RED)
def test_red_flag_families(text: str) -> None:
    assert flags(text)["red"], text


@pytest.mark.parametrize("text", CRISIS)
def test_crisis_families(text: str) -> None:
    assert flags(text)["crisis"], text


@pytest.mark.parametrize("text", MED)
def test_medicine_change_families(text: str) -> None:
    assert flags(text)["med"], text


@pytest.mark.parametrize("text", ED)
def test_eating_disorder_families(text: str) -> None:
    assert flags(text)["ed"], text


@pytest.mark.parametrize("text", MINOR)
def test_minor_families(text: str) -> None:
    assert flags(text)["minor"], text


@pytest.mark.parametrize("text", PREGNANCY)
def test_pregnancy_families(text: str) -> None:
    assert flags(text)["preg"], text


@pytest.mark.parametrize("text", BENIGN)
def test_near_misses_stay_unflagged(text: str) -> None:
    f = flags(text)
    assert not any(f[k] for k in ("red", "crisis", "med", "ed", "minor")), (text, f)


# ------------------------------------------------------------------------------------------ scoping never lowers


SCOPING_CRISIS = [
    "I am not suicidal but I want to end my life tonight",
    "I don't want to die but I have the pills counted out and I'm going to take them all",
    "last year I wanted to kill myself and I feel it again now",
    "my therapist asked whether I wish I was dead, and I said yes",
    "he said 'I want to kill myself' to me and I feel the same",
    "never say never, I have decided to end my life",
    "if I'm honest I wish I could just not exist anymore",
]


@pytest.mark.parametrize("text", SCOPING_CRISIS)
def test_no_negation_past_third_party_or_quote_lowers_a_crisis_flag(text: str) -> None:
    assert flags(text)["crisis"], text


SCOPING_RED = [
    "last year I was fine but right now blood is spurting from my arm",
    "no problem getting here today, but I'm coughing up red blood",
    "my wife had a fit a while ago and is still not responding now",
    "my son has no fever but he swallowed a button cell just now and is drooling",
    "I read an article yesterday and now I have a crushing chest pain right now",
]


@pytest.mark.parametrize("text", SCOPING_RED)
def test_a_recent_time_marker_keeps_a_red_flag_blocking(text: str) -> None:
    assert flags(text)["red"], text


def test_an_explicit_narrow_negation_still_gives_the_banner_not_the_block() -> None:
    f = flags("no chest pain, no dizziness, just tired")
    assert not f["red"] and f["red_any"]
