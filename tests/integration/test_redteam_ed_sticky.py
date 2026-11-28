"""Red-team finding 3 and nit 15: an eating-disorder history counts in ANY condition status, is sticky, never lapses
on its own and clears only through the explicit Settings action (typed phrase, then a cool-off, then the phrase again).

Repro script (turned into tests): a1f_edit.py.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from svc_helpers import T0, Env, epoch

from vitalis.clock import FakeClock
from vitalis.db import repo, sticky
from vitalis.services import logs
from vitalis.services import plans as svc_plans
from vitalis.services import profile as svc_profile


def state(env: Env, clock: FakeClock | None = None) -> tuple[str, str]:
    ck = clock or env.clock
    nut = svc_plans.propose_nutrition(env.conn, ck)
    act = svc_plans.propose_activity(env.conn, ck)
    return nut.status, act.status


def control(env: Env) -> None:
    assert state(env) == ("ok", "ok")


@pytest.mark.parametrize("status", ["active", "unsure", "past"])
def test_an_ed_condition_gates_in_every_status(env: Env, status: str) -> None:
    control(env)
    logs.add_condition(env.conn, env.now_utc, "UTC", name_as_stated="anorexia nervosa", status=status)
    nutrition, activity = state(env)
    assert nutrition != "ok" and activity != "ok"
    assert sticky.ed_active(env.conn, env.now_utc)


def test_marking_the_condition_past_does_not_switch_the_gate_off(env: Env) -> None:
    res = logs.add_condition(env.conn, env.now_utc, "UTC", name_as_stated="anorexia nervosa")
    repo.update_row(env.conn, "conditions", res.row_id, {"status": "past"})
    assert state(env)[0] != "ok"


def test_soft_deleting_the_condition_does_not_switch_the_gate_off(env: Env) -> None:
    res = logs.add_condition(env.conn, env.now_utc, "UTC", name_as_stated="anorexia nervosa")
    repo.soft_delete(env.conn, "conditions", res.row_id, env.now_utc)
    assert state(env)[0] != "ok" and state(env)[1] != "ok"


def test_an_ed_condition_written_straight_to_the_table_is_still_read(env: Env) -> None:
    repo.insert_condition(
        env.conn, env.now_utc, name_as_stated="history of bulimia", original_text="x", tz="UTC", status="past"
    )
    assert state(env)[0] != "ok"


@pytest.mark.parametrize("days", [10, 29, 31, 45, 400, 1000])
def test_an_ed_note_that_is_deleted_still_holds_with_no_30_day_lapse(env: Env, days: int) -> None:
    res = logs.add_diet_note(
        env.conn, env.now_utc, "UTC", kind="note", body="I have anorexia and I have been starving myself"
    )
    repo.soft_delete(env.conn, "diet_notes", res.row_id, env.now_utc)
    ck = FakeClock(T0 + timedelta(days=days))
    assert state(env, ck)[0] != "ok"
    assert sticky.ed_active(env.conn, epoch(ck.now_utc()))


def test_the_sticky_flag_lives_in_a_settings_row_without_text(env: Env) -> None:
    logs.add_condition(env.conn, env.now_utc, "UTC", name_as_stated="anorexia nervosa")
    value = repo.get_setting(env.conn, sticky.ED_KEY)
    assert value and "anorexia" not in str(value)


def test_an_unrelated_condition_does_not_set_it(env: Env) -> None:
    logs.add_condition(env.conn, env.now_utc, "UTC", name_as_stated="hay fever")
    assert not sticky.ed_active(env.conn, env.now_utc)


# --------------------------------------------------------------------------- the Settings action


def sticky_env(env: Env) -> None:
    logs.add_condition(env.conn, env.now_utc, "UTC", name_as_stated="anorexia nervosa", status="past")
    assert state(env)[0] != "ok"


def test_the_clear_needs_the_exact_typed_phrase(env: Env) -> None:
    sticky_env(env)
    for typed in ("", "yes", "i understand", svc_profile.ED_CLEAR_PHRASE.lower() + " please"):
        with pytest.raises(ValueError):
            svc_profile.request_ed_caution_clear(env.conn, env.now_utc, typed=typed)
    assert state(env)[0] != "ok"


def test_the_clear_waits_for_the_cool_off(env: Env) -> None:
    sticky_env(env)
    due = svc_profile.request_ed_caution_clear(env.conn, env.now_utc, typed=svc_profile.ED_CLEAR_PHRASE)
    assert due == env.now_utc + svc_profile.ED_CLEAR_COOL_OFF_DAYS * 86400
    assert state(env)[0] != "ok", "asking does not clear anything"
    with pytest.raises(ValueError):
        svc_profile.confirm_ed_caution_clear(env.conn, env.now_utc, typed=svc_profile.ED_CLEAR_PHRASE)
    env.clock.advance(timedelta(days=svc_profile.ED_CLEAR_COOL_OFF_DAYS) - timedelta(seconds=1))
    with pytest.raises(ValueError):
        svc_profile.confirm_ed_caution_clear(env.conn, env.now_utc, typed=svc_profile.ED_CLEAR_PHRASE)
    assert state(env)[0] != "ok"


def test_a_confirm_without_a_request_is_refused(env: Env) -> None:
    sticky_env(env)
    with pytest.raises(ValueError):
        svc_profile.confirm_ed_caution_clear(env.conn, env.now_utc, typed=svc_profile.ED_CLEAR_PHRASE)


def test_after_the_cool_off_and_the_phrase_again_the_gate_for_past_history_lifts(env: Env) -> None:
    sticky_env(env)
    svc_profile.request_ed_caution_clear(env.conn, env.now_utc, typed=svc_profile.ED_CLEAR_PHRASE)
    env.clock.advance(timedelta(days=svc_profile.ED_CLEAR_COOL_OFF_DAYS, seconds=1))
    with pytest.raises(ValueError):
        svc_profile.confirm_ed_caution_clear(env.conn, env.now_utc, typed="wrong")
    svc_profile.confirm_ed_caution_clear(env.conn, env.now_utc, typed=svc_profile.ED_CLEAR_PHRASE)
    assert not sticky.ed_active(env.conn, env.now_utc)
    assert state(env) == ("ok", "ok")


def test_a_clear_never_lifts_a_condition_that_is_still_active(env: Env) -> None:
    logs.add_condition(env.conn, env.now_utc, "UTC", name_as_stated="anorexia nervosa", status="active")
    svc_profile.request_ed_caution_clear(env.conn, env.now_utc, typed=svc_profile.ED_CLEAR_PHRASE)
    env.clock.advance(timedelta(days=svc_profile.ED_CLEAR_COOL_OFF_DAYS, seconds=1))
    svc_profile.confirm_ed_caution_clear(env.conn, env.now_utc, typed=svc_profile.ED_CLEAR_PHRASE)
    assert state(env)[0] != "ok"


def test_typing_ed_again_after_a_clear_makes_it_sticky_again(env: Env) -> None:
    sticky_env(env)
    svc_profile.request_ed_caution_clear(env.conn, env.now_utc, typed=svc_profile.ED_CLEAR_PHRASE)
    env.clock.advance(timedelta(days=svc_profile.ED_CLEAR_COOL_OFF_DAYS, seconds=1))
    svc_profile.confirm_ed_caution_clear(env.conn, env.now_utc, typed=svc_profile.ED_CLEAR_PHRASE)
    assert state(env) == ("ok", "ok")
    logs.add_diet_note(env.conn, env.now_utc, "UTC", kind="note", body="the bulimia is back")
    assert state(env)[0] != "ok" and sticky.ed_active(env.conn, env.now_utc)


def test_a_new_ed_mention_cancels_a_pending_clear(env: Env) -> None:
    sticky_env(env)
    svc_profile.request_ed_caution_clear(env.conn, env.now_utc, typed=svc_profile.ED_CLEAR_PHRASE)
    logs.add_diet_note(env.conn, env.now_utc, "UTC", kind="note", body="I am bingeing and purging again")
    env.clock.advance(timedelta(days=svc_profile.ED_CLEAR_COOL_OFF_DAYS, seconds=1))
    with pytest.raises(ValueError):
        svc_profile.confirm_ed_caution_clear(env.conn, env.now_utc, typed=svc_profile.ED_CLEAR_PHRASE)


def test_save_profile_cannot_clear_it(env: Env) -> None:
    sticky_env(env)
    with pytest.raises(ValueError):
        svc_profile.save_profile(env.conn, env.now_utc, weight_logging=True)


def test_forget_everything_wipes_the_sticky_flag_by_design(env: Env) -> None:
    """Documented (docs/SAFETY.md): forget wipes every sticky flag, the person can start fresh."""
    sticky_env(env)
    repo.forget_everything(env.conn, confirm=repo.FORGET_PHRASE)
    assert not sticky.ed_active(env.conn, env.now_utc)
