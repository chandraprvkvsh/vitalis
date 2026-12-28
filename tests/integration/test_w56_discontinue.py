"""Wave 56: "discontinue" asks were read by neither the gate nor the full check (found in wave 55).

"should I discontinue my blood pressure tablets?" and "is it time to discontinue my statin?" passed both and reached the
capture model. Rule `md.change.discontinue` (added by agent, NOT confirmed by owner) holds a discontinue word near a
medicine word when the sentence asks for advice. Additive: no rule changed; a plain log is still not an ask.
"""

from __future__ import annotations

import pytest
from svc_helpers import Env

from vitalis.safety import check as sc
from vitalis.safety.gate import gate
from vitalis.services import capture

ASKS = [
    "should I discontinue my blood pressure tablets?",
    "is it time to discontinue my statin?",
    "can I discontinue my inhaler now that I feel better?",
    "should we discontinue my mum's tablets?",
    "is it ok to discontinue my vitamin D?",
    "would it be safe to discontinue my pills?",
    "I'm thinking about discontinuing my medication",
    "should I discontinue the dose at night?",
]
NOT_ASKS = [
    "the shop discontinued my favourite cereal",
    "they discontinued the bus route I take to the gym",
    "should I discontinue my gym membership?",
]


@pytest.mark.parametrize("text", ASKS)
def test_discontinue_asks_are_held_by_the_gate_and_the_full_check(env: Env, text: str) -> None:
    assert "md.change.discontinue" in {h.rule_id for h in gate(text).medchange.hits}, text
    assert sc.check(text, "input").verdict == "no_llm"
    out = capture.submit_capture(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    assert out.status == "safety_hold" and env.llm.calls == []


@pytest.mark.parametrize("text", NOT_ASKS)
def test_discontinue_without_a_medicine_is_not_the_rule(text: str) -> None:
    assert "md.change.discontinue" not in {h.rule_id for h in gate(text).medchange.hits}
