"""Schema đầu ra LLM và kết quả trung gian của Agent 1 khi lập kế hoạch phỏng vấn.

Thuộc vùng Agent 1 (được import `src.schemas.sealed` và `retriever`); không đặt trong
`src/schemas/` vì Agent 2 và API không cần các kiểu này. Chỉ `PlanningResult.plan` được phép
đi tiếp sang Agent 2; `PlanningResult.rubric` chỉ dành cho Agent 1 và `evaluator`.
"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.agent1_evaluator.retriever import RetrievalHit
from src.schemas.public import (
    DifficultyTier,
    Importance,
    PlanTopic,
    PublicInterviewPlan,
    ReviewStatus,
    ShortTerm,
    StageGoal,
    Topic,
    TopicPublic,
)
from src.schemas.sealed import DraftKey, DraftTrap, SealedRubric, TopicRubricDraft

# DraftKey, DraftTrap, TopicRubricDraft là kiểu đầu ra LLM khi sinh rubric (định nghĩa ở
# `sealed.py`); xuất lại ở đây để mọi kiểu đầu ra LLM của Agent 1 có một cửa import.
__all__ = [
    "CandidateView",
    "CoveragePatch",
    "DraftKey",
    "DraftTrap",
    "Need",
    "NeedsExtraction",
    "PlannedTopic",
    "PlanningDraft",
    "PlanningMeta",
    "PlanningResult",
    "PublicTextRewrite",
    "RewrittenText",
    "SearchQuery",
    "TopicDraft",
    "TopicRubricDraft",
]


class SearchQuery(BaseModel):
    """Một truy vấn ngắn tra kho, kèm ngôn ngữ."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=2, max_length=80)
    lang: Literal["vi", "en"]


class Need(BaseModel):
    """Một nhu cầu cần kiểm tra. Thứ tự field: bằng chứng trước, truy vấn sau."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[RPS][0-9]+$")
    source: Literal["jd", "project", "skill"]
    summary: str = Field(min_length=5, max_length=200)
    evidence: str = Field(min_length=1, max_length=500)
    topic: PlanTopic
    tier: DifficultyTier
    importance: Importance
    queries: list[SearchQuery] = Field(min_length=1, max_length=3)


class NeedsExtraction(BaseModel):
    """Đầu ra LLM của bước tách nhu cầu."""

    model_config = ConfigDict(extra="forbid")

    needs: list[Need] = Field(min_length=1, max_length=40)


class CandidateView(BaseModel):
    """Góc nhìn công khai của một mẩu kho: do CODE dựng từ `RetrievalHit`, không phải đầu ra LLM.

    Không chứa keys, traps, truth, body, bm25_text hay embed_text.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_id: str  # concept.id nếu là concept_question, ngược lại chunk_id
    kind: Literal["concept_question", "note_qa", "note_section"]
    text: str  # câu hỏi, hoặc tiêu đề mục/chương với note_section
    topic: Topic | None
    difficulty_tier: DifficultyTier | None
    review_status: ReviewStatus | None
    cosine: float
    reusable: bool


class TopicDraft(BaseModel):
    """Chủ đề do LLM đề xuất; không có giai đoạn `intro_project` (giai đoạn không chấm)."""

    model_config = ConfigDict(extra="forbid")

    need_ids: list[str] = Field(default_factory=list, max_length=6)
    name: str = Field(min_length=3, max_length=120)
    stage: Literal["project_deep_dive", "skills", "technical", "jd_gap", "scenario"]
    difficulty_tier: DifficultyTier
    reuse_question_id: str | None = None
    seed_question: str | None = Field(default=None, min_length=10, max_length=500)
    # Độ dài từng hint (5-200 ký tự) do code lọc, không ép ở schema để một hint hỏng
    # không làm hỏng cả đầu ra.
    probe_hints: list[str] = Field(default_factory=list, max_length=5)


class PlanningDraft(BaseModel):
    """Đầu ra LLM của lời gọi lập chủ đề."""

    model_config = ConfigDict(extra="forbid")

    stage_goals: list[StageGoal]
    projects: list[str] = Field(min_length=1, max_length=5)
    inferred_skills: list[ShortTerm] = Field(default_factory=list, max_length=30)
    glossary: list[ShortTerm] = Field(default_factory=list, max_length=50)
    topics: list[TopicDraft] = Field(min_length=1, max_length=12)


class CoveragePatch(BaseModel):
    """Đầu ra LLM của lời gọi bổ sung chủ đề cho yêu cầu JD chưa được phủ."""

    model_config = ConfigDict(extra="forbid")

    topics: list[TopicDraft] = Field(default_factory=list, max_length=5)


class RewrittenText(BaseModel):
    """Một văn bản công khai đã được viết lại, trỏ về vị trí gốc."""

    model_config = ConfigDict(extra="forbid")

    location: str
    text: str = Field(min_length=5, max_length=500)


class PublicTextRewrite(BaseModel):
    """Đầu ra LLM của lời gọi viết lại văn bản công khai bị gắn cờ rò."""

    model_config = ConfigDict(extra="forbid")

    items: list[RewrittenText]


@dataclass(frozen=True)
class PlannedTopic:
    """Chủ đề đã chốt: phần công khai cùng dữ liệu kho dành riêng cho Agent 1."""

    public: TopicPublic  # topic_id do code gán T1..Tn
    need_ids: tuple[str, ...]
    reuse_hit: RetrievalHit | None  # câu reviewed được dùng lại (đã kiểm)
    example_hits: tuple[RetrievalHit, ...]  # tối đa planner_examples_per_topic, cho sinh rubric


@dataclass(frozen=True)
class PlanningMeta:
    """Số liệu kỹ thuật của một lần lập kế hoạch (không chứa nội dung)."""

    prompt_versions: dict[str, str]
    model_ids: dict[str, str]  # tên lời gọi -> model_id
    llm_calls: int
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    counts: dict[str, int]


@dataclass(frozen=True)
class PlanningResult:
    """Kết quả lập kế hoạch: `plan` công khai, `rubric` niêm phong, `meta` số liệu."""

    plan: PublicInterviewPlan
    rubric: SealedRubric
    meta: PlanningMeta
