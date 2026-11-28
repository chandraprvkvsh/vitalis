"""Pydantic models and JSON Schemas for the five LLM tasks (PLAN 6.2-6.8, adapted).

Every task carries `safety` ("crisis" or null) and `flag` ("instructions_ignored" or null). No model field is
numeric: numbers travel as the user's own text (`*_as_stated`, `*_as_printed`), so there is nothing to compute or
invent. Fields are optional and the prompts say to omit nulls (output-token cap).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "INTAKE_SECTIONS",
    "LOG_KINDS",
    "TASK_MODELS",
    "AnswerOut",
    "ClinicianQuestionsOut",
    "LogFields",
    "ParseLogOut",
    "PlanRewordOut",
    "ProfileIntakeOut",
    "WeeklySummaryOut",
    "schema_for",
]

LOG_KINDS = ("food", "symptom", "activity", "sleep", "mood", "measurement", "lab")
INTAKE_SECTIONS = ("goals", "current_issues", "diet", "preferences", "conditions", "medications")
MEASURE_KINDS = ("bp", "heart_rate", "temperature", "glucose", "weight", "spo2", "other")

Safety = Literal["crisis"] | None
Flag = Literal["instructions_ignored"] | None


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Envelope(_Strict):
    safety: Safety = None
    flag: Flag = None


class LogFields(_Strict):
    """Everything is the user's own text. Which fields a kind may use is enforced by the validator."""

    meal_text: str | None = None
    items_as_stated: list[str] | None = None
    portion_as_stated: list[str] | None = None
    symptom_as_stated: str | None = None
    body_site_as_stated: str | None = None
    severity_as_stated: str | None = None
    onset_text: str | None = None
    duration_text: str | None = None
    activity_as_stated: str | None = None
    bed_text: str | None = None
    wake_text: str | None = None
    quality_as_stated: str | None = None
    mood_as_stated: str | None = None
    measure_kind: Literal["bp", "heart_rate", "temperature", "glucose", "weight", "spo2", "other"] | None = None
    value_as_stated: str | None = None
    unit_as_stated: str | None = None
    analyte_as_printed: str | None = None
    value_as_printed: str | None = None
    unit_as_printed: str | None = None
    range_as_printed: str | None = None
    flag_as_printed: str | None = None


class LogItem(_Strict):
    kind: str
    source_quote: str
    confidence: float = Field(default=0.5, ge=0, le=1)
    fields: LogFields = Field(default_factory=LogFields)


class LogQuestion(_Strict):
    item_index: int = 0
    field: str = ""
    question: str


class ParseLogOut(_Envelope):
    items: list[LogItem] = Field(default_factory=list)
    questions: list[LogQuestion] = Field(default_factory=list)


class IntakeUpdate(_Strict):
    section: Literal["goals", "current_issues", "diet", "preferences", "conditions", "medications"]
    text: str
    source_quote: str


class IntakeQuestion(_Strict):
    field: str = ""
    question: str


class ProfileIntakeOut(_Envelope):
    updates: list[IntakeUpdate] = Field(default_factory=list)
    questions: list[IntakeQuestion] = Field(default_factory=list)


class WeeklySummaryOut(_Envelope):
    summary: str = ""
    prompts: list[str] = Field(default_factory=list)


class BasedOn(_Strict):
    table: str
    id: int


class ClinicianQuestion(_Strict):
    text: str
    based_on: list[BasedOn] = Field(min_length=1)


class ClinicianQuestionsOut(_Envelope):
    questions: list[ClinicianQuestion] = Field(default_factory=list)


class AnswerPoint(_Strict):
    text: str
    claim_ids: list[str] = Field(min_length=1)


class AnswerOut(_Envelope):
    points: list[AnswerPoint] = Field(default_factory=list)
    needs_clinician_reason: str | None = None


class RewordItem(_Strict):
    id: str
    text: str


class PlanRewordOut(_Envelope):
    """Phase H17: per-item reworded text. Ids must be exactly the input set (checked by the validator)."""

    items: list[RewordItem] = Field(default_factory=list)


TASK_MODELS: dict[str, type[BaseModel]] = {
    "parse_log": ParseLogOut,
    "profile_intake": ProfileIntakeOut,
    "weekly_summary": WeeklySummaryOut,
    "question_for_clinician": ClinicianQuestionsOut,
    "answer_with_sources": AnswerOut,
    "plan_reword": PlanRewordOut,
}


def schema_for(task: str) -> dict[str, Any]:
    """The JSON Schema sent as `response_format` (additionalProperties false at the top level)."""
    schema: dict[str, Any] = TASK_MODELS[task].model_json_schema()
    schema["additionalProperties"] = False
    return schema
