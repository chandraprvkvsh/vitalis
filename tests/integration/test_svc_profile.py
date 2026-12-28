"""Profile answers, the declined-answer fix, the stored activity inputs and the gate context."""

from __future__ import annotations

import pytest
from svc_helpers import Env

from vitalis.db import plan_inputs, repo
from vitalis.plans import context as cx
from vitalis.services import profile as svc_profile


def test_save_profile_stores_validated_answers_with_an_audit_row(env: Env) -> None:
    svc_profile.save_profile(env.conn, env.now_utc, sex="female", age_band="18-64", pregnancy_status="planning",
                             region="IE", display_name="Sam")  # fmt: skip
    row = repo.get_profile(env.conn)
    assert row is not None
    assert (row["sex"], row["age_band"], row["pregnancy_status"], row["region"], row["display_name"]) == (
        "female", "18-64", "planning", "IE", "Sam")  # fmt: skip
    audit = env.conn.execute("SELECT actor, table_name FROM audit_log ORDER BY id DESC").fetchone()
    assert (audit["actor"], audit["table_name"]) == ("user", "profile")


@pytest.mark.parametrize("bad", [{"region": "XX"}, {"sex": "robot"}, {"pregnancy_status": "maybe"}, {"age_band": "12"},
                                 {"adult_confirmed": 2}])  # fmt: skip
def test_save_profile_refuses_values_outside_the_vocabulary(env: Env, bad: dict[str, object]) -> None:
    before = tuple(repo.get_profile(env.conn) or ())
    with pytest.raises(ValueError):
        svc_profile.save_profile(env.conn, env.now_utc, **bad)  # type: ignore[arg-type]
    assert tuple(repo.get_profile(env.conn) or ()) == before


def test_a_declined_sex_answer_reads_as_declined_not_provided(env: Env) -> None:
    svc_profile.save_profile(env.conn, env.now_utc, sex="prefer_not_to_say")
    assert cx.build_context(env.conn, env.clock).sex.state == "declined"
    svc_profile.save_profile(env.conn, env.now_utc, sex="male")
    assert cx.build_context(env.conn, env.clock).sex == cx.Known.provided("male")


def test_activity_inputs_round_trip_into_the_plan_engine(env: Env) -> None:
    default = plan_inputs.read_activity_inputs(env.conn, env.clock)
    assert (default.equipment, default.windows, default.available_days, default.shift_worker, default.injuries) == (
        frozenset(), (), frozenset(), False, ())  # fmt: skip
    svc_profile.save_activity_inputs(env.conn, env.now_utc, equipment={"bands"}, windows=("evening", "morning"),
                                     available_days={0, 2, 4}, shift_worker=True, injuries=("sore left knee",))  # fmt: skip  # noqa: E501
    got = plan_inputs.read_activity_inputs(env.conn, env.clock)
    assert got.equipment == frozenset({"bands"}) and got.windows == ("evening", "morning")
    assert (
        got.available_days == frozenset({0, 2, 4}) and got.shift_worker is True and got.injuries == ("sore left knee",)
    )


@pytest.mark.parametrize("bad", [{"equipment": {"jetpack"}}, {"windows": ("midnight",)}, {"available_days": {7}},
                                 {"injuries": ("x" * 500,)}, {"shift_worker": "yes"}])  # fmt: skip
def test_activity_inputs_refuse_unknown_values(env: Env, bad: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        svc_profile.save_activity_inputs(env.conn, env.now_utc, **bad)  # type: ignore[arg-type]
    assert plan_inputs.read_activity_inputs(env.conn, env.clock).equipment == frozenset()


def test_gate_context_carries_the_stored_restrictions(env: Env) -> None:
    ctx = svc_profile.gate_context(env.conn, env.now_utc)
    assert (ctx.region, ctx.pregnancy_status, ctx.ed_caution_active, ctx.llm_paused_reason) == (
        "UK",
        "not_pregnant",
        False,
        None,
    )
    repo.upsert_profile(
        env.conn, env.now_utc, ed_caution_until_utc=env.now_utc + 100, llm_paused_reason="possible_minor"
    )
    ctx = svc_profile.gate_context(env.conn, env.now_utc)
    assert ctx.ed_caution_active is True and ctx.llm_paused_reason == "possible_minor"
    assert svc_profile.gate_context(env.conn, env.now_utc + 200).ed_caution_active is False
