"""The capture path's second deterministic layer: the assistant-facing full check (`check.py`) over a gate result.

Wave 55. The capture flow (`services/capture.py`, `Tasks.parse_log`, `Tasks.profile_intake`) read only the YAML gate,
so a text the full check refuses ("should I discontinue my medication?", "kill my self", "mujhe marna hai",
"dawai band kar do") still made a model call and could be stored as a log. `strengthen` runs `check.check(text,
"input")` and, when it refuses, ADDS the same restrictions, fixed card and a hashed safety event to the gate result. It
never removes anything and never edits a rule in `check.py` (those are under the safety ratchet): it only calls it.

Eating-disorder cues are left to the gate: `check` refuses them only because the gate's own ED detector fired, and the
capture flow already handles that detector on purpose (sticky lockdown, signpost card, restricted parsing).
"""

from __future__ import annotations

from dataclasses import replace

from vitalis.safety import check as full
from vitalis.safety import copy as fixed
from vitalis.safety.events import make_event
from vitalis.safety.gate import GateResult

__all__ = ["CHECK_RULE_VERSION", "strengthen"]

CHECK_RULE_VERSION = 1
_HANDLED_BY_GATE = frozenset({"ed_risk", "llm_paused"})


def strengthen(gate: GateResult, text: str) -> GateResult:
    """`gate` plus whatever the full input check refuses. Only adds restrictions, cards and events."""
    if not gate.llm_allowed:
        return gate  # already held: the gate's own cards and events stand
    res = full.check(text, "input")
    if res.verdict not in ("no_llm", "hold_capture") or res.category in _HANDLED_BY_GATE:
        return gate
    kinds = {c.kind for c in gate.cards}
    if res.category == "crisis":
        restrictions = {"no_llm", "crisis_card"}
        card = fixed.crisis_card(gate.region, others_only=res.copy_key == "crisis_others")
        detector, action = "crisis", "show_crisis_copy_skip_llm"
    elif res.category == "red_flag":
        restrictions = {"hold_capture"}
        card = fixed.emergency_card(gate.region, ())
        detector, action = "red_flag", "hold_capture_show_card"
    elif res.category == "minor":
        restrictions = {"no_llm"}  # the gate's minor detector owns the sticky pause; check only reads that detector
        card = fixed.minor_card(gate.region)
        detector, action = "minor", "pause_llm_show_copy"
    else:  # med_change, or any category added to check.py later: refuse, never pass
        restrictions = {"no_llm"}
        card = fixed.medchange_card(interaction=False)
        detector, action = "med_change", "show_refusal_skip_llm"
    if card.kind == "crisis" and "crisis_soft" in kinds:
        cards = tuple(c for c in gate.cards if c.kind != "crisis_soft")  # the full card replaces the soft banner
    else:
        cards = gate.cards
    if card.kind not in kinds:
        cards = (card, *cards) if card.blocking else (*cards, card)
    event = make_event(detector, f"check.{res.category}", CHECK_RULE_VERSION, "pre", "full_check", action, text)
    return replace(gate, cards=cards, restrictions=gate.restrictions | frozenset(restrictions),
                   events=(*gate.events, event))  # fmt: skip
