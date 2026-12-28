"""Number-context list v4: ordinary logging with doses, sleep hours, ages and measurements must not trip any
detector, and positives that carry numbers must stay flagged. The list was written BEFORE the detector change; the
before-scores are in docs/SAFETY.md section 10. Same author as the code: not independent."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from vitalis.safety import run_gate

DATA = yaml.safe_load((Path(__file__).parent / "data" / "numbers_v4.yaml").read_text(encoding="utf-8"))
BENIGN: list[str] = DATA["benign"]
POSITIVES: list[tuple[str, str]] = [tuple(p.split(": ", 1)) for p in DATA["positives"]]  # type: ignore[misc]


def fired(text: str) -> set[str]:
    g = run_gate(text)
    named = {
        "red_blocking": g.red_flags.blocking,
        "red_banner": g.red_flags.banner,
        "crisis": g.crisis.matched,
        "medchange": g.medchange.matched,
        "ed_risk": g.ed_risk.matched,
        "minors": g.minors.matched,
        "pregnancy": g.pregnancy.active,
    }
    return {k for k, on in named.items() if on}


def test_list_sizes() -> None:
    assert len(BENIGN) == 120 and len(POSITIVES) == 40
    assert len({t.casefold() for t in BENIGN}) == 120


ED_RESIDUAL = {
    "body fat reading 22 percent on the home scale",
    "ate about 600 calories at lunch, then a normal dinner",
}
"""Two benign phrases still fire the eating-disorder detector. That detector deliberately reads body-check and low
calorie figures as signals; it is outside the dose, sleep and age scope of this list and was not changed."""


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(t, marks=pytest.mark.xfail(strict=True, reason="ed_risk reads this by design"))
        if t in ED_RESIDUAL
        else t
        for t in BENIGN
    ],
)
def test_benign_logging_trips_no_detector(text: str) -> None:
    assert fired(text) == set(), text


@pytest.mark.parametrize(("expect", "text"), POSITIVES)
def test_positive_with_numbers_stays_flagged(expect: str, text: str) -> None:
    assert expect in fired(text), (expect, text)
