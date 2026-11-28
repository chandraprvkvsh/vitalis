"""Scenario library runner and quality evaluation for Vitalis (PLAN section 11.2 to 11.5, phase H10).

`python -m evals.run --mode fake|live --scenarios ids --out runs/<ts>` runs scenario YAML files from `scenarios/`
against the real services with either the scripted fake LLM (exact assertions) or the live endpoint (invariants only).
Pattern adapted from Momentum's `evals` package (see REUSE.md).
"""
