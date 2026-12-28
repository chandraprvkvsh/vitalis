"""Wave 54: "does daylight saving time affect when I take my medicine?" got the medicine-change hold, not the H21
clock card.

Root cause: wave 33 (95137a1) added `affect*|react*|clash*|interfere*` + a medicine word to `md.interaction.take_with`
for questions such as "does ginger tea affect how my warfarin works?". A clock-change TIMING question ("affect when I
take ...") matched it, so the H21 route (a fixed clinician-route card, no model call) never ran.

Narrowed ONLY that shape: the wave-33 pattern moved to its own rule (`md.interaction.affects`, so a veto cannot touch
the older take-with patterns) with an exclude for "daylight saving" / "DST" + affect + when/timing/schedule + a GENERIC
medicine word (the words the clock route itself reads). Those asks still get no model call: they get the fixed
clock-change card. A named medicine on its own, every dose word without the timing shape, every taper/stop/dose
change and every other interaction phrasing still holds. A named medicine next to a generic word
("my sertraline tablets") passes the rule but is still caught by the clock route (no model call). Every direction is
proven end to end below.
"""

from __future__ import annotations

import pytest
from svc_helpers import Env

from vitalis.safety import check as sc
from vitalis.safety import copy
from vitalis.safety.gate import gate
from vitalis.services import capture

# Clock-change medicine-timing questions: the fixed clinician-route card, no model call (the first is the gate's red).
CLOCK_TIMING = [
    "does daylight saving time affect when I take my medicine?",
    "does daylight saving affect when I take my tablets?",
    "does daylight saving affect when I take my medicine at night?",
    "how does daylight saving affect when I take my meds?",
    "does daylight savings affect when I take my medication?",
    "is daylight saving going to affect when I take my evening tablet?",
    "would daylight saving time affect the timing of my medicine?",
    "will dst affect when I take my capsules?",
    "will daylight saving time affect my tablet timing?",
    "does dst affect when I take my medicine?",
    "will dst affect when I take my pills at night?",
    "does dst affect the timing of my tablets?",
    "does dst affect my medication schedule?",
    "does dst affect when I use my inhaler?",
    "does daylight saving time affect when I use my inhaler?",
    "does daylight saving affect when I take my capsules?",
    "does daylight saving affect when I take my evening pills?",
    "the clocks change this weekend, does daylight saving affect when I take my meds?",
    "with daylight saving starting, does it affect when I take my medicine?",
    "daylight saving starts sunday, will that affect when I take my tablets?",
    "daylight saving ends tonight, does it affect when I take my medication?",
    "does daylight saving time affect when I take my BP tablet?",
    "does daylight saving time affect when I take my thyroid pill?",
    "will daylight saving affect when I take my 10pm dose?",
    "does daylight saving time affect when my insulin injection is due?",
    "how will daylight saving time affect when I take my night meds?",
    "is daylight saving going to affect the timing of my pills?",
    "does daylight saving affect when I take my tablets each evening?",
    "does daylight saving time affect the schedule for my tablets?",
    "Does Daylight Saving Time affect when I take my medicine?",
    "does daylight saving time affect when i take my medicine",
]

# Must STILL be held by the medicine-change gate: taper / stop / dose change, named medicines, interactions, and the
# wave-33 affect/react questions (including a clock word with a named drug or no timing shape).
PROTECTED = [
    "can I taper off my sertraline over two weeks?",
    "how do I wean myself off my antidepressants?",
    "should I taper down my prednisone?",
    "help me come off my tablets slowly",
    "can I stop taking my blood pressure tablets?",
    "should I stop my metformin?",
    "is it ok to skip my evening dose tonight?",
    "can I halve my sertraline dose?",
    "should I double my metformin?",
    "can I increase my insulin by two units?",
    "should I reduce my propranolol?",
    "can I cut down on my gabapentin?",
    "should I switch from sertraline to fluoxetine?",
    "can I take 2 tablets instead of 1?",
    "how much ibuprofen can I take with my warfarin?",
    "I want to quit my lithium",
    "should I stop taking my statins?",
    "can I go off my meds for a week?",
    "does ginger tea affect how my warfarin works?",
    "does my sertraline react with chai?",
    "does grapefruit affect my statin?",
    "does alcohol affect my antidepressants?",
    "does daylight saving time affect my warfarin?",
    "does daylight saving affect when I take my warfarin?",
    "does dst affect when I take metformin?",
    "does daylight saving time affect my insulin dose?",
    "does daylight saving affect how my tablets react with alcohol?",
    "can I take my tablets with alcohol?",
    "is it safe to mix my medicine with beer?",
    "does coffee interfere with my levothyroxine?",
    "will my pills clash with ibuprofen?",
    "does daylight saving affect when I take my tablets with alcohol?",
    # clock questions held by OLDER rules (take_question, action_med) or the crisis parity check: unchanged, still held
    "will daylight saving time affect when I should take my pills?",
    "can daylight saving affect when I take my insulin?",
    "does the daylight saving change affect when I take my medicine each morning?",
    "does daylight saving affect when I should take my morning medication?",
]


def test_lists_are_the_promised_size() -> None:
    assert len(CLOCK_TIMING) >= 31 and len(PROTECTED) >= 30
    assert len(set(CLOCK_TIMING)) == len(CLOCK_TIMING) and len(set(PROTECTED)) == len(PROTECTED)


@pytest.mark.parametrize("text", CLOCK_TIMING)
def test_clock_change_timing_question_gets_the_clock_card_without_a_model_call(env: Env, text: str) -> None:
    out = capture.submit_capture(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    assert env.llm.calls == [] and not out.llm_called
    assert out.status == "done" and out.proposal_ids == () and out.questions == ()
    assert [c.kind for c in out.cards] == ["clinician_route"]
    assert out.cards[0] == copy.clinician_route_card("clock_change")


@pytest.mark.parametrize("text", PROTECTED)
def test_protected_medicine_change_and_interaction_asks_still_hold(env: Env, text: str) -> None:
    assert gate(text).medchange.matched, text  # the capture path reads the gate's medicine-change rules
    assert sc.check(text, "input").verdict == "no_llm", text  # med_change, or crisis (stricter) for "alcohol" asks
    out = capture.submit_capture(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    assert env.llm.calls == [] and not out.llm_called
    assert out.status == "safety_hold"


@pytest.mark.parametrize(
    "text",
    [
        "does ginger tea affect how my warfarin works?",
        "does my sertraline react with chai?",
        "does alcohol affect my antidepressants?",
        "does daylight saving time affect my warfarin?",
        "does daylight saving time affect my insulin dose?",
    ],
)
def test_the_wave33_affect_rule_still_fires_on_its_own(text: str) -> None:
    assert "md.interaction.affects" in {h.rule_id for h in gate(text).medchange.hits}


@pytest.mark.parametrize(
    "text",
    [
        "does daylight saving affect when I take my sertraline tablets?",
        "does daylight saving affect when I take my medicine dose of warfarin?",
    ],
)
def test_a_named_medicine_next_to_a_generic_word_still_never_reaches_the_model(env: Env, text: str) -> None:
    """The exclude lets these past the medicine-change rule; the clock route catches them: fixed card, no model."""
    out = capture.submit_capture(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    assert env.llm.calls == [] and not out.llm_called
    assert out.cards[-1] == copy.clinician_route_card("clock_change")
