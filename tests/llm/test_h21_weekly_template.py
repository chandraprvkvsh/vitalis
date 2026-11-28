"""H21 (F-weekly): the fixed weekly template is readable text, never a raw `key: value` list."""

from __future__ import annotations

from vitalis.llm import validate

FACTS = {
    "week_start": "2027-01-04", "week_end": "2027-01-10", "symptom_entries_logged": 1, "meals_logged": 0,
    "activity_sessions_logged": 0, "activity_minutes_logged": 0, "sleep_nights_logged": 0,
    "measurements_logged": 0, "lab_results_added": 0,
}  # fmt: skip


def template() -> str:
    return validate.weekly_template(validate.render_facts(FACTS))


def test_the_template_has_no_raw_keys_or_key_value_lines() -> None:
    text = template()
    assert "_" not in text
    for key in FACTS:
        assert key not in text
    body = [line for line in text.splitlines()[1:] if line.strip()]
    assert body and all(line.startswith("- ") for line in body)
    assert "- Symptom entries logged: 1" in text
    assert "2027-01-04" in text and "2027-01-10" in text


def test_the_template_still_passes_the_summary_validator() -> None:
    res = validate.validate_weekly_summary({"summary": template(), "prompts": []}, validate.render_facts(FACTS))
    assert res.ok, res.drops


def test_an_unknown_fact_key_is_still_rendered_readably() -> None:
    text = validate.weekly_template("odd_new_key: 3")
    assert "odd_new_key" not in text and "Odd new key: 3" in text
