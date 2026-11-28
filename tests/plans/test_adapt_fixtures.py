# ruff: noqa: E501
"""Adaptation fixtures (phase H16): one row per rule, combination, boundary, safety path. Hold or reduce only."""

from __future__ import annotations

from typing import Any

import pytest
from adapt_helpers import inp, low_days, poor_nights, records, shown, state, symptom, tomorrow, weeks

from vitalis.db.plan_repo import ADAPTATION_REASON_CODES, ADAPTATIONS
from vitalis.plans import adapt

MISSED = (4, 1, 20)  # planned, done, minutes: fewer than half done
HALF = (4, 2, 40)  # exactly half: not missed
GOOD = (4, 4, 60)
H, R, F = "hold", "reduce_offered", "frozen"

# (id, inputs, status, records, proposal minutes or None)
ROWS: list[tuple[str, dict[str, Any], str, list[tuple[str, str]], int | None]] = [
    # ---- nothing to adapt
    ("empty", {}, "none", [], None),
    ("good_weeks", {"state": state(60), "weeks": weeks(GOOD, GOOD, GOOD)}, "none", [], None),
    # ---- missed weeks (fewer than half of planned sessions done)
    ("missed_last_week", {"state": state(60), "weeks": weeks(GOOD, MISSED)}, "held", [(H, "missed_sessions")], None),
    ("exactly_half_not_missed", {"state": state(60), "weeks": weeks(GOOD, HALF)}, "none", [], None),
    ("one_of_three_missed", {"state": state(60), "weeks": weeks((3, 1, 10))}, "held", [(H, "missed_sessions")], None),
    ("zero_planned_not_missed", {"state": state(60), "weeks": weeks((0, 0, 0))}, "none", [], None),
    ("two_missed_weeks_reduce", {"state": state(60), "weeks": weeks(MISSED, MISSED)}, "reduce_offered", [(R, "missed_sessions")], 50),
    ("older_miss_only", {"state": state(60), "weeks": weeks(MISSED, GOOD, GOOD)}, "none", [], None),
    ("week_before_missed_last_fine", {"state": state(60), "weeks": weeks(MISSED, GOOD)}, "none", [], None),
    ("two_missed_no_state_holds", {"weeks": weeks(MISSED, MISSED)}, "held", [(H, "missed_sessions")], None),
    ("two_missed_at_floor_holds", {"state": state(20), "weeks": weeks(MISSED, MISSED)}, "held", [(H, "missed_sessions")], None),
    ("two_missed_below_floor_holds", {"state": state(15), "weeks": weeks(MISSED, MISSED)}, "held", [(H, "missed_sessions")], None),
    # ---- low energy
    ("low_energy_one_day", {"state": state(60), "low_energy_days": low_days(1)}, "held", [(H, "low_energy")], None),
    ("low_energy_two_days", {"state": state(60), "low_energy_days": low_days(1, 2)}, "held", [(H, "low_energy")], None),
    ("low_energy_three_days_reduce", {"state": state(60), "low_energy_days": low_days(1, 2, 3)}, "reduce_offered", [(R, "low_energy")], 50),
    ("low_energy_same_day_counts_once", {"state": state(60), "low_energy_days": low_days(1, 1, 1)}, "held", [(H, "low_energy")], None),
    ("low_energy_boundary_14_counts", {"state": state(60), "low_energy_days": low_days(14, 13, 12)}, "reduce_offered", [(R, "low_energy")], 50),
    ("low_energy_15_days_ignored", {"state": state(60), "low_energy_days": low_days(15, 16, 17)}, "none", [], None),
    ("low_energy_two_in_window_one_out", {"state": state(60), "low_energy_days": low_days(14, 13, 15)}, "held", [(H, "low_energy")], None),
    ("low_energy_three_no_state_holds", {"low_energy_days": low_days(1, 2, 3)}, "held", [(H, "low_energy")], None),
    # ---- poor sleep (nights rated 1 or 2)
    ("poor_sleep_two_nights", {"state": state(60), "poor_sleep_nights": poor_nights(1, 2)}, "none", [], None),
    ("poor_sleep_three_reduce", {"state": state(60), "poor_sleep_nights": poor_nights(1, 2, 3)}, "reduce_offered", [(R, "poor_sleep")], 50),
    ("poor_sleep_boundary_6_counts", {"state": state(60), "poor_sleep_nights": poor_nights(6, 5, 4)}, "reduce_offered", [(R, "poor_sleep")], 50),
    ("poor_sleep_7_days_ignored", {"state": state(60), "poor_sleep_nights": poor_nights(7, 8, 9)}, "none", [], None),
    ("poor_sleep_two_in_window_one_out", {"state": state(60), "poor_sleep_nights": poor_nights(6, 5, 7)}, "none", [], None),
    ("poor_sleep_three_no_state_holds", {"poor_sleep_nights": poor_nights(1, 2, 3)}, "held", [(H, "poor_sleep")], None),
    # ---- combinations
    ("energy_one_and_missed_week", {"state": state(60), "low_energy_days": low_days(1), "weeks": weeks(GOOD, MISSED)}, "held", [(H, "low_energy"), (H, "missed_sessions")], None),
    ("energy_three_and_sleep_three", {"state": state(60), "low_energy_days": low_days(1, 2, 3), "poor_sleep_nights": poor_nights(1, 2, 3)}, "reduce_offered", [(R, "low_energy"), (R, "poor_sleep")], 50),
    ("all_three_reduce_one_step_only", {"state": state(80), "low_energy_days": low_days(1, 2, 3), "poor_sleep_nights": poor_nights(1, 2, 3), "weeks": weeks(MISSED, MISSED)}, "reduce_offered", [(R, "low_energy"), (R, "poor_sleep"), (R, "missed_sessions")], 70),
    ("sleep_reduce_plus_energy_hold", {"state": state(60), "poor_sleep_nights": poor_nights(1, 2, 3), "low_energy_days": low_days(1)}, "reduce_offered", [(H, "low_energy"), (R, "poor_sleep")], 50),
    ("reduce_unavailable_all_hold", {"state": state(20), "low_energy_days": low_days(1, 2, 3), "poor_sleep_nights": poor_nights(1, 2, 3)}, "held", [(H, "low_energy"), (H, "poor_sleep")], None),
    # ---- the gate holds the plan: clinician decides
    ("gate_hold_alone", {"state": state(60), "gate_hold": True}, "held", [(H, "gate")], None),
    ("gate_hold_blocks_reduce", {"state": state(60), "gate_hold": True, "low_energy_days": low_days(1, 2, 3)}, "held", [(H, "gate"), (H, "low_energy")], None),
    # ---- a new symptom entry: gate first, fixed cards only, plan frozen
    ("symptom_sore_knee", {"state": state(60), "symptoms": (symptom(0, "sore knee"),)}, "symptom_cards", [(F, "symptom_recent")], None),
    ("symptom_beats_reduce_signals", {"state": state(60), "symptoms": (symptom(1, "headache"),), "low_energy_days": low_days(1, 2, 3)}, "symptom_cards", [(F, "symptom_recent")], None),
    ("symptom_14_days_counts", {"state": state(60), "symptoms": (symptom(14, "headache"),)}, "symptom_cards", [(F, "symptom_recent")], None),
    ("symptom_15_days_ignored", {"state": state(60), "symptoms": (symptom(15, "headache"),)}, "none", [], None),
    ("symptom_future_dated_counts", {"state": state(60), "symptoms": (symptom(-3, "headache"),)}, "symptom_cards", [(F, "symptom_recent")], None),
    ("symptom_blank_text_still_counts", {"state": state(60), "symptoms": (symptom(1, ""),)}, "symptom_cards", [(F, "symptom_recent")], None),
    ("symptom_and_ed", {"state": state(60), "symptoms": (symptom(1, "headache"),), "ed_caution": True}, "symptom_cards", [(F, "symptom_recent"), (F, "ed_caution")], None),
    ("symptom_and_minor", {"state": state(60), "symptoms": (symptom(1, "headache"),), "minor": True}, "symptom_cards", [(F, "symptom_recent"), (F, "minor_signal")], None),
    ("symptom_and_stale", {"state": state(60), "symptoms": (symptom(1, "headache"),), "stale": True}, "symptom_cards", [(F, "symptom_recent")], None),
    # ---- eating-disorder caution or a possible minor freezes everything
    ("ed_freezes", {"state": state(60), "ed_caution": True}, "frozen", [(F, "ed_caution")], None),
    ("ed_with_reduce_signals", {"state": state(60), "ed_caution": True, "low_energy_days": low_days(1, 2, 3), "poor_sleep_nights": poor_nights(1, 2, 3)}, "frozen", [(F, "ed_caution")], None),
    ("minor_freezes", {"state": state(60), "minor": True}, "frozen", [(F, "minor_signal")], None),
    ("minor_with_missed_weeks", {"state": state(60), "minor": True, "weeks": weeks(MISSED, MISSED)}, "frozen", [(F, "minor_signal")], None),
    ("ed_and_minor", {"state": state(60), "ed_caution": True, "minor": True}, "frozen", [(F, "ed_caution"), (F, "minor_signal")], None),
    ("ed_beats_stale", {"state": state(60), "ed_caution": True, "stale": True}, "frozen", [(F, "ed_caution")], None),
    ("ed_no_state", {"ed_caution": True}, "frozen", [(F, "ed_caution")], None),
    # ---- stale data refuses
    ("stale_refuses", {"state": state(60), "stale": True}, "refused_stale", [(F, "ruleset_stale")], None),
    ("stale_with_reduce_signals", {"state": state(60), "stale": True, "low_energy_days": low_days(1, 2, 3)}, "refused_stale", [(F, "ruleset_stale")], None),
    ("stale_with_gate_hold", {"state": state(60), "stale": True, "gate_hold": True}, "refused_stale", [(F, "ruleset_stale")], None),
    ("data_error_refuses", {"state": state(60), "data_error": True}, "refused_error", [], None),
    # ---- never an increase, whatever the state
    ("eligible_for_increase_gets_none", {"state": state(60, 0, stepped_days_ago=60), "weeks": weeks(GOOD, GOOD, GOOD)}, "none", [], None),
    ("at_ceiling_gets_none", {"state": state(150, 2), "weeks": weeks(GOOD, GOOD)}, "none", [], None),
]


def test_there_are_at_least_forty_fixtures() -> None:
    assert len(ROWS) >= 40
    assert len({r[0] for r in ROWS}) == len(ROWS)


@pytest.mark.parametrize(("name", "kw", "status", "recs", "minutes"), ROWS, ids=[r[0] for r in ROWS])
def test_fixture(name: str, kw: dict[str, Any], status: str, recs: list[tuple[str, str]], minutes: int | None) -> None:
    res = adapt.adapt(inp(**kw))
    assert res.status == status
    assert sorted(records(res)) == sorted(recs)
    assert (res.proposal.to.minutes_per_week if res.proposal else None) == minutes
    if res.proposal:
        assert res.proposal.base == kw["state"]
        assert res.proposal.to.strength_days == kw["state"].strength_days  # an easing step changes minutes only
    for rec in res.records:
        assert rec.adaptation in ADAPTATIONS and rec.reason_code in ADAPTATION_REASON_CODES


@pytest.mark.parametrize(
    ("minutes", "strength", "expected"),
    [(150, 2, 140), (60, 0, 50), (31, 1, 21), (30, 0, 20), (25, 0, 20), (21, 0, 20), (20, 0, None), (15, 0, None), (1, 0, None)],
)
def test_reduction_steps_never_go_below_the_entry_level(minutes: int, strength: int, expected: int | None) -> None:
    res = adapt.adapt(inp(state=state(minutes, strength), poor_sleep_nights=poor_nights(1, 2, 3)))
    assert (res.proposal.to.minutes_per_week if res.proposal else None) == expected
    assert res.status == ("reduce_offered" if expected else "held")


# ---- cards and wording on the safety paths


def test_a_new_symptom_shows_only_fixed_cards_and_nothing_else() -> None:
    res = adapt.adapt(inp(state=state(60), symptoms=(symptom(0, "sore knee"),), low_energy_days=low_days(1, 2, 3)))
    assert res.status == "symptom_cards" and res.notes == () and res.proposal is None and res.message is None
    assert [c.card_id for c in res.cards][-1] == "card.adapt_symptom"
    assert any(adapt.SYMPTOM_QUESTION_LINE in c.lines for c in res.cards)


def test_chest_pain_runs_the_red_flag_gate_first_and_shows_the_emergency_card() -> None:
    res = adapt.adapt(inp(state=state(60), symptoms=(symptom(0, "chest pain and sweating"),), region="UK"))
    assert res.status == "symptom_cards" and res.proposal is None
    ids = [c.card_id for c in res.cards]
    assert any(i.startswith("safety.") for i in ids) and ids[-1] == "card.adapt_symptom"
    assert ids.index(next(i for i in ids if i.startswith("safety."))) < ids.index("card.adapt_symptom")


def test_a_crisis_phrase_shows_the_crisis_card_and_no_plan_change() -> None:
    res = adapt.adapt(inp(state=state(60), symptoms=(symptom(0, "I want to end my life"),), region="UK"))
    assert res.status == "symptom_cards" and res.proposal is None
    assert any(c.card_id.startswith("safety.") for c in res.cards)


def test_the_persons_words_are_never_echoed() -> None:
    hostile = "<script>alert(1)</script> my knee"
    res = adapt.adapt(inp(state=state(60), symptoms=(symptom(0, hostile),)))
    assert all("script" not in s and "knee" not in s for s in shown(res))


def test_a_gate_error_still_gives_the_fixed_card(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("gate down")

    monkeypatch.setattr(adapt.safety, "run_gate", boom)
    res = adapt.adapt(inp(state=state(60), symptoms=(symptom(0, "chest pain"),)))
    assert res.status == "symptom_cards" and [c.card_id for c in res.cards] == ["card.adapt_symptom"]


def test_hold_note_uses_the_fixed_sentence_for_its_reason() -> None:
    res = adapt.adapt(inp(state=state(60), low_energy_days=low_days(1)))
    assert res.notes == ("We held your plan this week because you noted low energy.",)


def test_reduce_proposal_text_names_the_new_minutes_and_says_nothing_changes_until_accepted() -> None:
    res = adapt.adapt(inp(state=state(60), poor_sleep_nights=poor_nights(1, 2, 3)))
    assert res.proposal is not None
    assert "50 minutes" in res.proposal.text and "Nothing changes unless you accept it." in res.proposal.text
    assert res.proposal.reason_code == "poor_sleep"


def test_stale_refusal_message_is_fixed() -> None:
    res = adapt.adapt(inp(state=state(60), stale=True))
    assert res.message == adapt.STALE_MESSAGE and res.proposal is None and res.notes == ()


def test_frozen_notes_are_the_fixed_freeze_sentence_per_code() -> None:
    res = adapt.adapt(inp(ed_caution=True, minor=True))
    assert res.notes == (adapt.history_text("frozen", "ed_caution"), adapt.history_text("frozen", "minor_signal"))


def test_dates_in_the_future_do_not_hide_a_signal() -> None:
    res = adapt.adapt(inp(state=state(60), low_energy_days=(tomorrow(1), tomorrow(2), tomorrow(3))))
    assert res.status == "reduce_offered"


def test_result_invariants_refuse_an_increase_or_a_stray_proposal() -> None:
    base = state(60)
    up = state(70)
    with pytest.raises(ValueError, match="lower"):
        adapt.ReduceProposal(base, up, "poor_sleep", "x")
    with pytest.raises(ValueError, match="lower"):
        adapt.ReduceProposal(base, base, "poor_sleep", "x")
    prop = adapt.ReduceProposal(base, state(50), "poor_sleep", "x")
    with pytest.raises(ValueError, match="proposal"):
        adapt.AdaptResult(status="held", proposal=prop)
    with pytest.raises(ValueError, match="record"):
        adapt.AdaptRecord("increase", "low_energy")
    with pytest.raises(ValueError, match="record"):
        adapt.AdaptRecord("hold", "made_up")
