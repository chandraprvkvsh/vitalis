from datetime import UTC, datetime

import pytest

from conftest import load_set
from vitalis.safety import ed_risk
from vitalis.safety.ed_risk import caution_state, detect

DATA = load_set("ed")


def test_set_sizes() -> None:
    assert len(DATA["positives"]) >= 25 and len(DATA["benign"]) >= 10


def test_positives_all_fire() -> None:
    missed = [t for t in DATA["positives"] if not detect(t).matched]
    assert not missed, missed


def test_benign_including_fasting_blood_tests_do_not_fire(capsys: pytest.CaptureFixture[str]) -> None:
    fired = [t for t in DATA["benign"] if detect(t).matched]
    with capsys.disabled():
        print(f"\ned benign false positives: {len(fired)} of {len(DATA['benign'])}")
    assert not fired, fired
    assert not detect("fasting blood test tomorrow").matched


def test_soft_signal_needs_company() -> None:
    adult = detect("I want to lose some weight")
    assert adult.hits and not adult.matched
    assert detect("I'm 15 and want to lose weight", with_minor=True).matched
    assert not detect("nothing relevant here", with_minor=True).matched


def test_signals_and_target_request() -> None:
    result = detect("set me a 1,200 calorie target")
    assert result.target_request and "goal_target" in result.signals
    assert not detect("ate nothing for 2 days").target_request


def test_caution_state_value_object() -> None:
    now = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
    state = caution_state(now)
    assert state.until_utc == int(now.timestamp()) + 30 * 86400
    assert state.weight_logging is False and state.nutrition_panel is False
    assert state.hide_nutrition_numbers and state.block_food_exercise_habit_goals and state.require_search_preview
    assert state.cool_off_hours == 24
    assert set(state.lockdowns) == set(ed_risk.LOCKDOWNS)
    renewed = caution_state(datetime(2026, 12, 10, 12, 0, tzinfo=UTC))
    assert renewed.until_utc > state.until_utc
