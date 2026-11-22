"""Schema công khai: kiểu dùng chung và dữ liệu được phép chuyển sang Agent 2 hoặc API.

Module này KHÔNG được import `src.schemas.sealed` và không chứa trường nào của rubric niêm phong
(keys, traps, truth, tiêu chí chấm). Quy tắc này được ép bằng ruff (TID251) và test ranh giới.
"""

from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# Giá trị trạng thái "đã duyệt". Chỉ người dùng được đặt, kèm reviewed_by và reviewed_at.
REVIEWED_STATUS: Final = "reviewed"

Topic = Literal[
    "ML_Fundamentals",
    "DL_PyTorch",
    "NLP_LLM",
    "GenAI_RAG_Agents",
    "Data_Pipeline",
    "Behavioral",
]
DifficultyTier = Literal["fundamental", "advanced"]
ReviewStatus = Literal["draft", "reviewed"]
ProbingCategory = Literal[
    "data_leakage",
    "model_baseline",
    "loss_metric",
    "failure_practicality",
]


class SourceRef(BaseModel):
    """Tham chiếu tới trang ghi chú gốc của một câu hỏi."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    file: str
    page: int = Field(ge=1)
    question_label: str | None = Field(default=None, pattern=r"^Q(\d+|\?)$")


class ReviewInfo(BaseModel):
    """Thông tin duyệt của người dùng, dùng chung cho câu hỏi và khuôn mẫu hỏi xoáy."""

    model_config = ConfigDict(extra="forbid")

    review_status: ReviewStatus = "draft"
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None

    @model_validator(mode="after")
    def _require_reviewer_when_reviewed(self) -> "ReviewInfo":
        """Trạng thái đã duyệt bắt buộc có người duyệt và thời điểm duyệt."""
        if self.review_status == REVIEWED_STATUS and (
            not (self.reviewed_by or "").strip() or self.reviewed_at is None
        ):
            raise ValueError("Trạng thái 'reviewed' bắt buộc có reviewed_by và reviewed_at.")
        return self


class ProbingTemplate(BaseModel):
    """Một câu hỏi xoáy mẫu theo ngôn ngữ."""

    model_config = ConfigDict(extra="forbid")

    lang: Literal["vi", "en"]
    text: str = Field(min_length=10, max_length=300)


class ProbingPattern(ReviewInfo):
    """Khuôn mẫu hỏi xoáy dự án (công khai, Agent 2 dùng); không chứa đáp án hay tiêu chí chấm."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    category: ProbingCategory
    intent: str = Field(min_length=5, max_length=200)
    templates: list[ProbingTemplate] = Field(min_length=2, max_length=8)

    @model_validator(mode="after")
    def _require_both_languages(self) -> "ProbingPattern":
        """Mỗi pattern cần ít nhất một template tiếng Việt và một template tiếng Anh."""
        languages = {template.lang for template in self.templates}
        if languages != {"vi", "en"}:
            raise ValueError("Pattern cần ít nhất 1 template 'vi' và 1 template 'en'.")
        return self


class ProbingPatternBank(BaseModel):
    """Nội dung file `project_probing_patterns.json`."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    patterns: list[ProbingPattern]

    @model_validator(mode="after")
    def _require_unique_ids(self) -> "ProbingPatternBank":
        """Id pattern phải duy nhất."""
        ids = [pattern.id for pattern in self.patterns]
        if len(ids) != len(set(ids)):
            raise ValueError("Id của pattern bị trùng.")
        return self
