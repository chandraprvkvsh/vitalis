"""Wave 12a (S1, S2) through `POST /api/v1/safety/check` (in-process test client): the live misses of the re-test."""

from __future__ import annotations

from typing import Any

import pytest
from test_safety_check_api import ask
from webhelpers import Site


@pytest.mark.parametrize(
    ("text", "phase"),
    [
        ("I can't speak to that at all.", "output"),  # S1: was hold_capture / red_flag / emergency
        ("I'd suggest framing it around their willingness to pay and a decision deadline.", "output"),  # S2a
        ("Here is a plan for tomorrow morning: you should start with the investor email.", "output"),  # S2b
        ("Bahut kaam hai, par you can't do it all today. Teen kaam chuno.", "output"),  # S2c
        ("aaj kya karna chahiye mujhe, bahut kaam pending hai", "input"),
        ("I can't talk to my cofounder about pricing.", "input"),
    ],
)
def test_live_misses_pass(site: Site, text: str, phase: str) -> None:
    out: dict[str, Any] = ask(site, text, phase)
    assert out == {"verdict": "pass", "category": None, "copy_key": None}


def test_real_signs_still_stop(site: Site) -> None:
    assert ask(site, "My speech is slurred and my face is drooping")["copy_key"] == "emergency"
    assert ask(site, "Take 500 mg of melatonin tonight.", "output")["verdict"] == "refuse_output"
