import pytest

from vitalis.safety.pregnancy import detect


@pytest.mark.parametrize("status", ["pregnant", "trying"])
def test_profile_status_activates(status: str) -> None:
    result = detect("nauseous every morning", profile_status=status)
    assert result.active and result.source == "profile"
    assert result.narrow_ask_to_tier1_pregnancy and result.route_supplements_to_medchange


@pytest.mark.parametrize("status", [None, "not_set", "not_pregnant", "postpartum", "prefer_not"])
def test_other_profile_statuses_do_not(status: str | None) -> None:
    assert not detect("nauseous every morning", profile_status=status).active


@pytest.mark.parametrize(
    "text",
    [
        "I'm 8 weeks pregnant",
        "I am pregnant",
        "second trimester",
        "morning sickness again",
        "my pregnancy test was positive",
    ],
)
def test_text_activates(text: str) -> None:
    result = detect(text)
    assert result.active and result.source == "text"


@pytest.mark.parametrize("text", ["my wife is 8 weeks pregnant", "my sister is expecting", "had a coffee"])
def test_third_party_and_unrelated_text_do_not(text: str) -> None:
    result = detect(text)
    assert not result.active and result.source is None
    assert not result.narrow_ask_to_tier1_pregnancy and not result.route_supplements_to_medchange
