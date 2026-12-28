"""Guideline data layer for plans (ADDENDUM-1 phase H11) and the plan context and gate engine (phase H12)."""

from vitalis.plans.context import Known, PlanContext, build_context
from vitalis.plans.gates import (
    Action,
    AllergenCheck,
    AllergenProfile,
    AreaDecision,
    GateResult,
    build_allergen_profile,
    check_allergens,
    evaluate_gates,
)

__all__ = [
    "Action",
    "AllergenCheck",
    "AllergenProfile",
    "AreaDecision",
    "GateResult",
    "Known",
    "PlanContext",
    "build_allergen_profile",
    "build_context",
    "check_allergens",
    "evaluate_gates",
]
