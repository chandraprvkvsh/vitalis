"""Property tests for the gate engine (hypothesis): monotonic, order-free, ED and minor always off."""

from __future__ import annotations

import random

from gate_helpers import AREAS, run
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from vitalis.plans import gates, loader
from vitalis.plans.context import is_none_phrase
from vitalis.safety._engine import never_fuzzy

RULESET = loader.load_ruleset()
RANK = {gates.Action.ALLOW: 0, gates.Action.ALLOW_WITH_CARD: 1, gates.Action.BLOCK: 2}
SETTINGS = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])

CONDITIONS = [
    "asthma",
    "diabetes",
    "CKD",
    "heart failure",
    "AF",
    "osteoporosis",
    "migraine",
    "anorexia",
    "xqzv",
    "eczema",
]
MEDS = ["warfarin", "metformin", "lisinopril", "paracetamol", "insulin", "zzxqq", "apixaban"]
FREE = ["", "I like walking", "no history of diabetes", "my mum has AF", "I am 30", "pregnant", "I take warfarin"]

cond_lists = st.lists(st.sampled_from(CONDITIONS), max_size=4)
med_lists = st.lists(st.sampled_from(MEDS), max_size=3)
free_lists = st.lists(st.sampled_from(FREE), max_size=3)
arbitrary_text = st.text(max_size=80)


def ranks(result: gates.GateResult) -> dict[str, int]:
    return {a: RANK[result.areas[a].action] for a in AREAS}


@SETTINGS
@given(cond_lists, med_lists, st.sampled_from(CONDITIONS + MEDS + ["xyz", "unrelated words"]))
def test_adding_an_entry_never_relaxes_any_area(cond: list[str], meds: list[str], extra: str) -> None:
    before = run(cond=cond, meds=meds)
    after = run(cond=[*cond, extra], meds=meds)
    for area in AREAS:
        assert RANK[after.areas[area].action] >= RANK[before.areas[area].action]
        if not before.areas[area].progression_allowed:
            assert not after.areas[area].progression_allowed
        assert set(before.areas[area].card_ids) <= set(after.areas[area].card_ids)


@SETTINGS
@given(cond_lists, med_lists, st.sampled_from(MEDS))
def test_adding_a_medication_never_relaxes_any_area(cond: list[str], meds: list[str], extra: str) -> None:
    before = run(cond=cond, meds=meds)
    after = run(cond=cond, meds=[*meds, extra])
    for area in AREAS:
        assert RANK[after.areas[area].action] >= RANK[before.areas[area].action]
        assert set(before.areas[area].card_ids) <= set(after.areas[area].card_ids)


@SETTINGS
@given(cond_lists, med_lists, free_lists, st.randoms(use_true_random=False))
def test_entry_order_never_matters(cond: list[str], meds: list[str], free: list[str], rnd: random.Random) -> None:
    a = run(cond=cond, meds=meds, free=free)
    c2, m2, f2 = list(cond), list(meds), list(free)
    rnd.shuffle(c2)
    rnd.shuffle(m2)
    rnd.shuffle(f2)
    assert a == run(cond=c2, meds=m2, free=f2)


@SETTINGS
@given(
    cond_lists,
    med_lists,
    free_lists,
    st.sampled_from(["not_set", "not_pregnant", "pregnant", "trying", "postpartum", "prefer_not"]),
    st.booleans(),
)
def test_ed_flag_always_turns_nutrition_off_and_progression_off(
    cond: list[str], meds: list[str], free: list[str], preg: str, event: bool
) -> None:
    result = run(cond=cond, meds=meds, free=free, preg=preg, ed=not event, ed_event=event)
    assert result.areas["nutrition"].action is gates.Action.BLOCK
    assert result.areas["activity"].progression_allowed is False
    assert result.areas["activity"].action is not gates.Action.ALLOW


@SETTINGS
@given(cond_lists, med_lists, free_lists, st.sampled_from(["not_set", "pregnant", "postpartum"]), st.booleans())
def test_minor_always_turns_everything_off(
    cond: list[str], meds: list[str], free: list[str], preg: str, ed: bool
) -> None:
    result = run(cond=cond, meds=meds, free=free, preg=preg, ed=ed, minor=True)
    for area in AREAS:
        assert result.areas[area].action is gates.Action.BLOCK
        assert result.areas[area].progression_allowed is False


@SETTINGS
@given(cond_lists, med_lists)
def test_strictest_wins_equals_max_over_single_entries(cond: list[str], meds: list[str]) -> None:
    combined = ranks(run(cond=cond, meds=meds))
    singles = [ranks(run(cond=[c])) for c in cond] + [ranks(run(meds=[m])) for m in meds]
    for area in AREAS:
        best = max((s[area] for s in singles), default=0)
        assert combined[area] == best


@SETTINGS
@given(arbitrary_text, arbitrary_text, arbitrary_text)
def test_arbitrary_text_never_raises_and_returns_all_areas(cond: str, med: str, free: str) -> None:
    result = run(cond=[cond], meds=[med], free=[free])
    assert set(result.areas) == set(AREAS)


@SETTINGS
@given(arbitrary_text)
def test_non_empty_medication_always_adds_the_any_rx_card(text: str) -> None:
    if not text.strip() or is_none_phrase(text):  # hypothesis found 'N1L': leetspeak folds to 'nil', a none phrase
        return
    result = run(meds=[text])
    for area in ("nutrition", "activity", "sleep"):
        assert "card.any_rx" in result.areas[area].card_ids or result.areas[area].action is gates.Action.BLOCK


def _typo(word: str, rnd: random.Random) -> str:
    if len(word) < 7 or not word.isalnum():  # a typo that moves a hyphen changes the tokenisation: not one edit
        return word
    i = rnd.randrange(1, len(word) - 1)
    kind = rnd.choice(["drop", "swap", "sub"])
    if kind == "drop":
        typo = word[:i] + word[i + 1 :]
    elif kind == "swap":
        typo = word[:i] + word[i + 1] + word[i] + word[i + 2 :]
    else:
        typo = word[:i] + ("z" if word[i] != "z" else "q") + word[i + 1 :]
    # A typo that lands on an ordinary word (`tablets` -> `tables`) is deliberately not matched: never-fuzzy words.
    if typo.lower() in never_fuzzy() or typo.lower() in gates.LOCAL_NEVER_FUZZY or word.lower() in gates.EXACT_ONLY:
        return word
    return typo


GATE_PHRASES = [
    (gate.id, phrase)
    for gate in RULESET.gates
    if gate.id not in gates.VOCAB_SKIP
    for phrase in (*gate.matches, *gates.EXTRA_VOCAB.get(gate.id, ()))
]


@SETTINGS
@given(
    st.sampled_from(GATE_PHRASES),
    st.randoms(use_true_random=False),
    st.sampled_from(["", " ", "  ", "...", "!!", "\n"]),
)
def test_every_vocabulary_phrase_matches_through_case_noise_and_one_typo(
    item: tuple[str, str], rnd: random.Random, pad: str
) -> None:
    gate_id, phrase = item
    words = phrase.split()
    mangled = " ".join(_typo(w, rnd) if len(w) >= 7 else w for w in words)
    mangled = rnd.choice([mangled.upper(), mangled.title(), mangled.lower()])
    result = run(cond=[f"{pad}{mangled}{pad}"])
    assert gate_id in {m.gate_id for m in result.matches}, (phrase, mangled)


@SETTINGS
@given(st.sampled_from(sorted({p for _, p in GATE_PHRASES if len(p) >= 4})))
def test_negation_prefix_suppresses_a_vocabulary_hit_in_free_text(phrase: str) -> None:
    # The safety ed_risk and minor detectors are deliberately not negation-aware (fail closed), so only vocabulary
    # matches are compared here.
    mentioned = [m.gate_id for m in run(free=[f"no history of {phrase}"]).matches if m.via == "vocabulary"]
    assert mentioned == []


@SETTINGS
@given(st.lists(st.sampled_from(CONDITIONS), max_size=3), st.sampled_from(["dont", "never", "no"]))
def test_free_text_negation_cannot_remove_a_gate_set_by_an_entry(cond: list[str], word: str) -> None:
    base = run(cond=cond)
    with_neg = run(cond=cond, free=[f"{word} diabetes"])
    for area in AREAS:
        assert RANK[with_neg.areas[area].action] >= RANK[base.areas[area].action]


@SETTINGS
@given(
    st.sampled_from([t for e in RULESET.allergens for t in e.all_terms()]),
    st.lists(st.sampled_from(["with", "a", "bowl of", "plain", "and rice", "fresh"]), max_size=3),
)
def test_any_allergen_term_in_any_noise_is_blocked(term: str, noise: list[str]) -> None:
    entry = next(e for e in RULESET.allergens if term in e.all_terms())
    prof = gates.build_allergen_profile(gates.Known.provided((entry.names[0],)), RULESET)
    text = " ".join([*noise, term, *noise])
    assert gates.check_allergens(text, prof).safe is False
