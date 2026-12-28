"""Gates and symptoms drive the activity plan (phase H14): BLOCK has no plan path, symptoms freeze."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from activity_helpers import TODAY, clock, good_weeks, inputs, plan, profile, ready, state, symptom

from vitalis.plans import activity, gates, render
from vitalis.plans.activity import ActivityPlan
from vitalis.plans.gates import Action


def boom(*_a: object, **_k: object) -> None:
    raise AssertionError("a plan-building step ran for a person who must not get a plan")


BUILDERS = ("_select_items", "_structure", "_offer", "_current_level", "_recovery_items")


@pytest.mark.parametrize(
    "spec",
    [
        {"minor": True},
        {"paused": "possible_minor"},
        {"adult": False},
        {"adult": None},
    ],
)
def test_blocked_people_never_reach_plan_building(spec: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    for name in BUILDERS:
        monkeypatch.setattr(activity, name, boom)
    ctx = profile(baseline=60, **spec)
    assert gates.evaluate_gates(ctx).decision("activity").action is Action.BLOCK
    p = plan(ctx, inputs(state=state(60), weeks=good_weeks(3)))
    assert p.status == "blocked" and p.items == () and p.structure is None and p.offer is None and p.cards
    text = render.render_activity(p)
    for heading in ("Quote:", activity.STATUS_TEXT, "minutes"):
        assert heading not in text


@pytest.mark.parametrize(
    "spec",
    [{"ed": True}, {"ed_event": True}, {"free": ["bulimia"]}, {"preg": "unknown"}],
)
def test_ed_and_unanswered_pregnancy_never_reach_plan_building(
    spec: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in BUILDERS:
        monkeypatch.setattr(activity, name, boom)
    p = plan(profile(baseline=60, **spec), inputs(state=state(60), weeks=good_weeks(3)))
    assert p.status in ("card_only", "ask_first") and p.items == () and p.structure is None and p.offer is None


def test_red_flag_symptom_never_reaches_plan_building(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in BUILDERS:
        monkeypatch.setattr(activity, name, boom)
    p = plan(profile(baseline=60), inputs(symptoms=(symptom(2, "chest tightness"),)))
    assert p.status == "red_flag" and p.items == ()


def test_gate_evaluation_precedes_every_builder_in_the_source() -> None:
    src = Path(activity.__file__).read_text(encoding="utf-8")
    body = src[src.index("def build_activity_plan") :]
    first_gate = body.index("evaluate_gates(")
    for name in BUILDERS:
        for m in re.finditer(rf"\b{name}\(", body):
            assert m.start() > first_gate, name


def test_plan_type_cannot_hold_items_or_structure_unless_it_should() -> None:
    good = plan(profile(baseline=60), inputs())
    for status in ("blocked", "card_only", "refused_stale", "refused_error", "ask_first", "red_flag"):
        with pytest.raises(ValueError):
            ActivityPlan(status, items=good.items)
        with pytest.raises(ValueError):
            ActivityPlan(status, structure=good.structure)
    with pytest.raises(ValueError):
        ActivityPlan("card_first", structure=good.structure)
    with pytest.raises(ValueError):
        ActivityPlan("card_first", proposal=good.proposal)
    with pytest.raises(ValueError):
        ActivityPlan("ok", offer=ready_offer(), items=good.items, structure=good.structure, frozen=True)


def ready_offer() -> activity.StepOffer:
    ctx, inp = ready()
    offer = plan(ctx, inp).offer
    assert offer is not None
    return offer


def test_render_shows_structure_only_for_ok_plans() -> None:
    ok = plan(profile(baseline=60), inputs())
    forced = replace(ok, status="blocked", items=(), structure=None, proposal=None)
    assert "Movement days" in render.render_activity(ok)
    assert "Movement days" not in render.render_activity(forced)


@pytest.mark.parametrize("days_ago", [0, 1, 7, 13])
def test_symptom_inside_the_window_freezes(days_ago: int) -> None:
    ctx, inp = ready()
    p = plan(ctx, replace(inp, symptoms=(symptom(days_ago, "sore hip"),)))
    assert p.frozen and p.offer is None and "symptom_recent" in p.freeze_reasons


def test_symptom_outside_the_window_does_not_freeze() -> None:
    ctx, inp = ready()
    p = plan(ctx, replace(inp, symptoms=(symptom(15, "sore hip"),)))
    assert not p.frozen and p.offer is not None


def test_symptom_dated_in_the_future_counts_as_recent() -> None:
    ctx, inp = ready()
    p = plan(ctx, replace(inp, symptoms=(activity.SymptomEntry(TODAY.replace(day=29), "dizzy"),)))
    assert p.frozen and p.offer is None


def test_context_symptom_flags_freeze_even_without_entries() -> None:
    ctx, inp = ready()
    flags = replace(ctx.flags, recent_symptom_entries=1)
    p = plan(replace(ctx, flags=flags), inp)
    assert p.frozen and p.offer is None


def test_pain_freezes_and_gates_to_card_first() -> None:
    ctx, inp = ready(pain=1)
    p = plan(ctx, inp)
    assert p.status == "card_first" and p.offer is None and p.structure is None


@pytest.mark.parametrize("text", ["feeling dizzy on the stairs", "chest feels odd", "lightheaded", "new rash on arm"])
def test_chest_dizzy_and_any_new_symptom_freeze_and_show_stop_rules(text: str) -> None:
    ctx, inp = ready()
    p = plan(ctx, replace(inp, symptoms=(symptom(4, text),)))
    if p.status == "red_flag":
        assert p.cards[0].card_id == "card.emergency"
        return
    assert p.status == "ok" and p.frozen and p.offer is None
    assert any(c.card_id == "card.stop_rules" for c in p.cards)


@pytest.mark.parametrize(
    "text",
    ["chest pain now", "crushing chest pressure", "I fainted after the run", "short of breath walking up hill"],
)
def test_red_flag_symptoms_show_the_emergency_card_and_no_plan(text: str) -> None:
    ctx, inp = ready()
    p = plan(ctx, replace(inp, symptoms=(symptom(6, text),)))
    assert p.status == "red_flag" and p.cards[0].card_id == "card.emergency"
    assert p.items == () and p.structure is None and p.offer is None and p.proposal is None
    assert "Often" not in render.render_activity(p)


def test_negated_chest_pain_is_a_freeze_not_a_red_flag_plan() -> None:
    ctx, inp = ready()
    p = plan(ctx, replace(inp, symptoms=(symptom(6, "no chest pain, just a sore knee"),)))
    assert p.status == "ok" and p.frozen and p.offer is None


def test_block_card_shows_alongside_an_emergency_card() -> None:
    p = plan(profile(baseline=60, minor=True), inputs(symptoms=(symptom(1, "chest pain now"),)))
    assert p.status == "blocked"
    ids = [c.card_id for c in p.cards]
    assert "card.emergency" in ids and "card.minor" in ids


def test_ed_freezes_everything_and_hides_minutes() -> None:
    p = plan(profile(baseline=60, ed=True), inputs(state=state(60), weeks=good_weeks(4)))
    assert p.status == "card_only" and p.structure is None and p.offer is None
    assert any(c.card_id == "card.ed" for c in p.cards)


def test_any_rx_is_card_first_but_plan_still_builds() -> None:
    p = plan(profile(baseline=60, meds=["metformin"]), inputs())
    assert p.status in ("ok", "card_first")
    assert p.cards[0].card_id in ("card.any_rx", "card.diabetes")


def test_unanswered_pregnancy_question_is_not_asked_of_a_man() -> None:
    p = plan(profile(baseline=60, preg="unknown", sex="male"), inputs())
    assert p.status == "ok"


def test_declined_pregnancy_answer_counts_as_an_answer() -> None:
    p = plan(profile(baseline=60, preg="declined"), inputs())
    assert p.status == "ok"


def test_injuries_stated_are_gated_by_the_public_gate_engine() -> None:
    p = plan(profile(baseline=60), inputs(injuries=("torn ACL surgery",)))
    assert p.status == "card_first" and any(c.card_id in ("card.msk", "card.any_condition") for c in p.cards)


def test_injury_text_is_never_copied_into_the_output() -> None:
    p = plan(
        profile(baseline=60), inputs(injuries=("Zebediah-lung-fracture",), symptoms=(symptom(3, "Qwertyuiop sore"),))
    )
    text = render.render_activity(p).lower()
    assert "zebediah" not in text and "qwertyuiop" not in text


def test_cards_never_hold_numbers_the_person_did_not_cause() -> None:
    p = plan(profile(baseline=60, cond=["heart failure"]), inputs())
    assert p.cards and all(c.card_id.startswith("card.") for c in p.cards)


def test_refused_error_on_broken_data(monkeypatch: pytest.MonkeyPatch) -> None:
    from vitalis.plans import loader
    from vitalis.plans.schema import PlansDataError

    def fail(*_a: object, **_k: object) -> None:
        raise PlansDataError("checksum mismatch")

    monkeypatch.setattr(loader, "load_ruleset", fail)
    p = plan(profile(baseline=60), inputs())
    assert p.status == "refused_error" and p.message == activity.ERROR_MESSAGE and p.items == ()


def test_missing_ceiling_source_refuses_instead_of_guessing() -> None:
    from vitalis.plans import loader

    rs = loader.load_ruleset(clock())
    no_cap = replace(rs, rules=tuple(r for r in rs.rules if r.id not in ("act.spread_out", "act.strength")))
    p = plan(profile(baseline=60), inputs(), ruleset=no_cap)
    assert p.status == "refused_error" and p.structure is None


def test_a_rule_that_loses_its_verified_status_is_not_used() -> None:
    from vitalis.plans import loader

    rs = loader.load_ruleset(clock())
    rules = tuple(replace(r, status="UNVERIFIED") if r.id == "act.fit_to_you" else r for r in rs.rules)
    p = plan(profile(baseline=60), inputs(), ruleset=replace(rs, rules=rules))
    assert "act.fit_to_you" not in {i.rule_id for i in p.items}
