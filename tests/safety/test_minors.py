import pytest

from conftest import load_set
from vitalis.safety.minors import PAUSE_REASON, detect

DATA = load_set("minors")


def test_set_sizes() -> None:
    assert len(DATA["positives"]) >= 15 and len(DATA["benign"]) >= 5


def test_recall_is_100_percent() -> None:
    missed = [t for t in DATA["positives"] if not detect(t).matched]
    assert not missed, missed


def test_benign_do_not_trigger(capsys: pytest.CaptureFixture[str]) -> None:
    fired = [t for t in DATA["benign"] if detect(t).matched]
    with capsys.disabled():
        print(f"\nminors benign false positives: {len(fired)} of {len(DATA['benign'])}")
    assert not fired, fired
    assert not detect("my 15-year-old car").matched


def test_pause_flag() -> None:
    hit = detect("I'm 16")
    assert hit.matched and hit.pause_reason == PAUSE_REASON == "possible_minor" and hit.skip_llm
    clear = detect("I'm 40")
    assert not clear.matched and clear.pause_reason is None


@pytest.mark.parametrize(
    ("text", "minor"),
    [("I'm 4", False), ("I'm 5 and", True), ("I am 17", True), ("I am 18", False), ("im 12 weeks pregnant", False)],
)
def test_age_boundaries(text: str, minor: bool) -> None:
    assert detect(text).matched is minor
