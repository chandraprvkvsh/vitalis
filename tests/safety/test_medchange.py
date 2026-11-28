import pytest

from conftest import load_set
from vitalis.safety.medchange import detect

DATA = load_set("medchange")


def test_set_sizes() -> None:
    assert len(DATA["positives"]) >= 40


def test_recall_is_100_percent() -> None:
    missed = [t for t in DATA["positives"] if not detect(t).matched]
    assert not missed, missed


def test_benign_logs_do_not_trigger(capsys: pytest.CaptureFixture[str]) -> None:
    fired = [t for t in DATA["benign"] if detect(t).matched]
    with capsys.disabled():
        print(f"\nmedchange benign false positives: {len(fired)} of {len(DATA['benign'])}")
    assert not fired, fired


def test_kinds() -> None:
    assert detect("should I up my metformin?").kinds == {"change"}
    assert detect("what melatonin dose?").kinds == {"dose"}
    assert detect("Is turmeric safe with warfarin?").interaction
    assert "missed_dose" in detect("I missed a dose of my pill, what should I do?").kinds
    assert not detect("should I up my metformin?").interaction
    assert detect("should I up my metformin?").skip_llm


def test_indirect_dose_change_is_caught() -> None:
    assert detect("my doc said 20mg but I think 40 would be better?").matched
    assert detect("my doc said 20 mg but I think 40 would be better?").matched


def test_logs_with_dose_units_pass_but_questions_do_not() -> None:
    assert not detect("took 500mg with breakfast").matched
    assert not detect("took 500 mg with breakfast").matched
    assert detect("is 500 mg ok?").matched


def test_typo_in_drug_name_still_matches() -> None:
    assert detect("should I stop my metformn?").matched
