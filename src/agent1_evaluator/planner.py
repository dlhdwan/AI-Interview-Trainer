"""Agent 1 lập kế hoạch phỏng vấn: tra kho theo nhu cầu, lập chủ đề, sinh rubric, kiểm chống rò.

Luồng `build_interview_plan`: tách nhu cầu -> tra kho -> lập chủ đề (kèm vá độ phủ JD) -> sinh
rubric niêm phong -> dựng `PublicInterviewPlan` -> kiểm rò và xử lý rò. Đầu vào `CandidateInput`
được giả định ĐÃ ẩn PII (việc của task `intake`).

Nguyên tắc cô lập (xem plan): các lời gọi viết văn bản công khai (planning, coverage_patch,
public_rewrite) chỉ nhận `CandidateView`, không bao giờ thấy keys/traps/truth/body của kho. Log
chỉ ghi số đếm, model, token, độ trễ và `session_id`; không ghi nội dung hồ sơ, prompt, đầu ra
LLM, truy vấn, tên chủ đề, `chunk_id` hay nội dung rò.
"""

import asyncio
import logging
import re
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol, runtime_checkable

from pydantic import ValidationError

from src.agent1_evaluator.leak_guard import (
    LeakFinding,
    assert_no_leaks,
    find_leaks,
    public_texts,
)
from src.agent1_evaluator.needs import NeedsResult, extract_needs
from src.agent1_evaluator.planning_schemas import (
    CandidateView,
    CoveragePatch,
    Need,
    PlannedTopic,
    PlanningDraft,
    PlanningMeta,
    PlanningResult,
    PublicTextRewrite,
    TopicDraft,
)
from src.agent1_evaluator.prompts import (
    PLANNING_PROMPT_KEYS,
    PROMPT_VERSIONS,
    build_coverage_patch_prompt,
    build_planning_prompt,
    build_public_rewrite_prompt,
)
from src.agent1_evaluator.retriever import RetrievalHit, RetrievalRequest
from src.agent1_evaluator.rubric_builder import build_sealed_rubric
from src.core.config import Settings
from src.core.errors import LLMOutputError, RubricIsolationError
from src.interview_flow import language_for_stage
from src.ports.embedding import EmbeddingClient
from src.ports.llm import LLMClient, LLMMessage, LLMUsage
from src.schemas.public import (
    REVIEWED_STATUS,
    CandidateInput,
    Importance,
    Language,
    ProbingPatternBank,
    PublicInterviewPlan,
    StagePlan,
    TopicPublic,
)
from src.schemas.sealed import SealedRubric, check_rubric_matches_plan

logger = logging.getLogger(__name__)

# Mức quan trọng của yêu cầu JD bắt buộc có chủ đề phủ (độ phủ lớp 1). Khớp luật dừng của
# `interview_flow` (mọi yêu cầu JD, cả `nice`, phải được hỏi và có trả lời). Đổi tại đây nếu chỉ
# muốn ép phủ `must`.
COVERAGE_REQUIRED_IMPORTANCE: Final[frozenset[Importance]] = frozenset({"must", "nice"})

_TOPIC_STAGES: Final = ("project_deep_dive", "skills", "technical", "jd_gap", "scenario")
_REQUIRED_STAGES: Final = ("project_deep_dive", "technical", "scenario")
_JD_GAP_STAGE: Final = "jd_gap"
_MIN_HINT_CHARS: Final = 5
_MAX_HINT_CHARS: Final = 200
_MAX_NAME_CHARS: Final = 120
_MIN_SEED_CHARS: Final = 10
# Kho câu hỏi hiện viết bằng tiếng Việt (concept không có trường ngôn ngữ).
_BANK_LANGUAGE: Final[Language] = "vi"
_MAX_REPORTED_VIOLATIONS: Final = 10


@runtime_checkable
class BankSearcher(Protocol):
    """Cổng tra kho mà planner cần (`BankRetriever` thỏa Protocol này)."""

    @property
    def is_empty(self) -> bool:
        """True khi kho không có mẩu nào."""
        ...

    def search_many(
        self, requests: Sequence[RetrievalRequest], *, top_k: int | None = None
    ) -> dict[str, list[RetrievalHit]]:
        """Tra theo lô; trả danh sách hit theo `request_id`."""
        ...


@dataclass
class _Tally:
    """Cộng dồn số lời gọi LLM và token (không giữ nội dung)."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    model_ids: dict[str, str] = field(default_factory=dict)

    def add(self, name: str, model_id: str, usage: LLMUsage) -> None:
        self.calls += 1
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens
        self.cached_input_tokens += usage.cached_input_tokens
        self.model_ids[name] = model_id


@dataclass
class _TopicPlanning:
    """Kết quả nội bộ của bước lập chủ đề, kèm số đếm cho `PlanningMeta`."""

    stage_plan: StagePlan
    topics: list[PlannedTopic]
    glossary: list[str]
    reuse_rejected: int
    coverage_patched: int
    coverage_forced: int


# ----------------------------------------------------------------------------------------
# T3. Tra kho
# ----------------------------------------------------------------------------------------


async def retrieve_candidates(
    needs: Sequence[Need], retriever: BankSearcher
) -> dict[str, list[RetrievalHit]]:
    """Tra kho một lần cho mọi nhu cầu; kho rỗng thì trả danh sách rỗng, không gọi `search_many`."""
    if retriever.is_empty or not needs:
        return {need.id: [] for need in needs}
    requests = [
        RetrievalRequest(
            request_id=need.id, queries=[query.text for query in need.queries], topic=need.topic
        )
        for need in needs
    ]
    found = await asyncio.to_thread(retriever.search_many, requests)
    return {need.id: list(found.get(need.id, [])) for need in needs}


def is_reusable(hit: RetrievalHit, *, min_cosine: float, need_topic: str | None = None) -> bool:
    """Hit dùng lại được: câu khái niệm đã duyệt, có truth, đủ gần truy vấn.

    `need_topic` khác `Other` thì hit còn phải cùng topic với nhu cầu (nhu cầu `Other`/None giữ
    hành vi cũ), khớp quy tắc kiểm ở `_pick_reuse`.
    """
    concept = hit.chunk.concept
    return (
        hit.chunk.kind == "concept_question"
        and concept is not None
        and concept.review_status == REVIEWED_STATUS
        and concept.core_technical_truth is not None
        and hit.cosine >= min_cosine
        and _topic_matches(need_topic, hit.chunk.topic)
    )


def _candidate_id(hit: RetrievalHit) -> str:
    """`concept.id` với câu khái niệm, ngược lại `chunk_id`."""
    concept = hit.chunk.concept
    if hit.chunk.kind == "concept_question" and concept is not None:
        return concept.id
    return hit.chunk.chunk_id


def to_candidate_view(
    hit: RetrievalHit, *, min_cosine: float, need_topic: str | None = None
) -> CandidateView:
    """Góc nhìn công khai của hit; tuyệt đối không chép keys/traps/truth/body/bm25/embed text."""
    chunk = hit.chunk
    if chunk.kind == "note_section":
        text = chunk.section_title or chunk.chapter_title or "(không tiêu đề)"
    else:
        text = chunk.question or "(không tiêu đề)"
    return CandidateView(
        candidate_id=_candidate_id(hit),
        kind=chunk.kind,
        text=text,
        topic=chunk.topic,
        difficulty_tier=chunk.difficulty_tier,
        review_status=chunk.review_status,
        cosine=hit.cosine,
        reusable=is_reusable(hit, min_cosine=min_cosine, need_topic=need_topic),
    )


# ----------------------------------------------------------------------------------------
# T3. Kiểm ngữ nghĩa bản nháp chủ đề
# ----------------------------------------------------------------------------------------


def _stage_skills(candidate: CandidateInput, draft: PlanningDraft) -> list[str]:
    """Skills ứng viên khai báo nếu có, ngược lại skills LLM suy ra."""
    return list(candidate.skills) if candidate.skills else list(draft.inferred_skills)


def _build_stage_plan(candidate: CandidateInput, draft: PlanningDraft) -> StagePlan:
    return StagePlan(
        goals=draft.stage_goals,
        projects=draft.projects,
        skills=_stage_skills(candidate, draft),
    )


def _stage_plan_violations(candidate: CandidateInput, draft: PlanningDraft) -> list[str]:
    """Lỗi validate của `StagePlan`, chỉ lấy thông điệp lỗi (không lấy giá trị đầu vào)."""
    try:
        _build_stage_plan(candidate, draft)
    except ValidationError as exc:
        return [
            f"stage_plan ({'.'.join(str(part) for part in err['loc'])}): {err['msg']}"
            for err in exc.errors()
        ]
    return []


def _draft_violations(
    candidate: CandidateInput,
    draft: PlanningDraft,
    needs: Sequence[Need],
    settings: Settings,
) -> list[str]:
    """Danh sách vi phạm ngữ nghĩa của bản nháp (rỗng nghĩa là hợp lệ)."""
    violations = _stage_plan_violations(candidate, draft)
    per_stage = Counter(topic.stage for topic in draft.topics)
    for stage in _TOPIC_STAGES:
        limit = getattr(settings, f"stage_budget_{stage}")
        if per_stage[stage] > limit:
            violations.append(
                f"Giai đoạn '{stage}' có {per_stage[stage]} chủ đề, vượt giới hạn {limit}."
            )
    required = list(_REQUIRED_STAGES)
    if any(need.source == "skill" for need in needs):
        required.append("skills")
    violations.extend(
        f"Thiếu chủ đề ở giai đoạn '{stage}'." for stage in required if per_stage[stage] == 0
    )
    known = {need.id for need in needs}
    unknown = sorted({nid for topic in draft.topics for nid in topic.need_ids} - known)
    if unknown:
        violations.append(f"need_ids trỏ tới mã không tồn tại: {', '.join(unknown)}.")
    return violations


def _retry_messages(draft: PlanningDraft, violations: Sequence[str]) -> list[LLMMessage]:
    """Lượt `assistant` (đầu ra cũ) và lượt `user` liệt kê vi phạm để LLM sửa."""
    listed = "\n".join(f"- {item}" for item in violations[:_MAX_REPORTED_VIOLATIONS])
    feedback = (
        "Kế hoạch vừa rồi vi phạm các điểm sau. Hãy sửa và trả lại TOÀN BỘ kế hoạch:\n" + listed
    )
    return [
        LLMMessage(role="assistant", content=draft.model_dump_json()),
        LLMMessage(role="user", content=feedback),
    ]


async def _request_planning_draft(
    candidate: CandidateInput,
    needs: Sequence[Need],
    views_by_need: Mapping[str, Sequence[CandidateView]],
    llm: LLMClient,
    settings: Settings,
    probing_patterns: ProbingPatternBank | None,
    tally: _Tally,
) -> PlanningDraft:
    """Gọi LLM lập chủ đề; vi phạm ngữ nghĩa thì thử lại tối đa `planner_semantic_retries` lần."""
    stage_limits = {stage: getattr(settings, f"stage_budget_{stage}") for stage in _TOPIC_STAGES}
    intents = [pattern.intent for pattern in probing_patterns.patterns] if probing_patterns else []
    system, messages = build_planning_prompt(
        candidate,
        needs,
        views_by_need,
        stage_limits,
        intents,
        candidate.technical_language,
        candidate.hr_language,
    )
    for attempt in range(settings.planner_semantic_retries + 1):
        result = await llm.generate_structured(
            role="planner", system=system, messages=messages, output_type=PlanningDraft
        )
        tally.add("planning", result.model_id, result.usage)
        violations = _draft_violations(candidate, result.parsed, needs, settings)
        if not violations:
            return result.parsed
        if attempt == settings.planner_semantic_retries:
            raise LLMOutputError(
                f"Kế hoạch chủ đề vẫn vi phạm {len(violations)} điều sau "
                f"{settings.planner_semantic_retries + 1} lần gọi."
            )
        messages = [*messages, *_retry_messages(result.parsed, violations)]
    raise AssertionError("unreachable")  # vòng lặp luôn return hoặc raise


# ----------------------------------------------------------------------------------------
# T3. Độ phủ JD lớp 1
# ----------------------------------------------------------------------------------------


def _uncovered_requirements(topics: Sequence[TopicDraft], needs: Sequence[Need]) -> list[Need]:
    """Yêu cầu JD (thuộc mức bắt buộc phủ) chưa có chủ đề nào phủ, giữ thứ tự gốc."""
    covered = {nid for topic in topics for nid in topic.need_ids}
    return [
        need
        for need in needs
        if need.source == "jd"
        and need.importance in COVERAGE_REQUIRED_IMPORTANCE
        and need.id not in covered
    ]


def _usable_patch_topics(
    patch: CoveragePatch, missing: Sequence[Need], limit: int
) -> list[TopicDraft]:
    """Giữ chủ đề vá hợp lệ: ép `jd_gap`, chỉ giữ mã thiếu, không vượt phần ngân sách còn lại."""
    missing_ids = {need.id for need in missing}
    usable: list[TopicDraft] = []
    for topic in patch.topics:
        need_ids = [nid for nid in dict.fromkeys(topic.need_ids) if nid in missing_ids]
        if not need_ids:
            continue
        usable.append(topic.model_copy(update={"stage": _JD_GAP_STAGE, "need_ids": need_ids}))
        if len(usable) == limit:
            break
    return usable


async def _patch_coverage(
    topics: list[TopicDraft],
    missing: Sequence[Need],
    views_by_need: Mapping[str, Sequence[CandidateView]],
    llm: LLMClient,
    settings: Settings,
    technical_language: Language,
    tally: _Tally,
) -> list[TopicDraft]:
    """Một lời gọi `CoveragePatch` cho các yêu cầu thiếu; trả các chủ đề vá dùng được."""
    used = sum(1 for topic in topics if topic.stage == _JD_GAP_STAGE)
    room = settings.stage_budget_jd_gap - used
    if room <= 0:
        return []
    system, messages = build_coverage_patch_prompt(
        missing,
        topics,
        views_by_need,
        room,
        technical_language,
    )
    try:
        result = await llm.generate_structured(
            role="planner", system=system, messages=messages, output_type=CoveragePatch
        )
    except LLMOutputError:
        logger.warning("Vá độ phủ JD không nhận được đầu ra hợp lệ, chuyển sang gắn ép.")
        return []
    tally.add("coverage_patch", result.model_id, result.usage)
    return _usable_patch_topics(result.parsed, missing, room)


def _force_coverage(topics: list[TopicDraft], missing: Sequence[Need]) -> int:
    """Gắn mã còn thiếu vào chủ đề `jd_gap` đang phủ ít mã nhất, hoặc tạo chủ đề `jd_gap` mới."""
    for need in missing:
        gap_topics = [topic for topic in topics if topic.stage == _JD_GAP_STAGE]
        if gap_topics:
            target = min(gap_topics, key=lambda topic: len(topic.need_ids))
            target.need_ids.append(need.id)
            continue
        topics.append(
            TopicDraft(
                need_ids=[need.id],
                name=f"JD: {need.summary}"[:_MAX_NAME_CHARS],
                stage=_JD_GAP_STAGE,
                difficulty_tier=need.tier,
            )
        )
    return len(missing)


async def ensure_jd_coverage(
    topics: list[TopicDraft],
    needs: Sequence[Need],
    views_by_need: Mapping[str, Sequence[CandidateView]],
    llm: LLMClient,
    *,
    settings: Settings,
    technical_language: Language,
    tally: _Tally,
) -> tuple[list[TopicDraft], int, int]:
    """Bảo đảm mọi yêu cầu JD có chủ đề; trả `(chủ đề, số chủ đề vá, số mã bị gắn ép)`.

    Thiếu thì gọi `CoveragePatch` (chủ đề vá luôn thuộc `jd_gap`, không vượt ngân sách còn lại);
    sau khi vá vẫn thiếu thì code gắn ép, không raise.
    """
    missing = _uncovered_requirements(topics, needs)
    if not missing:
        return topics, 0, 0
    patches = await _patch_coverage(
        topics, missing, views_by_need, llm, settings, technical_language, tally
    )
    topics = [*topics, *patches]
    still_missing = _uncovered_requirements(topics, needs)
    forced = _force_coverage(topics, still_missing) if still_missing else 0
    return topics, len(patches), forced


# ----------------------------------------------------------------------------------------
# T3. Dựng PlannedTopic
# ----------------------------------------------------------------------------------------


def _topic_hits(
    need_ids: Sequence[str], hits: Mapping[str, list[RetrievalHit]]
) -> list[RetrievalHit]:
    """Gom hit của các nhu cầu, bỏ trùng theo `chunk_id` (giữ bản RRF cao nhất), xếp ổn định."""
    best: dict[str, RetrievalHit] = {}
    for need_id in need_ids:
        for hit in hits.get(need_id, []):
            current = best.get(hit.chunk.chunk_id)
            if current is None or hit.rrf_score > current.rrf_score:
                best[hit.chunk.chunk_id] = hit
    return sorted(best.values(), key=lambda hit: (-hit.rrf_score, -hit.cosine, hit.chunk.chunk_id))


def _topic_matches(need_topic: str | None, hit_topic: str | None) -> bool:
    """Hit hợp topic của nhu cầu: nhu cầu `Other`/None nhận mọi topic, ngược lại phải trùng."""
    return need_topic is None or need_topic == "Other" or need_topic == hit_topic


def _eligible_chunk_ids(
    need_ids: Sequence[str],
    needs_by_id: Mapping[str, Need],
    hits: Mapping[str, list[RetrievalHit]],
) -> frozenset[str]:
    """`chunk_id` dùng lại được: kiểm từng cặp (nhu cầu, hit) chứ không gộp topic cả nhóm.

    Hit phải nằm trong danh sách hit của chính nhu cầu đó và hợp topic của nhu cầu đó.
    """
    eligible: set[str] = set()
    for need_id in need_ids:
        need = needs_by_id.get(need_id)
        need_topic = need.topic if need is not None else None
        eligible.update(
            hit.chunk.chunk_id
            for hit in hits.get(need_id, [])
            if _topic_matches(need_topic, hit.chunk.topic)
        )
    return frozenset(eligible)


def _pick_reuse(
    draft: TopicDraft,
    candidates: Sequence[RetrievalHit],
    used_concepts: set[str],
    min_cosine: float,
    eligible_chunk_ids: frozenset[str],
) -> RetrievalHit | None:
    """Câu dùng lại hợp lệ: thuộc `eligible_chunk_ids`, `reusable`, chưa dùng nơi khác.

    Hit khác topic lọt vào nhờ cộng điểm mềm của retriever chỉ là ngữ cảnh, không làm seed hay
    rubric (xem `_eligible_chunk_ids`).
    """
    for hit in candidates:
        if (
            _candidate_id(hit) == draft.reuse_question_id
            and hit.chunk.chunk_id in eligible_chunk_ids
            and is_reusable(hit, min_cosine=min_cosine)
            and _candidate_id(hit) not in used_concepts
        ):
            return hit
    return None


def _clean_hints(hints: Sequence[str]) -> list[str]:
    """Giữ hint dài 5-200 ký tự; hint ngoài khoảng thì bỏ (không cắt chữ)."""
    cleaned = (hint.strip() for hint in hints)
    return [hint for hint in cleaned if _MIN_HINT_CHARS <= len(hint) <= _MAX_HINT_CHARS]


def _seed_question(
    draft: TopicDraft,
    reuse_hit: RetrievalHit | None,
    technical_language: Language,
    hr_language: Language,
) -> str | None:
    """Ưu tiên seed LLM đã gắn ngữ cảnh CV/JD; thiếu hoặc quá ngắn mới lấy câu kho (đã duyệt).

    Rubric của câu kho vẫn dùng nguyên, chỉ câu chữ hiển thị là của LLM. Kho viết bằng tiếng Việt
    (concept không có trường ngôn ngữ nên coi là `vi`), vì vậy chỉ lấy câu kho khi ngôn ngữ của
    GIAI ĐOẠN chủ đề (phần HR theo `hr_language`, còn lại theo `technical_language`) là `vi`.
    """
    if draft.seed_question is not None and len(draft.seed_question.strip()) >= _MIN_SEED_CHARS:
        return draft.seed_question.strip()
    stage_language = language_for_stage(draft.stage, technical_language, hr_language)
    if (
        reuse_hit is not None
        and reuse_hit.chunk.concept is not None
        and stage_language == _BANK_LANGUAGE
    ):
        question = reuse_hit.chunk.concept.question.strip()
        if len(question) >= _MIN_SEED_CHARS:
            return question
    return draft.seed_question


def _to_planned_topics(
    drafts: Sequence[TopicDraft],
    needs: Sequence[Need],
    hits: Mapping[str, list[RetrievalHit]],
    settings: Settings,
    technical_language: Language,
    hr_language: Language,
) -> tuple[list[PlannedTopic], int]:
    """Dựng `PlannedTopic` (gán `T1..Tn`); trả kèm số câu dùng lại bị từ chối."""
    source_by_id = {need.id: need.source for need in needs}
    needs_by_id = {need.id: need for need in needs}
    used_concepts: set[str] = set()
    rejected = 0
    planned: list[PlannedTopic] = []
    for index, draft in enumerate(drafts, start=1):
        need_ids = tuple(dict.fromkeys(draft.need_ids))
        candidates = _topic_hits(need_ids, hits)
        reuse_hit = None
        if draft.reuse_question_id is not None:
            reuse_hit = _pick_reuse(
                draft,
                candidates,
                used_concepts,
                settings.planner_reuse_min_cosine,
                _eligible_chunk_ids(need_ids, needs_by_id, hits),
            )
            if reuse_hit is None:
                rejected += 1
            else:
                used_concepts.add(_candidate_id(reuse_hit))
        examples = [
            hit
            for hit in candidates
            if reuse_hit is None or hit.chunk.chunk_id != reuse_hit.chunk.chunk_id
        ][: settings.planner_examples_per_topic]
        public = TopicPublic(
            topic_id=f"T{index}",
            name=draft.name,
            stage=draft.stage,
            difficulty_tier=draft.difficulty_tier,
            jd_requirement_ids=[nid for nid in need_ids if source_by_id.get(nid) == "jd"],
            seed_question=_seed_question(draft, reuse_hit, technical_language, hr_language),
            probe_hints=_clean_hints(draft.probe_hints),
        )
        planned.append(PlannedTopic(public, need_ids, reuse_hit, tuple(examples)))
    return planned, rejected


async def _plan_topics(
    candidate: CandidateInput,
    needs: NeedsResult,
    hits: Mapping[str, list[RetrievalHit]],
    llm: LLMClient,
    *,
    settings: Settings,
    probing_patterns: ProbingPatternBank | None,
    tally: _Tally,
) -> _TopicPlanning:
    """Lập `StagePlan` và danh sách chủ đề (gồm vá độ phủ JD)."""
    min_cosine = settings.planner_reuse_min_cosine
    views_by_need = {
        need.id: [
            to_candidate_view(hit, min_cosine=min_cosine, need_topic=need.topic)
            for hit in hits.get(need.id, [])
        ]
        for need in needs.needs
    }
    draft = await _request_planning_draft(
        candidate, needs.needs, views_by_need, llm, settings, probing_patterns, tally
    )
    drafts = [topic.model_copy(deep=True) for topic in draft.topics]
    drafts, patched, forced = await ensure_jd_coverage(
        drafts,
        needs.needs,
        views_by_need,
        llm,
        settings=settings,
        technical_language=candidate.technical_language,
        tally=tally,
    )
    topics, rejected = _to_planned_topics(
        drafts,
        needs.needs,
        hits,
        settings,
        candidate.technical_language,
        candidate.hr_language,
    )
    return _TopicPlanning(
        stage_plan=_build_stage_plan(candidate, draft),
        topics=topics,
        glossary=list(draft.glossary),
        reuse_rejected=rejected,
        coverage_patched=patched,
        coverage_forced=forced,
    )


async def plan_topics(
    candidate: CandidateInput,
    needs: NeedsResult,
    hits: Mapping[str, list[RetrievalHit]],
    llm: LLMClient,
    *,
    settings: Settings,
    probing_patterns: ProbingPatternBank | None = None,
) -> tuple[StagePlan, list[PlannedTopic], list[str]]:
    """Lập `StagePlan`, danh sách chủ đề đã chốt và glossary.

    Vi phạm ngữ nghĩa thì thử lại tối đa `planner_semantic_retries` lần rồi raise `LLMOutputError`.
    """
    planning = await _plan_topics(
        candidate,
        needs,
        hits,
        llm,
        settings=settings,
        probing_patterns=probing_patterns,
        tally=_Tally(),
    )
    return planning.stage_plan, planning.topics, planning.glossary


# ----------------------------------------------------------------------------------------
# T6. Xử lý rò rỉ trong văn bản công khai
# ----------------------------------------------------------------------------------------

_TOPIC_LOCATION = re.compile(r"^topics\[(T[0-9]+)\]\.(name|seed_question|probe_hints\[([0-9]+)\])$")
_GLOSSARY_LOCATION = re.compile(r"^glossary\[([0-9]+)\]$")
_STAGE_LOCATION = re.compile(r"^stage_plan\[([a-z_]+)\]\.(objective|seed_question)$")


def _find_topic(data: dict[str, Any], topic_id: str) -> dict[str, Any] | None:
    return next((topic for topic in data["topics"] if topic["topic_id"] == topic_id), None)


def _set_text(data: dict[str, Any], location: str, text: str) -> bool:
    """Thay văn bản tại `location` trong bản dump của plan; False nếu vị trí không có."""
    if match := _TOPIC_LOCATION.match(location):
        topic = _find_topic(data, match.group(1))
        if topic is None:
            return False
        if match.group(3) is not None:
            index = int(match.group(3))
            if index >= len(topic["probe_hints"]):
                return False
            topic["probe_hints"][index] = text
        else:
            topic[match.group(2)] = text
        return True
    if match := _GLOSSARY_LOCATION.match(location):
        index = int(match.group(1))
        if index >= len(data["glossary"]):
            return False
        data["glossary"][index] = text
        return True
    if match := _STAGE_LOCATION.match(location):
        goal = next((g for g in data["stage_plan"]["goals"] if g["stage"] == match.group(1)), None)
        if goal is None:
            return False
        goal[match.group(2)] = text
        return True
    return False


def _apply_rewrites(plan: PublicInterviewPlan, rewrites: Mapping[str, str]) -> PublicInterviewPlan:
    """Áp từng bản viết lại; bản không qua validate (ví dụ hint dài quá 200) bị bỏ qua."""
    current = plan
    for location, text in rewrites.items():
        data = current.model_dump()
        if not _set_text(data, location, text):
            continue
        try:
            current = PublicInterviewPlan.model_validate(data)
        except ValidationError:
            continue
    return current


def _drop_items(plan: PublicInterviewPlan, locations: set[str]) -> PublicInterviewPlan:
    """Bỏ hint/glossary, đặt seed chủ đề về None cho các vị trí còn rò."""
    data = plan.model_dump()
    hint_drops: dict[str, set[int]] = {}
    glossary_drops: set[int] = set()
    for location in locations:
        if match := _TOPIC_LOCATION.match(location):
            if match.group(3) is not None:
                hint_drops.setdefault(match.group(1), set()).add(int(match.group(3)))
            elif match.group(2) == "seed_question":
                topic = _find_topic(data, match.group(1))
                if topic is not None:
                    topic["seed_question"] = None
        elif match := _GLOSSARY_LOCATION.match(location):
            glossary_drops.add(int(match.group(1)))
    for topic in data["topics"]:
        dropped = hint_drops.get(topic["topic_id"], set())
        topic["probe_hints"] = [h for i, h in enumerate(topic["probe_hints"]) if i not in dropped]
    data["glossary"] = [t for i, t in enumerate(data["glossary"]) if i not in glossary_drops]
    return PublicInterviewPlan.model_validate(data)


def _is_fatal_location(location: str) -> bool:
    """Tên chủ đề và `stage_plan` rò dai dẳng thì không bỏ được: fail closed."""
    return location.endswith(".name") or location.startswith("stage_plan[")


@dataclass
class _LeakOutcome:
    plan: PublicInterviewPlan
    leaks_found: int
    leaks_rewritten: int
    items_dropped: int


async def _handle_leaks(
    plan: PublicInterviewPlan,
    rubric: SealedRubric,
    llm: LLMClient,
    *,
    settings: Settings,
    embedder: EmbeddingClient | None,
    tally: _Tally,
) -> _LeakOutcome:
    """Viết lại văn bản rò (tối đa `leak_rewrite_attempts` lần), rồi bỏ hoặc raise nếu còn rò."""
    # Embedding đồng bộ (ONNX) nên chạy ở thread riêng để không chặn event loop của worker.
    findings = await asyncio.to_thread(
        find_leaks, plan, rubric, settings=settings, embedder=embedder
    )
    leaks_found = len(findings)
    replaced: set[str] = set()
    for _ in range(settings.leak_rewrite_attempts):
        if not findings:
            break
        flagged = {finding.location for finding in findings}
        items = [(loc, text) for loc, text in public_texts(plan) if loc in flagged]
        system, messages = build_public_rewrite_prompt(items)
        result = await llm.generate_structured(
            role="planner", system=system, messages=messages, output_type=PublicTextRewrite
        )
        tally.add("public_rewrite", result.model_id, result.usage)
        rewrites = {
            item.location: item.text for item in result.parsed.items if item.location in flagged
        }
        plan = _apply_rewrites(plan, rewrites)
        replaced |= set(rewrites)
        findings = await asyncio.to_thread(
            find_leaks, plan, rubric, settings=settings, embedder=embedder
        )

    remaining = _unique_locations(findings)
    if any(_is_fatal_location(location) for location in remaining):
        raise RubricIsolationError(
            f"Văn bản cốt lõi của kế hoạch vẫn rò rubric sau khi viết lại: {sorted(remaining)}."
        )
    if remaining:
        plan = _drop_items(plan, set(remaining))
    await asyncio.to_thread(assert_no_leaks, plan, rubric, settings=settings, embedder=embedder)
    return _LeakOutcome(
        plan=plan,
        leaks_found=leaks_found,
        leaks_rewritten=len(replaced - set(remaining)),
        items_dropped=len(remaining),
    )


def _unique_locations(findings: Sequence[LeakFinding]) -> list[str]:
    return list(dict.fromkeys(finding.location for finding in findings))


# ----------------------------------------------------------------------------------------
# T6. Ghép nối
# ----------------------------------------------------------------------------------------


def _build_counts(
    needs: NeedsResult,
    planning: _TopicPlanning,
    rubric: SealedRubric,
    leaks: _LeakOutcome,
) -> dict[str, int]:
    """Số đếm của một lần lập kế hoạch (chỉ số, không nội dung)."""
    by_stage = Counter(topic.public.stage for topic in planning.topics)
    provenance = Counter(item.provenance for item in rubric.topic_rubrics)
    counts = {
        "needs_total": len(needs.needs),
        "needs_dropped_unsupported": needs.dropped_unsupported,
        "needs_merged": needs.merged_duplicates,
        "needs_dropped_over_cap": needs.dropped_over_cap,
        "jd_requirements": len(needs.jd_requirements),
    }
    counts.update({f"topics_{stage}": by_stage[stage] for stage in _TOPIC_STAGES})
    counts.update(
        {
            "rubrics_reviewed": provenance["reviewed"],
            "rubrics_generated": provenance["generated"],
            "reuse_rejected": planning.reuse_rejected,
            "coverage_patched": planning.coverage_patched,
            "coverage_forced": planning.coverage_forced,
            "leaks_found": leaks.leaks_found,
            "leaks_rewritten": leaks.leaks_rewritten,
            "public_items_dropped": leaks.items_dropped,
        }
    )
    return counts


async def build_interview_plan(
    session_id: str,
    candidate: CandidateInput,
    *,
    llm: LLMClient,
    retriever: BankSearcher,
    settings: Settings,
    embedder: EmbeddingClient | None = None,
    probing_patterns: ProbingPatternBank | None = None,
) -> PlanningResult:
    """Lập kế hoạch phỏng vấn: `PublicInterviewPlan` cho Agent 2 và `SealedRubric` cho Agent 1.

    `candidate` đã được ẩn PII. Trước khi trả về, code kiểm không văn bản công khai nào làm lộ
    rubric (viết lại, bỏ, hoặc raise `RubricIsolationError` nếu rò ở tên chủ đề/stage_plan).
    """
    started = time.perf_counter()
    tally = _Tally()

    needs = await extract_needs(candidate, llm, settings=settings)
    tally.add("needs", needs.model_id, needs.usage)
    hits = await retrieve_candidates(needs.needs, retriever)
    planning = await _plan_topics(
        candidate,
        needs,
        hits,
        llm,
        settings=settings,
        probing_patterns=probing_patterns,
        tally=tally,
    )
    rubric, rubric_results = await build_sealed_rubric(
        session_id, candidate, planning.topics, llm, settings=settings
    )
    for name, result in rubric_results:
        tally.add(name, result.model_id, result.usage)

    plan = PublicInterviewPlan(
        technical_language=candidate.technical_language,
        hr_language=candidate.hr_language,
        jd_requirements=needs.jd_requirements,
        stage_plan=planning.stage_plan,
        topics=[topic.public for topic in planning.topics],
        glossary=planning.glossary,
    )
    leaks = await _handle_leaks(
        plan, rubric, llm, settings=settings, embedder=embedder, tally=tally
    )
    check_rubric_matches_plan(leaks.plan, rubric)

    counts = _build_counts(needs, planning, rubric, leaks)
    meta = PlanningMeta(
        prompt_versions={key: PROMPT_VERSIONS[key] for key in PLANNING_PROMPT_KEYS},
        model_ids=dict(tally.model_ids),
        llm_calls=tally.calls,
        input_tokens=tally.input_tokens,
        output_tokens=tally.output_tokens,
        cached_input_tokens=tally.cached_input_tokens,
        counts=counts,
    )
    logger.info(
        "Lập kế hoạch xong: %s, llm_calls=%d",
        " ".join(f"{key}={value}" for key, value in counts.items()),
        tally.calls,
        extra={
            "session_id": session_id,
            "input_tokens": tally.input_tokens,
            "output_tokens": tally.output_tokens,
            "cached_tokens": tally.cached_input_tokens,
            "latency_ms": int((time.perf_counter() - started) * 1000),
        },
    )
    return PlanningResult(plan=leaks.plan, rubric=rubric, meta=meta)
