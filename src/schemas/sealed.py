"""Schema NIÊM PHONG: rubric, kết quả chấm theo chủ đề và state của Agent 1.

Gồm rubric câu hỏi khái niệm (keys, traps, truth), rubric theo chủ đề của một phiên
(`TopicRubric`, `SealedRubric`), kết quả chấm (`TopicJudgement`, `TopicScoreResult`) và
`AcademicPlannerEvaluatorState` (state Agent 1, được thấy rubric).

Vùng này chỉ dành cho Agent 1. Chỉ `src/agent1_evaluator/`, `src/worker/`,
`src/adapters/sealed_store.py` và `tests/test_schemas_sealed.py` được import module này
(luật ruff TID251). Agent 2, API và `src/interview_flow.py` tuyệt đối không import.
Module này được import `src/schemas/public.py`; chiều ngược lại bị cấm.
"""

from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.schemas.public import (
    SESSION_ID_PATTERN,
    TOPIC_ID_PATTERN,
    TURN_ID_PATTERN,
    UNSCORED_STAGES,
    CandidateInput,
    DifficultyTier,
    PublicInterviewPlan,
    ReviewInfo,
    SourceRef,
    Topic,
    Transcript,
)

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


# --- Rubric theo chủ đề của một phiên, kết quả chấm và state của Agent 1 ---

RubricProvenance = Literal["reviewed", "generated"]

KEY_ID_PATTERN: Final = r"^K[0-9]+$"
TRAP_ID_PATTERN: Final = r"^M[0-9]+$"
_QUESTION_ID_PATTERN: Final = r"^[a-z0-9_]+$"
_MAX_CRITICAL_SCORE: Final = 5.0


class RubricKey(MustHaveKey):
    """Ý bắt buộc của một chủ đề, có mã để phán quyết trỏ tới."""

    key_id: str = Field(pattern=KEY_ID_PATTERN)


class RubricTrap(RedFlag):
    """Bẫy của một chủ đề, có mã để phán quyết trỏ tới."""

    trap_id: str = Field(pattern=TRAP_ID_PATTERN)


class DraftKey(BaseModel):
    """Ý bắt buộc do LLM nháp: lỏng hơn bản cuối (code gán mã và chuẩn hóa điểm về 10)."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=3, max_length=300)
    points: float = Field(gt=0, le=10)


class DraftTrap(BaseModel):
    """Bẫy do LLM nháp: không ép bội số 0.5."""

    model_config = ConfigDict(extra="forbid")

    trap: str = Field(min_length=3, max_length=300)
    penalty: float = Field(gt=0, le=10)
    critical: bool = False


class TopicRubricDraft(BaseModel):
    """Đầu ra LLM khi sinh rubric. Thứ tự field: sự thật cốt lõi, rồi bẫy, rồi keys."""

    model_config = ConfigDict(extra="forbid")

    core_technical_truth: str = Field(min_length=10, max_length=800)
    common_misconceptions_traps: list[DraftTrap] = Field(max_length=6)
    must_have_keys: list[DraftKey] = Field(min_length=1, max_length=8)


class TopicRubric(BaseModel):
    """Rubric niêm phong của một chủ đề. Thứ tự field: truth, traps, keys."""

    model_config = ConfigDict(extra="forbid")

    topic_id: str = Field(pattern=TOPIC_ID_PATTERN)
    core_technical_truth: str = Field(min_length=10, max_length=800)
    common_misconceptions_traps: list[RubricTrap] = Field(max_length=6)
    must_have_keys: list[RubricKey] = Field(min_length=1, max_length=8)
    provenance: RubricProvenance
    source_question_id: str | None = Field(default=None, pattern=_QUESTION_ID_PATTERN)

    @model_validator(mode="after")
    def _check_scores_ids_and_provenance(self) -> Self:
        """Tổng điểm key = 10; mã key/bẫy duy nhất; rubric 'reviewed' phải có câu hỏi nguồn."""
        total = sum(item.points for item in self.must_have_keys)
        if abs(total - 10) > _POINT_TOLERANCE:
            raise ValueError("Tổng điểm các key phải bằng 10.")
        key_ids = [item.key_id for item in self.must_have_keys]
        if len(key_ids) != len(set(key_ids)):
            raise ValueError("key_id bị trùng.")
        trap_ids = [item.trap_id for item in self.common_misconceptions_traps]
        if len(trap_ids) != len(set(trap_ids)):
            raise ValueError("trap_id bị trùng.")
        if self.provenance == "reviewed" and self.source_question_id is None:
            raise ValueError("Rubric 'reviewed' bắt buộc có source_question_id.")
        return self


class ProductThinkingRubric(BaseModel):
    """Tiêu chí Product Thinking. Báo cáo riêng, KHÔNG cộng vào điểm kỹ thuật."""

    model_config = ConfigDict(extra="forbid")

    criteria: list[str] = Field(min_length=1, max_length=8)

    @field_validator("criteria")
    @classmethod
    def _criteria_length(cls, value: list[str]) -> list[str]:
        if any(not 5 <= len(item) <= 200 for item in value):
            raise ValueError("Mỗi tiêu chí phải dài 5 đến 200 ký tự.")
        return value


class SealedRubric(BaseModel):
    """Toàn bộ rubric niêm phong của một phiên (lưu ở database `sealed`)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    session_id: str = Field(pattern=SESSION_ID_PATTERN)
    topic_rubrics: list[TopicRubric] = Field(min_length=1)
    product_thinking: ProductThinkingRubric

    @model_validator(mode="after")
    def _require_unique_topics(self) -> Self:
        """Mỗi chủ đề chỉ có một rubric."""
        ids = [item.topic_id for item in self.topic_rubrics]
        if len(ids) != len(set(ids)):
            raise ValueError("topic_id trong topic_rubrics bị trùng.")
        return self

    def rubric_for(self, topic_id: str) -> TopicRubric:
        """Rubric của chủ đề `topic_id`; KeyError nếu không có."""
        for item in self.topic_rubrics:
            if item.topic_id == topic_id:
                return item
        raise KeyError(topic_id)


def check_rubric_matches_plan(plan: PublicInterviewPlan, rubric: SealedRubric) -> None:
    """Báo lỗi nếu rubric dư chủ đề (ngoài plan, giai đoạn không chấm) hoặc thiếu chủ đề chấm."""
    plan_ids = {topic.topic_id for topic in plan.topics}
    rubric_ids = {item.topic_id for item in rubric.topic_rubrics}
    extra = sorted(rubric_ids - plan_ids)
    if extra:
        raise ValueError(f"Rubric có chủ đề không nằm trong plan: {extra}.")
    unscored = {topic.topic_id for topic in plan.topics if topic.stage in UNSCORED_STAGES}
    unexpected = sorted(rubric_ids & unscored)
    if unexpected:
        raise ValueError(f"Rubric cho chủ đề thuộc giai đoạn không chấm: {unexpected}.")
    scored = {topic.topic_id for topic in plan.topics if topic.stage not in UNSCORED_STAGES}
    missing = sorted(scored - rubric_ids)
    if missing:
        raise ValueError(f"Chủ đề được chấm nhưng thiếu rubric: {missing}.")


class TurnAssignment(BaseModel):
    """Gán một lượt hỏi-đáp vào một hoặc nhiều chủ đề rubric."""

    model_config = ConfigDict(extra="forbid")

    turn_id: str = Field(pattern=TURN_ID_PATTERN)
    topic_ids: list[Annotated[str, Field(pattern=TOPIC_ID_PATTERN)]] = Field(min_length=1)

    @model_validator(mode="after")
    def _require_unique_topics(self) -> Self:
        if len(self.topic_ids) != len(set(self.topic_ids)):
            raise ValueError("topic_ids bị trùng.")
        return self


class KeyVerdict(BaseModel):
    """Phán quyết một key: bằng chứng trước, kết luận sau."""

    model_config = ConfigDict(extra="forbid")

    key_id: str = Field(pattern=KEY_ID_PATTERN)
    turn_id: str | None = Field(pattern=TURN_ID_PATTERN)
    evidence_quote: str | None = Field(min_length=1, max_length=500)
    matched: bool

    @model_validator(mode="after")
    def _require_evidence_when_matched(self) -> Self:
        if self.matched and (self.turn_id is None or self.evidence_quote is None):
            raise ValueError("Key đạt phải kèm turn_id và evidence_quote.")
        return self


class TrapVerdict(BaseModel):
    """Phán quyết một bẫy: bằng chứng trước, kết luận sau."""

    model_config = ConfigDict(extra="forbid")

    trap_id: str = Field(pattern=TRAP_ID_PATTERN)
    turn_id: str | None = Field(pattern=TURN_ID_PATTERN)
    evidence_quote: str | None = Field(min_length=1, max_length=500)
    triggered: bool
    self_corrected: bool = False
    defended_after_probe: bool = False

    @model_validator(mode="after")
    def _check_flags(self) -> Self:
        if self.triggered and (self.turn_id is None or self.evidence_quote is None):
            raise ValueError("Bẫy dính phải kèm turn_id và evidence_quote.")
        if not self.triggered and (self.self_corrected or self.defended_after_probe):
            raise ValueError("self_corrected và defended_after_probe chỉ hợp lệ khi bẫy dính.")
        if self.self_corrected and self.defended_after_probe:
            raise ValueError("self_corrected và defended_after_probe không thể cùng đúng.")
        return self


class TopicJudgement(BaseModel):
    """Đầu ra LLM judge cho một chủ đề: các phán quyết key và bẫy."""

    model_config = ConfigDict(extra="forbid")

    topic_id: str = Field(pattern=TOPIC_ID_PATTERN)
    key_verdicts: list[KeyVerdict]
    trap_verdicts: list[TrapVerdict]
    suspected_stt_errors: list[Annotated[str, Field(max_length=120)]] = Field(
        default_factory=list, max_length=10
    )

    @model_validator(mode="after")
    def _require_unique_verdict_ids(self) -> Self:
        key_ids = [item.key_id for item in self.key_verdicts]
        if len(key_ids) != len(set(key_ids)):
            raise ValueError("key_id trong key_verdicts bị trùng.")
        trap_ids = [item.trap_id for item in self.trap_verdicts]
        if len(trap_ids) != len(set(trap_ids)):
            raise ValueError("trap_id trong trap_verdicts bị trùng.")
        return self


class TopicScoreResult(BaseModel):
    """Điểm một chủ đề do code chấm điểm tạo ra (chỉ là schema ở đây)."""

    model_config = ConfigDict(extra="forbid")

    topic_id: str = Field(pattern=TOPIC_ID_PATTERN)
    score: float = Field(ge=0, le=10)
    gained: float = Field(ge=0)
    lost: float = Field(ge=0)
    capped_by_critical: bool
    matched_key_ids: list[Annotated[str, Field(pattern=KEY_ID_PATTERN)]]
    triggered_trap_ids: list[Annotated[str, Field(pattern=TRAP_ID_PATTERN)]]
    provenance: RubricProvenance

    @model_validator(mode="after")
    def _check_critical_cap(self) -> Self:
        if self.capped_by_critical and self.score > _MAX_CRITICAL_SCORE:
            raise ValueError("Chủ đề dính Critical Red Flag tối đa 5.0 điểm.")
        return self


class AcademicPlannerEvaluatorState(BaseModel):
    """State của Agent 1: được thấy rubric. Không bao giờ chuyển sang Agent 2 hay API."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    session_id: str = Field(pattern=SESSION_ID_PATTERN)
    candidate: CandidateInput
    plan: PublicInterviewPlan | None = None
    rubric: SealedRubric | None = None
    transcript: Transcript | None = None
    turn_assignments: list[TurnAssignment] = Field(default_factory=list)
    judgements: list[TopicJudgement] = Field(default_factory=list)
    topic_scores: list[TopicScoreResult] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_sessions_and_plan(self) -> Self:
        """session_id khớp giữa các phần; plan và rubric khớp chủ đề."""
        if self.rubric is not None and self.rubric.session_id != self.session_id:
            raise ValueError("rubric.session_id khác session_id.")
        if self.transcript is not None and self.transcript.session_id != self.session_id:
            raise ValueError("transcript.session_id khác session_id.")
        if self.plan is not None and self.rubric is not None:
            check_rubric_matches_plan(self.plan, self.rubric)
        return self

    @model_validator(mode="after")
    def _check_judgements_and_scores(self) -> Self:
        """Phán quyết và điểm chỉ trỏ tới chủ đề, key, bẫy có trong rubric."""
        if not (self.judgements or self.topic_scores):
            return self
        if self.rubric is None:
            raise ValueError("judgements và topic_scores cần có rubric.")
        rubric_topics = {item.topic_id for item in self.rubric.topic_rubrics}
        for score in self.topic_scores:
            if score.topic_id not in rubric_topics:
                raise ValueError("topic_scores có chủ đề không nằm trong rubric.")
        for judgement in self.judgements:
            if judgement.topic_id not in rubric_topics:
                raise ValueError("judgements có chủ đề không nằm trong rubric.")
            topic_rubric = self.rubric.rubric_for(judgement.topic_id)
            key_ids = {item.key_id for item in topic_rubric.must_have_keys}
            trap_ids = {item.trap_id for item in topic_rubric.common_misconceptions_traps}
            if any(item.key_id not in key_ids for item in judgement.key_verdicts):
                raise ValueError("key_verdicts có key_id không thuộc rubric của chủ đề.")
            if any(item.trap_id not in trap_ids for item in judgement.trap_verdicts):
                raise ValueError("trap_verdicts có trap_id không thuộc rubric của chủ đề.")
        return self

    @model_validator(mode="after")
    def _check_turn_assignments(self) -> Self:
        """Gán lượt cần có transcript và chỉ trỏ tới lượt có thật."""
        if not self.turn_assignments:
            return self
        if self.transcript is None:
            raise ValueError("turn_assignments cần có transcript.")
        known_turns = {turn.turn_id for turn in self.transcript.turns}
        if any(item.turn_id not in known_turns for item in self.turn_assignments):
            raise ValueError("turn_assignments trỏ tới lượt không có trong transcript.")
        return self
