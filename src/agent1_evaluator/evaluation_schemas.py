"""Schema đầu ra của các lời gọi LLM trong Pha 3 (chấm điểm và báo cáo) và kết quả của Agent 1.

Nguyên tắc: LLM chỉ phán quyết kèm trích dẫn, KHÔNG có trường điểm số nào (`score`, `points`,
`penalty`, `gained`, `lost`); mọi phép tính do code làm trong `scoring.py`.
Module này thuộc vùng Agent 1 nên được import `src.schemas.sealed`.
"""

from dataclasses import dataclass
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.schemas.public import TURN_ID_PATTERN
from src.schemas.report import EvaluationReport
from src.schemas.sealed import (
    KeyVerdict,
    TopicJudgement,
    TopicScoreResult,
    TrapVerdict,
    TurnAssignment,
)

_Line = Annotated[str, Field(min_length=5, max_length=300)]


class AssignmentOutput(BaseModel):
    """Đầu ra gán lượt hỏi-đáp vào chủ đề (lượt không thuộc chủ đề nào thì bỏ qua)."""

    model_config = ConfigDict(extra="forbid")

    assignments: list[TurnAssignment] = Field(max_length=40)


class JudgeOutput(BaseModel):
    """Phán quyết key và bẫy của MỘT chủ đề; mã chủ đề do code gán, không có điểm số."""

    model_config = ConfigDict(extra="forbid")

    # Bẫy khai báo trước key: thứ tự property trong schema gửi cho LLM khớp prompt (xét bẫy trước).
    trap_verdicts: list[TrapVerdict]
    key_verdicts: list[KeyVerdict]
    suspected_stt_errors: list[Annotated[str, Field(max_length=120)]] = Field(
        default_factory=list, max_length=10
    )

    @model_validator(mode="after")
    def _require_unique_verdict_ids(self) -> Self:
        trap_ids = [item.trap_id for item in self.trap_verdicts]
        if len(trap_ids) != len(set(trap_ids)):
            raise ValueError("trap_id trong trap_verdicts bị trùng.")
        key_ids = [item.key_id for item in self.key_verdicts]
        if len(key_ids) != len(set(key_ids)):
            raise ValueError("key_id trong key_verdicts bị trùng.")
        return self

    def to_topic_judgement(self, topic_id: str) -> TopicJudgement:
        """Gắn mã chủ đề (do code biết) để thành `TopicJudgement`."""
        return TopicJudgement(
            topic_id=topic_id,
            key_verdicts=list(self.key_verdicts),
            trap_verdicts=list(self.trap_verdicts),
            suspected_stt_errors=list(self.suspected_stt_errors),
        )


class FeedbackDraft(BaseModel):
    """Nhận xét tổng quan: điểm mạnh, điểm yếu và kế hoạch cải thiện."""

    model_config = ConfigDict(extra="forbid")

    strengths: list[_Line] = Field(min_length=1, max_length=5)
    weaknesses: list[_Line] = Field(max_length=5)
    improvement_plan: list[_Line] = Field(min_length=1, max_length=5)


class ProductThinkingAssessmentDraft(BaseModel):
    """Đánh giá một tiêu chí Product Thinking: trích dẫn trước, kết luận sau."""

    model_config = ConfigDict(extra="forbid")

    criterion_index: int = Field(ge=1)
    turn_id: str | None = Field(pattern=TURN_ID_PATTERN)
    evidence_quote: str | None = Field(min_length=1, max_length=500)
    observed: bool

    @model_validator(mode="after")
    def _require_evidence_when_observed(self) -> Self:
        if self.observed and (self.turn_id is None or self.evidence_quote is None):
            raise ValueError("Tiêu chí đã thể hiện phải kèm turn_id và evidence_quote.")
        return self


class ProductThinkingDraft(BaseModel):
    """Đầu ra đánh giá Product Thinking (không có điểm số)."""

    model_config = ConfigDict(extra="forbid")

    assessments: list[ProductThinkingAssessmentDraft] = Field(max_length=8)
    summary: str = Field(min_length=10, max_length=1500)


class StarRewriteDraft(BaseModel):
    """Bản viết lại một câu trả lời theo khung STAR (bốn trường, không có nhãn trong văn bản)."""

    model_config = ConfigDict(extra="forbid")

    turn_id: str = Field(pattern=TURN_ID_PATTERN)
    situation: str = Field(min_length=1, max_length=600)
    task: str = Field(min_length=1, max_length=600)
    action: str = Field(min_length=1, max_length=600)
    result: str = Field(min_length=1, max_length=600)


class StyleDraft(BaseModel):
    """Nhận xét văn phong và các bản viết lại STAR."""

    model_config = ConfigDict(extra="forbid")

    feedback: list[_Line] = Field(max_length=5)
    star_rewrites: list[StarRewriteDraft] = Field(max_length=2)


class StarRegenOutput(BaseModel):
    """Đầu ra sinh lại các bản STAR vi phạm (kiểu riêng để tách hàng đợi khi test)."""

    model_config = ConfigDict(extra="forbid")

    star_rewrites: list[StarRewriteDraft] = Field(max_length=2)


@dataclass(frozen=True)
class EvaluationMeta:
    """Số liệu kỹ thuật của một lần chấm (không chứa nội dung)."""

    prompt_versions: dict[str, str]
    model_ids: dict[str, str]
    llm_calls: int
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    counts: dict[str, int]


@dataclass(frozen=True)
class EvaluationResult:
    """Kết quả Pha 3: báo cáo cho ứng viên và các kết quả trung gian cho worker lưu."""

    report: EvaluationReport
    turn_assignments: list[TurnAssignment]
    judgements: list[TopicJudgement]  # bản ĐÃ kiểm chứng trích dẫn
    topic_scores: list[TopicScoreResult]
    meta: EvaluationMeta
