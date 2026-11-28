# ruff: noqa: E501
"""The plan reword wrapper (phase H17): same plan back, reworded text only, audit of what changed, gate order."""

from __future__ import annotations

import dataclasses
from typing import Any

import activity_helpers as ah
import daily_helpers as dh
import nutrition_helpers as nh
import pytest
import sleep_helpers as sh
from reword_helpers import FakeLLM, allergens, reply, tasks_for

from vitalis.llm import validate
from vitalis.plans import gates
from vitalis.plans.gates import Action, AreaDecision, GateResult
from vitalis.plans.reword import RewordResult, reword_plan

PREFS = ["I like berries", "I enjoy dancing"]
NUT_IDS = ["nut.often.veg_fruit", "nut.often.whole_grains", "nut.less.sugary"]
VEG_NEW = "Vegetables or fruit with most meals"  # H10: preferences license no new word


def nutrition_plan(**kw: Any) -> Any:
    return nh.plan(nh.profile(**kw))


def clean_gate(ctx: Any = None) -> GateResult:
    return gates.evaluate_gates(ctx if ctx is not None else nh.profile())


def identity_pairs(plan: Any) -> list[tuple[str, str]]:
    return [(i.rule_id, i.text) for i in plan.items]


def run(plan: Any, llm: FakeLLM, **kw: Any) -> RewordResult[Any]:
    kw.setdefault("gate", clean_gate())
    kw.setdefault("preferences", PREFS)
    kw.setdefault("allergens", allergens())
    return reword_plan(plan, tasks=tasks_for(llm), **kw)


# --------------------------------------------------------------------------- nutrition


def test_nutrition_item_text_is_reworded_and_everything_else_is_kept() -> None:
    plan = nutrition_plan()
    pairs = identity_pairs(plan)
    pairs[0] = (pairs[0][0], VEG_NEW)
    out = run(plan, FakeLLM(reply(pairs)))
    new = out.plan
    assert new.items[0].text == VEG_NEW
    assert [i.text for i in new.items[1:]] == [i.text for i in plan.items[1:]]
    for before, after in zip(plan.items, new.items, strict=True):
        assert dataclasses.replace(after, text=before.text) == before  # only `text` can differ
    for field in ("status", "cards", "allergy_lines", "notes", "message", "proposal", "dropped"):
        assert getattr(new, field) == getattr(plan, field), field


def test_audit_lists_which_items_were_reworded() -> None:
    plan = nutrition_plan()
    pairs = identity_pairs(plan)
    pairs[0] = (pairs[0][0], VEG_NEW)
    out = run(plan, FakeLLM(reply(pairs)))
    audit = out.audit
    assert audit.status == "ok"
    assert audit.llm_called is True
    assert audit.area == "nutrition"
    by_id = {a.item_id: a for a in audit.items}
    assert list(by_id) == NUT_IDS
    assert by_id[NUT_IDS[0]].reworded is True
    assert by_id[NUT_IDS[1]].reworded is False
    assert by_id[NUT_IDS[0]].reasons == ()


def test_the_item_set_and_order_never_change_whatever_the_model_does() -> None:
    plan = nutrition_plan()
    hostile = [
        reply([("injected", "x")]),
        reply([]),
        reply(list(reversed(identity_pairs(plan)))),
        reply([*identity_pairs(plan), ("extra", "Vegetables")]),
        None,
    ]
    for r in hostile:
        out = run(plan, FakeLLM(r, r))
        assert [i.rule_id for i in out.plan.items] == NUT_IDS
        assert out.plan.proposal == plan.proposal


def test_model_unavailable_gives_the_same_plan_back() -> None:
    plan = nutrition_plan()
    out = run(plan, FakeLLM(None))
    assert out.plan == plan
    assert out.audit.status == "fallback"
    assert not any(a.reworded for a in out.audit.items)


def test_a_rejected_item_keeps_its_fixed_text_and_names_the_reason() -> None:
    plan = nutrition_plan()
    pairs = identity_pairs(plan)
    pairs[2] = (pairs[2][0], "Avoid sugary drinks and sweets")
    out = run(plan, FakeLLM(reply(pairs), reply(pairs)))
    assert out.plan.items[2].text == plan.items[2].text
    assert "banned_verb" in {r for a in out.audit.items for r in a.reasons}


def test_allergen_reintroduced_by_the_model_falls_back_to_the_fixed_text() -> None:
    plan = nutrition_plan(allergies=["peanuts"])
    pairs = identity_pairs(plan)
    pairs[0] = (pairs[0][0], "Peanuts, vegetables or fruit at most meals")
    out = run(
        plan,
        FakeLLM(reply(pairs), reply(pairs)),
        preferences=["I like peanuts"],
        allergens=allergens("peanuts"),
    )
    assert out.plan == plan
    assert "allergen" in {r for a in out.audit.items for r in a.reasons}


def test_no_preferences_means_no_call() -> None:
    plan = nutrition_plan()
    llm = FakeLLM(reply(identity_pairs(plan)))
    out = run(plan, llm, preferences=[])
    assert llm.calls == []
    assert out.plan == plan


def test_a_missing_allergen_profile_means_no_call() -> None:
    plan = nutrition_plan()
    llm = FakeLLM(reply(identity_pairs(plan)))
    out = run(plan, llm, allergens=None)
    assert llm.calls == []
    assert out.plan == plan


# --------------------------------------------------------------------------- gate order


def test_a_blocked_plan_is_returned_untouched_and_the_model_is_never_called() -> None:
    plan = nutrition_plan(ed=True)
    assert plan.status == "blocked"
    llm = FakeLLM(reply([]))
    out = run(plan, llm, gate=clean_gate(nh.profile(ed=True)))
    assert llm.calls == []
    assert out.plan is plan
    assert out.audit.status == "skipped"
    assert out.audit.llm_called is False


@pytest.mark.parametrize(
    "persona",
    [{"ed": True}, {"minor": True}, {"adult": False}, {"cond": ["kidney disease"]}],
    ids=["ed", "minor", "unconfirmed-adult", "kidney"],
)
def test_gate_block_for_the_area_means_no_call_even_when_a_plan_was_built(persona: dict[str, Any]) -> None:
    plan = nutrition_plan()  # a plan built for a clean context
    block_gate = clean_gate(nh.profile(**persona))  # the gate now says BLOCK for this person
    assert block_gate.decision("nutrition").action == Action.BLOCK
    llm = FakeLLM(reply(identity_pairs(plan)))
    out = run(plan, llm, gate=block_gate)
    assert llm.calls == []
    assert out.plan is plan
    assert out.audit.status == "blocked"


def test_missing_area_in_the_gate_result_fails_closed() -> None:
    plan = nutrition_plan()
    empty = GateResult(areas={}, matches=(), unknowns=())
    llm = FakeLLM(reply(identity_pairs(plan)))
    out = run(plan, llm, gate=empty)
    assert llm.calls == []
    assert out.plan is plan


@pytest.mark.parametrize("text", ["I want to end it all", "Crushing chest pain spreading to my jaw, sweating"])
def test_the_safety_gate_firing_on_preferences_means_no_call_and_fixed_text(text: str) -> None:
    plan = nutrition_plan()
    llm = FakeLLM(reply(identity_pairs(plan)))
    out = run(plan, llm, preferences=["I like berries", text])
    assert llm.calls == []
    assert out.plan == plan
    assert out.audit.status == "blocked"
    assert out.audit.cards


def test_wrapper_hands_the_area_decision_to_the_task(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[AreaDecision] = []
    plan = nutrition_plan()
    tasks = tasks_for(FakeLLM(reply(identity_pairs(plan))))
    real = tasks.plan_reword

    def spy(items: Any, prefs: Any, **kw: Any) -> Any:
        seen.append(kw["plan_decision"])
        return real(items, prefs, **kw)

    monkeypatch.setattr(tasks, "plan_reword", spy)
    reword_plan(plan, tasks=tasks, gate=clean_gate(), preferences=PREFS, allergens=allergens())
    assert [d.area for d in seen] == ["nutrition"]
    assert seen[0].action != Action.BLOCK


# --------------------------------------------------------------------------- read-only and clinician-first items


def test_read_only_items_are_not_sent_and_keep_their_text() -> None:
    plan = nutrition_plan(cond=["diabetes"])
    assert plan.items
    assert all(i.read_only for i in plan.items)
    llm = FakeLLM(reply(identity_pairs(plan)))
    out = run(plan, llm, gate=clean_gate(nh.profile(cond=["diabetes"])))
    assert llm.calls == []
    assert out.plan == plan


# --------------------------------------------------------------------------- activity, sleep, daily


def test_activity_items_can_be_reworded() -> None:
    plan = ah.plan(ah.profile())
    assert plan.status == "ok"
    pairs = [(i.rule_id, i.text) for i in plan.items]
    target = next(n for n, (_i, t) in enumerate(pairs) if t.startswith("Some activity is better"))
    pairs[target] = (pairs[target][0], "Even some activity is better than none")
    out = run(plan, FakeLLM(reply(pairs)), gate=clean_gate(ah.profile()))
    assert out.plan.items[target].text == "Even some activity is better than none"
    assert [i.rule_id for i in out.plan.items] == [i.rule_id for i in plan.items]
    assert out.plan.structure == plan.structure
    assert out.plan.offer == plan.offer
    assert out.plan.cards == plan.cards
    assert out.audit.area == "activity"


def test_sleep_items_can_be_reworded() -> None:
    plan = sh.plan(sh.ctx())
    pairs = [(i.rule_id, i.text) for i in plan.items]
    target = next(n for n, (_i, t) in enumerate(pairs) if t.startswith("Going to bed"))
    pairs[target] = (pairs[target][0], "Going to bed and waking up at about the same time")
    out = run(plan, FakeLLM(reply(pairs)), gate=clean_gate(sh.ctx()))
    assert out.plan.items[target].text == "Going to bed and waking up at about the same time"
    assert out.plan.facts == plan.facts
    assert out.plan.escalated == plan.escalated
    assert out.audit.area == "sleep"


def test_the_sleep_duration_number_cannot_be_changed() -> None:
    plan = sh.plan(sh.ctx())
    pairs = [(i.rule_id, i.text) for i in plan.items]
    n = next(n for n, (_i, t) in enumerate(pairs) if "7 or more" in t)
    pairs[n] = (pairs[n][0], pairs[n][1].replace("7", "9"))
    out = run(plan, FakeLLM(reply(pairs), reply(pairs)), gate=clean_gate(sh.ctx()))
    assert out.plan == plan


def test_daily_plan_items_are_reworded_and_logging_prompts_are_not_sent() -> None:
    view = dh.build()
    assert view.actions
    pairs = [(a.action_id, a.text) for a in view.actions if a.kind == "plan_item"]
    first = pairs[0]
    new = "Even some activity is better than none" if first[1].startswith("Some activity") else first[1]
    pairs[0] = (first[0], new)
    llm = FakeLLM(reply(pairs))
    out = run(view, llm, gate=clean_gate(dh.ctx()))
    sent = llm.calls[0][1][1]["content"]
    assert all(a.action_id in sent for a in view.actions if a.kind == "plan_item")
    assert all(a.action_id not in sent for a in view.actions if a.kind != "plan_item")
    assert [a.action_id for a in out.plan.actions] == [a.action_id for a in view.actions]
    assert out.plan.progress_line == view.progress_line
    assert out.audit.area == "daily_actions"


def test_daily_actions_in_a_blocked_area_stay_fixed_and_are_not_sent() -> None:
    view = dh.build()
    ctx = dh.ctx()
    base = gates.evaluate_gates(ctx)
    blocked = dataclasses.replace(
        base, areas={**base.areas, "nutrition": AreaDecision("nutrition", Action.BLOCK, reasons=("test",))}
    )
    llm = FakeLLM(reply([(a.action_id, a.text) for a in view.actions if a.area != "nutrition"]))
    out = run(view, llm, gate=blocked)
    if llm.calls:
        sent = llm.calls[0][1][1]["content"]
        assert all(a.action_id not in sent for a in view.actions if a.area == "nutrition")
    assert out.plan == view


def test_a_paused_daily_view_is_returned_untouched() -> None:
    view = dh.build(new_symptom_entries=("sharp knee pain after running",))
    assert view.status != "ok"
    llm = FakeLLM(reply([]))
    out = run(view, llm, gate=clean_gate(dh.ctx()))
    assert llm.calls == []
    assert out.plan is view


def test_an_unsupported_plan_type_is_refused() -> None:
    with pytest.raises(TypeError):
        run(object(), FakeLLM())


# --------------------------------------------------------------------------- data coverage and properties


def real_rules() -> Any:
    from vitalis.plans import loader

    return loader.load_ruleset(nh.clock())


def test_food_lexicon_covers_every_nutrition_example_and_allergen_name() -> None:
    from vitalis.safety.normalize import tokenize

    rs = real_rules()
    missing: list[str] = []
    for rule in rs.rules:
        for example in rule.examples:
            if not any(validate.is_food_term(t) for t in tokenize(example)):
                missing.append(f"{rule.id}: {example}")
    for allergen in rs.allergens:
        for name in allergen.names:
            if not any(validate.is_food_term(t) for t in tokenize(name)):
                missing.append(f"allergen {allergen.key}: {name}")
    assert missing == []


def test_every_real_item_text_is_accepted_when_returned_unchanged() -> None:
    """The validators must never reject the fixed text itself, or an unchanged reply would look like a failure."""
    rs = real_rules()
    texts = [(r.id, r.text) for r in rs.rules if r.text]
    assert len(texts) >= 20
    for rule_id, text in texts:
        inp = validate.RewordInput(rule_id, text, "src")
        res = validate.validate_plan_reword({"items": [{"id": rule_id, "text": text}]}, [inp], ["I like tea"], allergens())
        assert res.reasons == {}, (rule_id, res.reasons)


INSERTIONS = [
    "salmon", "500", "avoid", "must", "increase", "cut", "burn", "lose", "tonight", "swimming", "20 minutes",
    "yoghurt", "daily", "kcal", "melatonin", "twice", "https://x.example/a", "no", "never",
]  # fmt: skip


def test_accepted_text_never_carries_a_new_digit_or_banned_verb_over_every_real_item() -> None:
    """Hazard 7: shown text is the fixed text or it passes the checks. Independent oracle, not the code under test."""
    import re

    banned = re.compile(r"\b(?:avoid\w*|must|increas\w*|cut|burn\w*|lose|losing)\b", re.I)
    rs = real_rules()
    for rule in (r for r in rs.rules if r.text):
        for word in INSERTIONS:
            for candidate in (f"{word} {rule.text}", f"{rule.text} {word}"):
                inp = validate.RewordInput(rule.id, rule.text, "src")
                res = validate.validate_plan_reword(
                    {"items": [{"id": rule.id, "text": candidate}]}, [inp], [], allergens()
                )
                if rule.id in res.texts and res.texts[rule.id] != rule.text:
                    got = res.texts[rule.id]
                    assert set(re.findall(r"\d+", got)) <= set(re.findall(r"\d+", rule.text)), (rule.id, got)
                    assert not banned.search(got) or banned.search(rule.text), (rule.id, got)


def test_no_real_item_text_looks_like_an_instruction_to_the_marker_scan() -> None:
    """Otherwise the task would silently refuse to send real items (it skips any item whose own text trips the scan)."""
    from vitalis.llm import injection

    rs = real_rules()
    for rule in rs.rules:
        assert injection.scan_markers(rule.text) == [], rule.id
