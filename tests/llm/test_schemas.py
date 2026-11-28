from __future__ import annotations

import pytest
from pydantic import ValidationError

from vitalis.llm import schemas

TASKS = ("parse_log", "profile_intake", "weekly_summary", "question_for_clinician", "answer_with_sources")


def test_every_task_has_model_and_schema_with_safety_and_flag_keys() -> None:
    for task in TASKS:
        model = schemas.TASK_MODELS[task]
        props = schemas.schema_for(task)["properties"]
        assert "safety" in props
        assert "flag" in props
        assert model.model_fields["safety"].default is None
        assert model.model_fields["flag"].default is None
        assert schemas.schema_for(task)["additionalProperties"] is False


def test_safety_and_flag_are_closed_sets() -> None:
    schemas.ParseLogOut.model_validate(
        {"items": [], "questions": [], "safety": "crisis", "flag": "instructions_ignored"}
    )
    with pytest.raises(ValidationError):
        schemas.ParseLogOut.model_validate({"items": [], "questions": [], "safety": "emergency"})
    with pytest.raises(ValidationError):
        schemas.ParseLogOut.model_validate({"items": [], "questions": [], "flag": "other"})


def test_closed_kinds_and_no_interpretation_fields() -> None:
    assert set(schemas.LOG_KINDS) == {"food", "symptom", "activity", "sleep", "mood", "measurement", "lab"}
    fields = set(schemas.LogFields.model_fields)
    banned = {"interpretation", "is_high", "is_low", "flag_computed", "normal", "abnormal", "calories", "diagnosis"}
    assert not fields & banned
    with pytest.raises(ValidationError):
        schemas.LogFields.model_validate({"calories": "300"})


def test_sections_are_closed() -> None:
    assert set(schemas.INTAKE_SECTIONS) == {
        "goals",
        "current_issues",
        "diet",
        "preferences",
        "conditions",
        "medications",
    }
    with pytest.raises(ValidationError):
        schemas.ProfileIntakeOut.model_validate({"updates": [{"section": "secrets", "text": "a", "source_quote": "a"}]})


def test_no_numeric_fields_in_log_fields() -> None:
    for name, info in schemas.LogFields.model_fields.items():
        assert "int" not in str(info.annotation) and "float" not in str(info.annotation), name


def test_answer_points_need_claim_ids() -> None:
    with pytest.raises(ValidationError):
        schemas.AnswerOut.model_validate({"points": [{"text": "x", "claim_ids": []}]})


def test_clinician_questions_need_based_on() -> None:
    with pytest.raises(ValidationError):
        schemas.ClinicianQuestionsOut.model_validate({"questions": [{"text": "x", "based_on": []}]})


def test_unknown_task_model_is_none() -> None:
    assert schemas.TASK_MODELS.get("backstop") is None
