"""Schema công khai: kiểu dùng chung và dữ liệu được phép chuyển sang Agent 2 hoặc API.

Gồm kho khuôn hỏi xoáy, đầu vào ứng viên, kế hoạch phỏng vấn công khai, transcript và
`IsolatedInterviewSessionState` (state của Agent 2).

Module này KHÔNG được import `src.schemas.sealed` và không chứa trường nào của rubric niêm phong
(keys, traps, truth, tiêu chí chấm). Quy tắc này được ép bằng ruff (TID251) và test ranh giới.
Mọi model gửi sang Agent 2 dùng `extra="forbid"`. Chỉ `src/agent1_evaluator/`, `src/worker/`,
`src/adapters/sealed_store.py` và `tests/test_schemas_sealed.py` được import `sealed.py`
(module ấy import ngược `public.py`).
"""

from collections import Counter
from datetime import datetime
from typing import Annotated, Final, Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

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


# --- Kế hoạch phỏng vấn công khai, transcript và state của Agent 2 ---

Stage = Literal[
    "intro_project",
    "project_deep_dive",
    "skills",
    "technical",
    "jd_gap",
    "scenario",
]
Language = Literal["en", "vi"]
# Chủ đề cho yêu cầu JD: thêm "Other"; không sửa `Topic` vì kho câu hỏi không được có "Other".
PlanTopic = Literal[
    "ML_Fundamentals",
    "DL_PyTorch",
    "NLP_LLM",
    "GenAI_RAG_Agents",
    "Data_Pipeline",
    "Behavioral",
    "Other",
]
Importance = Literal["must", "nice"]
TopicStatus = Literal["solid", "weak", "unclear"]
TurnKind = Literal["main", "probe"]
ProbeType = Literal[
    "fundamental_drill_down",
    "counter_example",
    "constraint_change",
    "ablation_probe",
    "practical_scenario_check",
]

MAX_PROBES_PER_MAIN_QUESTION: Final = 2
# Giai đoạn bắt buộc có câu seed do planner viết sẵn.
SEEDED_STAGES: Final[frozenset[Stage]] = frozenset({"intro_project", "skills", "scenario"})
# Giai đoạn không chấm điểm kỹ thuật (phần giới thiệu).
UNSCORED_STAGES: Final[frozenset[Stage]] = frozenset({"intro_project"})

JD_REQUIREMENT_ID_PATTERN: Final = r"^R[0-9]+$"
TOPIC_ID_PATTERN: Final = r"^T[0-9]+$"
TURN_ID_PATTERN: Final = r"^[A-Za-z0-9_-]{1,64}$"
SESSION_ID_PATTERN: Final = r"^[A-Za-z0-9_-]{1,64}$"

JdRequirementId = Annotated[str, StringConstraints(pattern=JD_REQUIREMENT_ID_PATTERN)]
TurnId = Annotated[str, StringConstraints(pattern=TURN_ID_PATTERN)]
ShortTerm = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]

_ALL_STAGES: Final[tuple[Stage, ...]] = get_args(Stage)
_MAX_SKILLS_CHARS: Final = 1000


class CandidateInput(BaseModel):
    """Đầu vào ứng viên cho Agent 1.

    Object này chỉ được tạo sau khi `pii_redactor` đã ẩn PII và thuộc tính nhạy cảm.
    """

    model_config = ConfigDict(extra="forbid")

    jd_text: str = Field(min_length=50, max_length=10000)
    # Dự án và kỹ năng đều lấy từ CV (bắt buộc ít nhất một dự án).
    skills: list[ShortTerm] = Field(default_factory=list, max_length=30)
    cv_projects: list[Annotated[str, Field(min_length=1, max_length=1000)]] = Field(
        min_length=1, max_length=5
    )
    technical_language: Language = "vi"
    # Ngôn ngữ phần HR (giới thiệu + dự án, tình huống); mặc định "en".
    hr_language: Language = "en"

    @model_validator(mode="after")
    def _limit_skills_total_length(self) -> Self:
        """Tổng độ dài Skills (ghép bằng ', ') tối đa 1.000 ký tự."""
        if len(", ".join(self.skills)) > _MAX_SKILLS_CHARS:
            raise ValueError("Tổng độ dài Skills vượt quá 1000 ký tự.")
        return self


class JdRequirement(BaseModel):
    """Một yêu cầu của JD, tách thành đúng một ý."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=JD_REQUIREMENT_ID_PATTERN)
    summary: str = Field(min_length=5, max_length=200)
    evidence: str = Field(min_length=1, max_length=500)
    topic: PlanTopic
    difficulty_tier: DifficultyTier
    importance: Importance
    evidenced_in_profile: bool = False


class StageGoal(BaseModel):
    """Mục tiêu của một giai đoạn phỏng vấn, kèm câu seed nếu có."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    stage: Stage
    objective: str = Field(min_length=5, max_length=300)
    seed_question: str | None = Field(default=None, min_length=10, max_length=500)


class StagePlan(BaseModel):
    """Kế hoạch các giai đoạn: mỗi giai đoạn đúng một mục tiêu."""

    model_config = ConfigDict(extra="forbid")

    goals: list[StageGoal]
    projects: list[Annotated[str, Field(min_length=3, max_length=300)]] = Field(
        min_length=1, max_length=5
    )
    skills: list[ShortTerm] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def _require_each_stage_once_with_seeds(self) -> Self:
        """Mỗi giai đoạn xuất hiện đúng một lần; giai đoạn bắt buộc seed phải có câu seed."""
        counts = Counter(goal.stage for goal in self.goals)
        if set(counts) != set(_ALL_STAGES) or any(count != 1 for count in counts.values()):
            raise ValueError("Mỗi giai đoạn phải xuất hiện đúng một lần trong goals.")
        for goal in self.goals:
            if goal.stage in SEEDED_STAGES and goal.seed_question is None:
                raise ValueError(f"Giai đoạn '{goal.stage}' bắt buộc có seed_question.")
        return self

    def goal_for(self, stage: Stage) -> StageGoal:
        """Trả mục tiêu của giai đoạn `stage`."""
        for goal in self.goals:
            if goal.stage == stage:
                return goal
        raise KeyError(stage)


class TopicPublic(BaseModel):
    """Chủ đề phỏng vấn ở dạng công khai: chỉ câu seed và gợi ý hỏi xoáy, không có tiêu chí chấm."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    topic_id: str = Field(pattern=TOPIC_ID_PATTERN)
    name: str = Field(min_length=3, max_length=120)
    stage: Stage
    difficulty_tier: DifficultyTier | None = None
    jd_requirement_ids: list[JdRequirementId] = Field(default_factory=list)
    seed_question: str | None = Field(default=None, min_length=10, max_length=500)
    probe_hints: list[Annotated[str, Field(min_length=5, max_length=200)]] = Field(
        default_factory=list, max_length=5
    )

    @model_validator(mode="after")
    def _require_unique_requirement_ids(self) -> Self:
        """Mã yêu cầu JD của một chủ đề không được trùng."""
        if len(self.jd_requirement_ids) != len(set(self.jd_requirement_ids)):
            raise ValueError("jd_requirement_ids bị trùng.")
        return self


class PublicInterviewPlan(BaseModel):
    """Kế hoạch phỏng vấn công khai mà Agent 2 và API được phép thấy."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    # Mã gắn kế hoạch với rubric niêm phong cùng lần lập (chỉ là id, không có nội dung rubric).
    plan_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    technical_language: Language
    # Mặc định "en" để kế hoạch cũ trong database (chưa có trường này) vẫn đọc được.
    hr_language: Language = "en"
    jd_requirements: list[JdRequirement] = Field(min_length=1)
    stage_plan: StagePlan
    topics: list[TopicPublic] = Field(min_length=1)
    glossary: list[ShortTerm] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _check_ids_and_references(self) -> Self:
        """Mã yêu cầu JD và mã chủ đề duy nhất; chủ đề chỉ tham chiếu yêu cầu JD có thật."""
        requirement_ids = [req.id for req in self.jd_requirements]
        if len(requirement_ids) != len(set(requirement_ids)):
            raise ValueError("Mã yêu cầu JD bị trùng.")
        topic_ids = [topic.topic_id for topic in self.topics]
        if len(topic_ids) != len(set(topic_ids)):
            raise ValueError("Mã chủ đề bị trùng.")
        known = set(requirement_ids)
        for topic in self.topics:
            if not set(topic.jd_requirement_ids) <= known:
                raise ValueError(f"Chủ đề {topic.topic_id} tham chiếu yêu cầu JD không tồn tại.")
        return self

    def uncovered_jd_requirement_ids(self) -> list[str]:
        """Mã yêu cầu JD chưa có chủ đề nào phủ (kiểm tra độ phủ lớp 1, không ép khi dựng)."""
        covered = {rid for topic in self.topics for rid in topic.jd_requirement_ids}
        return [req.id for req in self.jd_requirements if req.id not in covered]


class TermCorrection(BaseModel):
    """Một cặp sửa thuật ngữ STT (dành cho nâng cấp sau; MVP để rỗng)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    original: str = Field(min_length=1, max_length=60)
    corrected: str = Field(min_length=1, max_length=60)


class InterviewTurn(BaseModel):
    """Một lượt hỏi (và câu trả lời nếu đã có) trong buổi phỏng vấn."""

    model_config = ConfigDict(extra="forbid")

    turn_id: str = Field(pattern=TURN_ID_PATTERN)
    stage: Stage
    topic_id: str | None = Field(default=None, pattern=TOPIC_ID_PATTERN)
    kind: TurnKind
    main_question_index: int = Field(ge=1)
    probe_type: ProbeType | None = None
    question: str = Field(min_length=1, max_length=1000)
    answer_raw: str | None = Field(default=None, max_length=4000)
    answer_cleaned: str | None = Field(default=None, max_length=4000)
    term_corrections: list[TermCorrection] = Field(default_factory=list)
    jd_requirement_ids_answered: list[JdRequirementId] = Field(default_factory=list)
    asked_at: datetime
    answered_at: datetime | None = None

    @model_validator(mode="after")
    def _check_kind_and_answer_consistency(self) -> Self:
        """Kiểm tra loại lượt, thời điểm và các trường phụ thuộc câu trả lời."""
        if self.kind == "probe" and self.probe_type is None:
            raise ValueError("Lượt hỏi xoáy bắt buộc có probe_type.")
        if self.kind == "main" and self.probe_type is not None:
            raise ValueError("Câu hỏi chính không được có probe_type.")
        has_answer = self.answer_raw is not None
        if self.answered_at is not None:
            if not has_answer:
                raise ValueError("answered_at chỉ hợp lệ khi đã có answer_raw.")
            if (self.answered_at.tzinfo is None) != (self.asked_at.tzinfo is None):
                raise ValueError("asked_at và answered_at phải cùng có hoặc cùng không có múi giờ.")
            if self.answered_at < self.asked_at:
                raise ValueError("answered_at không được sớm hơn asked_at.")
        needs_answer = (
            bool(self.jd_requirement_ids_answered)
            or self.answer_cleaned is not None
            or bool(self.term_corrections)
        )
        if needs_answer and not has_answer:
            raise ValueError("Phủ yêu cầu JD, answer_cleaned, term_corrections cần có answer_raw.")
        if self.jd_requirement_ids_answered and not (self.answer_raw or "").strip():
            raise ValueError("Phủ yêu cầu JD cần answer_raw khác rỗng.")
        return self


def _check_turn_sequence(turns: list[InterviewTurn]) -> None:
    """Kiểm cấu trúc chuỗi lượt dùng chung cho `Transcript` và state của Agent 2.

    - `turn_id` duy nhất.
    - Chỉ số câu chính bắt đầu từ 1 và tăng đúng 1 mỗi câu chính (không nhảy cóc).
    - Mỗi chỉ số có đúng một lượt `main`, đứng đầu nhóm lượt của chỉ số đó.
    - Lượt `probe` luôn thuộc câu chính hiện tại (cùng chỉ số, `stage` và `topic_id`);
      tối đa 2 lượt xoáy mỗi câu chính.
    """
    turn_ids = [turn.turn_id for turn in turns]
    if len(turn_ids) != len(set(turn_ids)):
        raise ValueError("turn_id bị trùng.")
    current_index = 0
    probes_on_current = 0
    main_stage: Stage | None = None
    main_topic_id: str | None = None
    for turn in turns:
        if turn.kind == "main":
            if turn.main_question_index != current_index + 1:
                raise ValueError(
                    "main_question_index của câu hỏi chính phải bắt đầu từ 1 và tăng đúng 1."
                )
            current_index = turn.main_question_index
            probes_on_current = 0
            main_stage = turn.stage
            main_topic_id = turn.topic_id
            continue
        if current_index == 0:
            raise ValueError("Lượt đầu tiên của mỗi câu chính phải là câu hỏi chính.")
        if turn.main_question_index != current_index:
            raise ValueError("Lượt hỏi xoáy phải cùng chỉ số với câu hỏi chính đứng ngay trước.")
        if turn.stage != main_stage or turn.topic_id != main_topic_id:
            raise ValueError("Lượt hỏi xoáy phải cùng stage và topic_id với câu hỏi chính.")
        probes_on_current += 1
        if probes_on_current > MAX_PROBES_PER_MAIN_QUESTION:
            raise ValueError("Mỗi câu chính chỉ được hỏi xoáy tối đa 2 lượt.")


class Transcript(BaseModel):
    """Toàn bộ các lượt hỏi-đáp của một phiên (đã ẩn PII)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    session_id: str = Field(pattern=SESSION_ID_PATTERN)
    technical_language: Language
    turns: list[InterviewTurn] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_turn_structure(self) -> Self:
        """Kiểm cấu trúc chuỗi lượt (xem `_check_turn_sequence`)."""
        _check_turn_sequence(self.turns)
        return self


class TopicProgress(BaseModel):
    """Tiến độ một chủ đề theo góc nhìn của người phỏng vấn (vững, yếu, chưa rõ)."""

    model_config = ConfigDict(extra="forbid")

    topic_id: str = Field(pattern=TOPIC_ID_PATTERN)
    status: TopicStatus = "unclear"


class JdCoverageEntry(BaseModel):
    """Độ phủ của một yêu cầu JD: danh sách lượt đã có trả lời cho yêu cầu đó."""

    model_config = ConfigDict(extra="forbid")

    jd_requirement_id: str = Field(pattern=JD_REQUIREMENT_ID_PATTERN)
    answered_turn_ids: list[TurnId] = Field(default_factory=list)

    @model_validator(mode="after")
    def _require_unique_turn_ids(self) -> Self:
        """Một lượt chỉ được ghi nhận một lần cho cùng một yêu cầu JD."""
        if len(self.answered_turn_ids) != len(set(self.answered_turn_ids)):
            raise ValueError("answered_turn_ids bị trùng.")
        return self

    @property
    def covered(self) -> bool:
        """Đã phủ khi có lượt trả lời (state đã kiểm lượt đó có câu trả lời không rỗng)."""
        return bool(self.answered_turn_ids)


class IsolatedInterviewSessionState(BaseModel):
    """State của Agent 2: chỉ chứa kiểu công khai; kế hoạch lưu riêng qua SessionStore."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    session_id: str = Field(pattern=SESSION_ID_PATTERN)
    technical_language: Language
    # Mặc định "en" để state cũ trong database vẫn đọc được.
    hr_language: Language = "en"
    current_stage: Stage
    started_at: datetime | None = None
    turns: list[InterviewTurn] = Field(default_factory=list)
    topic_progress: list[TopicProgress] = Field(default_factory=list)
    jd_coverage: list[JdCoverageEntry] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_unique_ids_and_turn_references(self) -> Self:
        """Mã duy nhất; chuỗi lượt hợp lệ; phủ JD phải trỏ tới lượt đã trả lời đúng yêu cầu đó."""
        topic_ids = [item.topic_id for item in self.topic_progress]
        if len(topic_ids) != len(set(topic_ids)):
            raise ValueError("topic_id trong topic_progress bị trùng.")
        requirement_ids = [item.jd_requirement_id for item in self.jd_coverage]
        if len(requirement_ids) != len(set(requirement_ids)):
            raise ValueError("jd_requirement_id trong jd_coverage bị trùng.")
        _check_turn_sequence(self.turns)
        turns_by_id = {turn.turn_id: turn for turn in self.turns}
        for entry in self.jd_coverage:
            for turn_id in entry.answered_turn_ids:
                turn = turns_by_id.get(turn_id)
                if turn is None:
                    raise ValueError("answered_turn_ids trỏ tới lượt không có trong turns.")
                if turn.answer_raw is None or not turn.answer_raw.strip():
                    raise ValueError("answered_turn_ids trỏ tới lượt chưa có câu trả lời thực.")
                if entry.jd_requirement_id not in turn.jd_requirement_ids_answered:
                    raise ValueError(
                        "Lượt được trỏ tới không ghi nhận đã phủ yêu cầu JD của mục này."
                    )
        return self

    @property
    def main_questions_asked(self) -> int:
        """Số câu hỏi chính đã hỏi, suy ra từ `turns` (một nguồn sự thật)."""
        return sum(1 for turn in self.turns if turn.kind == "main")

    @property
    def probes_on_current_main(self) -> int:
        """Số lượt hỏi xoáy đứng sau câu hỏi chính gần nhất (0 nếu chưa có lượt nào)."""
        count = 0
        for turn in reversed(self.turns):
            if turn.kind == "main":
                break
            count += 1
        return count

    @classmethod
    def from_plan(cls, session_id: str, plan: PublicInterviewPlan) -> Self:
        """Khởi tạo state đầu phiên: giai đoạn đầu, mọi chủ đề 'chưa rõ', mọi yêu cầu chưa phủ."""
        return cls(
            session_id=session_id,
            technical_language=plan.technical_language,
            hr_language=plan.hr_language,
            current_stage=_ALL_STAGES[0],
            topic_progress=[TopicProgress(topic_id=topic.topic_id) for topic in plan.topics],
            jd_coverage=[JdCoverageEntry(jd_requirement_id=req.id) for req in plan.jd_requirements],
        )
