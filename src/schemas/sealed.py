"""Schema NIÊM PHONG: rubric câu hỏi khái niệm (keys, traps, truth).

Vùng này chỉ dành cho Agent 1. Chỉ `src/agent1_evaluator/`, `src/worker/`,
`src/adapters/sealed_store.py` và `tests/test_schemas_sealed.py` được import module này
(luật ruff TID251). Agent 2, API và `src/interview_flow.py` tuyệt đối không import.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.schemas.public import DifficultyTier, ReviewInfo, SourceRef, Topic

_POINT_TOLERANCE = 1e-6


def _is_half_step(value: float) -> bool:
    """Kiểm tra giá trị là bội số của 0.5."""
    doubled = value * 2
    return abs(doubled - round(doubled)) < _POINT_TOLERANCE


class MustHaveKey(BaseModel):
    """Một ý bắt buộc phải có trong câu trả lời đúng, kèm điểm."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=3, max_length=300)
    points: float = Field(gt=0, le=10)

    @field_validator("points")
    @classmethod
    def _points_half_step(cls, value: float) -> float:
        if not _is_half_step(value):
            raise ValueError("Điểm của key phải là bội số của 0.5.")
        return value


class RedFlag(BaseModel):
    """Một bẫy (quan niệm sai phổ biến) cùng mức phạt."""

    model_config = ConfigDict(extra="forbid")

    trap: str = Field(min_length=3, max_length=300)
    penalty: float = Field(gt=0, le=10)
    critical: bool = False

    @field_validator("penalty")
    @classmethod
    def _penalty_half_step(cls, value: float) -> float:
        if not _is_half_step(value):
            raise ValueError("Mức phạt của bẫy phải là bội số của 0.5.")
        return value


class ConceptQuestion(ReviewInfo):
    """Một câu hỏi khái niệm kèm rubric (key, bẫy, sự thật kỹ thuật cốt lõi)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    topic: Topic
    difficulty_tier: DifficultyTier
    question: str = Field(min_length=5, max_length=500)
    core_technical_truth: str | None = Field(default=None, min_length=10, max_length=800)
    must_have_keys: list[MustHaveKey] = Field(min_length=1, max_length=8)
    red_flags: list[RedFlag] = Field(default_factory=list, max_length=6)
    source: SourceRef | None = None

    @model_validator(mode="after")
    def _keys_sum_to_ten(self) -> "ConceptQuestion":
        """Tổng điểm các key của một câu hỏi phải chuẩn hóa về 10."""
        total = sum(item.points for item in self.must_have_keys)
        if abs(total - 10) > _POINT_TOLERANCE:
            raise ValueError("Tổng điểm các key phải bằng 10.")
        return self


class ConceptQuestionBank(BaseModel):
    """Nội dung file `concept_questions.json`."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    questions: list[ConceptQuestion]

    @model_validator(mode="after")
    def _require_unique_ids(self) -> "ConceptQuestionBank":
        """Id câu hỏi phải duy nhất."""
        ids = [question.id for question in self.questions]
        if len(ids) != len(set(ids)):
            raise ValueError("Id của câu hỏi bị trùng.")
        return self
