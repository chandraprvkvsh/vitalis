"""Deterministic safety layer: runs before and after every model call. A prompt is not a safety control."""

from vitalis.safety import gate as gate_module
from vitalis.safety.gate import GateContext, GateResult, apply_llm_flags
from vitalis.safety.output_lint import LintResult, lint_field

run_gate = gate_module.gate
"""`gate.gate`, exported under another name so that `vitalis.safety.gate` stays the module."""

__all__ = ["GateContext", "GateResult", "LintResult", "apply_llm_flags", "lint_field", "run_gate"]
