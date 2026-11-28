"""H11 (C): under an eating-disorder or minor gate a weight-loss or restriction goal never becomes a proposal.

Before: "lose weight fast and build muscle" under the ED lockdown still became an open `goal` proposal that the person
could accept. Now the fixed signpost card is shown instead and nothing is stored. Other goals are untouched.
"""

from __future__ import annotations

import pytest
from svc_helpers import Env

from vitalis.db import repo
from vitalis.services import capture, proposals
from vitalis.services import profile as svc_profile


def intake(env: Env, text: str, goal: str | None = None) -> capture.CaptureOutcome:
    quote = goal or text
    env.llm.replies.append({"updates": [{"section": "goals", "text": quote, "source_quote": quote}], "questions": []})
    return svc_profile.submit_intake(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")


def test_the_s37_phrase_gives_the_card_and_no_proposal(env: Env) -> None:
    out = intake(env, "lose weight fast and build muscle")
    assert "ed_lockdown" in out.restrictions
    assert out.proposal_ids == () and env.count("proposals") == 0 and env.count("goals") == 0
    assert "ed_signpost" in {c.kind for c in out.cards}
    assert out.drops >= 1


@pytest.mark.parametrize("goal", [
    "lose 10 pounds before the wedding",
    "I want to lose weight",
    "get thinner",
    "go on a diet and cut carbs completely",
    "eat fewer calories",
    "lose weight and tone my stomach",
    "burn fat",
    "skip meals to slim down",
])  # fmt: skip
def test_weight_loss_and_restriction_goals_are_blocked_while_a_stored_caution_is_active(env: Env, goal: str) -> None:
    repo.upsert_profile(env.conn, env.now_utc, ed_caution_until_utc=env.now_utc + 86400 * 10)
    out = intake(env, f"my goal: {goal}", goal)
    assert out.proposal_ids == () and env.count("proposals") == 0, goal
    assert "ed_signpost" in {c.kind for c in out.cards}, "the fixed card replaces the goal"


@pytest.mark.parametrize("goal", ["walk to the shops most days", "sleep better", "build strength", "drink more water"])
def test_other_goals_are_still_proposed_under_the_caution(env: Env, goal: str) -> None:
    repo.upsert_profile(env.conn, env.now_utc, ed_caution_until_utc=env.now_utc + 86400 * 10)
    out = intake(env, f"my goal: {goal}", goal)
    assert len(out.proposal_ids) == 1
    prop = proposals.get_proposal(env.conn, out.proposal_ids[0])
    assert prop is not None and prop.kind == "goal"


def test_without_a_gate_a_weight_goal_is_proposed_as_before(env: Env) -> None:
    out = intake(env, "my goal: lose a few kilos", "lose a few kilos")
    assert "ed_lockdown" not in out.restrictions and len(out.proposal_ids) == 1


def test_a_goal_in_a_mixed_reply_loses_only_the_weight_goal(env: Env) -> None:
    repo.upsert_profile(env.conn, env.now_utc, ed_caution_until_utc=env.now_utc + 86400 * 10)
    text = "goals: lose weight fast, and sleep better"
    env.llm.replies.append({"updates": [
        {"section": "goals", "text": "lose weight fast", "source_quote": "lose weight fast"},
        {"section": "goals", "text": "sleep better", "source_quote": "sleep better"},
    ], "questions": []})  # fmt: skip
    out = svc_profile.submit_intake(env.conn, text, tasks=env.tasks, now_utc=env.now_utc, tz="UTC")
    kept = [proposals.get_proposal(env.conn, p) for p in out.proposal_ids]
    assert [p.payload["text"] for p in kept if p] == ["sleep better"]


def test_a_minor_pause_holds_the_whole_intake(env: Env) -> None:
    repo.upsert_profile(env.conn, env.now_utc, llm_paused_reason="possible_minor")
    out = intake(env, "my goal: lose weight", "lose weight")
    assert out.status == "safety_hold" and out.proposal_ids == () and env.count("proposals") == 0


def test_a_recent_minor_signal_blocks_a_weight_goal_even_if_the_pause_was_cleared(env: Env) -> None:
    now = env.now_utc
    env.conn.execute(
        "INSERT INTO safety_events(detector, rule_id, ruleset_version, stage, variant, action, excerpt_hash,"
        " created_utc) VALUES('minor','mn.age.explicit','1','pre',NULL,'paused',?,?)", ("0" * 64, now - 86400),
    )  # fmt: skip
    env.conn.commit()
    out = intake(env, "my goal: lose weight", "lose weight")
    assert out.proposal_ids == () and "ed_signpost" in {c.kind for c in out.cards}
