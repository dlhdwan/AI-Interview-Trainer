"""Schema báo cáo đánh giá cuối buổi phỏng vấn (`EvaluationReport`), do Agent 1 tạo.

Báo cáo lưu ở database `interview` và `interviewer` đọc được để trả cho ứng viên, nên module này
KHÔNG import `src.schemas.sealed` hay `src.agent1_evaluator`, và không có trường nào mang
nội dung rubric chưa được phép lộ: không có `core_technical_truth`, `must_have_keys`,
`common_misconceptions_traps` hay `red_flags`. Chỉ có văn bản các key ĐÃ ĐẠT và các bẫy ĐÃ DÍNH;
key chưa đạt chỉ có số lượng.

Agent 2 và `src/interview_flow.py` không được import module này (ép bằng test ranh giới).
"""

from collections import Counter
from typing import Annotated, Final, Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.schemas.public import (
    JD_REQUIREMENT_ID_PATTERN,
    SESSION_ID_PATTERN,
    TOPIC_ID_PATTERN,
    TURN_ID_PATTERN,
    Importance,
    Language,
    Stage,
)

ScoreGroup = Literal["project", "skills_technical", "jd_gap", "scenario"]
JdMatchStatus = Literal["strong", "weak", "not_asked", "not_in_profile"]
TopicReportStatus = Literal["scored", "not_asked"]
# Định nghĩa lại (không import từ sealed): nguồn gốc rubric của chủ đề.
Provenance = Literal["reviewed", "generated"]

_ALL_GROUPS: Final[tuple[str, ...]] = get_args(ScoreGroup)
_WEIGHT_TOLERANCE: Final = 1e-9

TopicIdStr = Annotated[str, Field(pattern=TOPIC_ID_PATTERN)]
ReportLine = Annotated[str, Field(min_length=5, max_length=300)]


class GroupScore(BaseModel):
    """Điểm một nhóm chấm kèm trọng số danh nghĩa và trọng số đã chuẩn hóa lại."""

    model_config = ConfigDict(extra="forbid")

    group: ScoreGroup
    nominal_weight: float = Field(ge=0, le=1)
    effective_weight: float = Field(ge=0, le=1)
    score: float | None = Field(ge=0, le=10)
    topic_ids: list[TopicIdStr]

    @model_validator(mode="after")
    def _check_empty_group_consistency(self) -> Self:
        """Nhóm không có chủ đề nào được chấm thì không có điểm và trọng số hiệu lực bằng 0."""
        no_score = self.score is None
        no_topics = not self.topic_ids
        zero_weight = abs(self.effective_weight) <= _WEIGHT_TOLERANCE
        if not (no_score == no_topics == zero_weight):
            raise ValueError("score None, topic_ids rỗng và effective_weight 0 phải đi cùng nhau.")
        return self


class JdMatchEntry(BaseModel):
    """Mức khớp của một yêu cầu JD với câu trả lời của ứng viên."""

    model_config = ConfigDict(extra="forbid")

    jd_requirement_id: str = Field(pattern=JD_REQUIREMENT_ID_PATTERN)
    summary: str = Field(min_length=5, max_length=200)
    importance: Importance
    status: JdMatchStatus
    topic_ids: list[TopicIdStr]
    score: float | None = Field(ge=0, le=10)

    @model_validator(mode="after")
    def _check_status_matches_score(self) -> Self:
        """`strong`/`weak` cần điểm và chủ đề phủ đã chấm; trạng thái khác thì không có cả hai."""
        if self.status in ("strong", "weak"):
            if self.score is None or not self.topic_ids:
                raise ValueError("Trạng thái strong/weak phải có điểm và chủ đề phủ đã chấm.")
        elif self.score is not None or self.topic_ids:
            raise ValueError("Trạng thái chưa chấm không được có điểm hay chủ đề phủ.")
        return self


class TrapNote(BaseModel):
    """Một bẫy (quan niệm sai) mà ứng viên đã dính, sau khi code kiểm chứng."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=3, max_length=300)
    critical: bool
    self_corrected: bool
    defended_after_probe: bool


class TopicReport(BaseModel):
    """Kết quả một chủ đề trong báo cáo; chủ đề chưa được hỏi có trạng thái `not_asked`."""

    model_config = ConfigDict(extra="forbid")

    topic_id: str = Field(pattern=TOPIC_ID_PATTERN)
    name: str = Field(min_length=3, max_length=120)
    stage: Stage
    group: ScoreGroup
    status: TopicReportStatus
    provenance: Provenance
    score: float | None = Field(ge=0, le=10)
    capped_by_critical: bool
    matched_keys: list[str]
    missed_key_count: int = Field(ge=0)
    triggered_traps: list[TrapNote]
    suspected_stt_errors: list[str]

    @model_validator(mode="after")
    def _check_status_fields(self) -> Self:
        """`not_asked` không có điểm hay chi tiết; `scored` bắt buộc có điểm."""
        if self.status == "scored":
            if self.score is None:
                raise ValueError("Chủ đề đã chấm phải có điểm.")
            return self
        empty = (
            self.score is None
            and not self.matched_keys
            and not self.triggered_traps
            and not self.suspected_stt_errors
            and not self.capped_by_critical
            and self.missed_key_count == 0
        )
        if not empty:
            raise ValueError("Chủ đề chưa được hỏi không được có điểm hay chi tiết chấm.")
        return self


class ProductThinkingCriterionResult(BaseModel):
    """Kết quả một tiêu chí Product Thinking: thể hiện hay chưa, kèm trích dẫn đã kiểm."""

    model_config = ConfigDict(extra="forbid")

    criterion: str = Field(min_length=5, max_length=200)
    observed: bool
    turn_id: str | None = Field(default=None, pattern=TURN_ID_PATTERN)
    evidence_quote: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def _require_evidence_when_observed(self) -> Self:
        if self.observed and (self.turn_id is None or self.evidence_quote is None):
            raise ValueError("Tiêu chí đã thể hiện phải kèm turn_id và evidence_quote.")
        return self


class ProductThinkingReport(BaseModel):
    """Product Thinking báo cáo riêng, không có điểm số và không cộng vào điểm kỹ thuật."""

    model_config = ConfigDict(extra="forbid")

    criteria: list[ProductThinkingCriterionResult] = Field(max_length=8)
    observed_count: int = Field(ge=0)
    summary: str = Field(min_length=10, max_length=1500)

    @model_validator(mode="after")
    def _check_observed_count(self) -> Self:
        if self.observed_count != sum(1 for item in self.criteria if item.observed):
            raise ValueError("observed_count không khớp số tiêu chí đã thể hiện.")
        return self


class StarRewrite(BaseModel):
    """Bản viết lại một câu trả lời theo khung STAR (đã qua kiểm liêm chính)."""

    model_config = ConfigDict(extra="forbid")

    turn_id: str = Field(pattern=TURN_ID_PATTERN)
    situation: str = Field(min_length=1, max_length=600)
    task: str = Field(min_length=1, max_length=600)
    action: str = Field(min_length=1, max_length=600)
    result: str = Field(min_length=1, max_length=600)


class StyleReport(BaseModel):
    """Nhận xét văn phong trả lời và các bản viết lại theo STAR."""

    model_config = ConfigDict(extra="forbid")

    feedback: list[ReportLine] = Field(max_length=5)
    star_rewrites: list[StarRewrite] = Field(max_length=2)


class ReportVersions(BaseModel):
    """Phiên bản prompt, model và kho câu hỏi đã dùng để tạo báo cáo."""

    model_config = ConfigDict(extra="forbid")

    prompts: dict[str, str]
    models: dict[str, str]
    bank_version: str = Field(min_length=1, max_length=128)


class EvaluationReport(BaseModel):
    """Báo cáo đánh giá cuối buổi phỏng vấn."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    session_id: str = Field(pattern=SESSION_ID_PATTERN)
    language: Language
    overall_score: float | None = Field(ge=0, le=10)
    group_scores: list[GroupScore]
    topics: list[TopicReport]
    jd_match: list[JdMatchEntry]
    strengths: list[ReportLine] = Field(max_length=5)
    weaknesses: list[ReportLine] = Field(max_length=5)
    improvement_plan: list[ReportLine] = Field(max_length=5)
    product_thinking: ProductThinkingReport
    style: StyleReport
    disclaimer: str = Field(min_length=20)
    versions: ReportVersions

    @model_validator(mode="after")
    def _check_structure(self) -> Self:
        """Đủ 4 nhóm không trùng; chủ đề và yêu cầu JD không trùng; điểm tổng khớp nhóm."""
        groups = Counter(item.group for item in self.group_scores)
        if set(groups) != set(_ALL_GROUPS) or any(count != 1 for count in groups.values()):
            raise ValueError("group_scores phải có đúng 4 nhóm, mỗi nhóm một lần.")
        topic_ids = [item.topic_id for item in self.topics]
        if len(topic_ids) != len(set(topic_ids)):
            raise ValueError("topics có topic_id bị trùng.")
        requirement_ids = [item.jd_requirement_id for item in self.jd_match]
        if len(requirement_ids) != len(set(requirement_ids)):
            raise ValueError("jd_match có yêu cầu JD bị trùng.")
        any_group_scored = any(item.score is not None for item in self.group_scores)
        if (self.overall_score is not None) != any_group_scored:
            raise ValueError("overall_score chỉ None khi không nhóm nào được chấm.")
        return self
