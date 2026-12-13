"""Unit tests cho lập chủ đề (T3) và ghép nối toàn luồng lập kế hoạch (T6)."""

import asyncio
import json
import logging
from collections.abc import Sequence
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from src.adapters.fake_embedding import FakeEmbeddingClient
from src.adapters.fake_llm import FakeLLM
from src.agent1_evaluator.bank_index import BankChunk, ChunkSource
from src.agent1_evaluator.leak_guard import find_leaks
from src.agent1_evaluator.needs import NeedsResult
from src.agent1_evaluator.planner import (
    BankSearcher,
    _seed_question,
    build_interview_plan,
    is_reusable,
    plan_topics,
    retrieve_candidates,
    to_candidate_view,
)
from src.agent1_evaluator.planning_schemas import (
    CandidateView,
    CoveragePatch,
    DraftKey,
    DraftTrap,
    Need,
    NeedsExtraction,
    PlanningDraft,
    PlanningResult,
    PublicTextRewrite,
    RewrittenText,
    SearchQuery,
    TopicDraft,
)
from src.agent1_evaluator.prompts import (
    EVALUATION_PROMPT_KEYS,
    PLANNING_PROMPT_KEYS,
    PROMPT_VERSIONS,
    build_coverage_patch_prompt,
    build_planning_prompt,
)
from src.agent1_evaluator.retriever import RetrievalHit, RetrievalRequest
from src.core.config import Settings
from src.core.errors import LLMOutputError, RubricIsolationError
from src.ports.llm import LLMUsage
from src.schemas.public import (
    REVIEWED_STATUS,
    CandidateInput,
    IsolatedInterviewSessionState,
    JdRequirement,
    ProbingPattern,
    ProbingPatternBank,
    ProbingTemplate,
    StageGoal,
    StagePlan,
    Topic,
)
from src.schemas.sealed import (
    AcademicPlannerEvaluatorState,
    ConceptQuestion,
    MustHaveKey,
    ProductThinkingRubric,
    RedFlag,
    TopicRubricDraft,
    check_rubric_matches_plan,
)

_REVIEWED_AT = datetime(2026, 11, 27, 8, 30, tzinfo=UTC)


class _FakeBankSearcher:
    """Retriever giả thỏa Protocol BankSearcher, trả hit dựng sẵn và đếm số lần gọi."""

    def __init__(
        self,
        hits_by_id: dict[str, list[RetrievalHit]] | None = None,
        *,
        is_empty: bool = False,
    ) -> None:
        self._hits_by_id = hits_by_id or {}
        self._is_empty = is_empty
        self.calls: list[list[RetrievalRequest]] = []

    @property
    def is_empty(self) -> bool:
        return self._is_empty

    def search_many(
        self, requests: Sequence[RetrievalRequest], *, top_k: int | None = None
    ) -> dict[str, list[RetrievalHit]]:
        del top_k
        self.calls.append(list(requests))
        return {req.request_id: list(self._hits_by_id.get(req.request_id, [])) for req in requests}


def _make_candidate(**overrides: object) -> CandidateInput:
    """Tạo CandidateInput giả với các câu bằng chứng rõ ràng cho toàn luồng Agent 1."""
    payload: dict[str, object] = {
        "jd_text": (
            "Tuyển thực tập sinh AI/ML: ZXQ-JD-MARKER nắm vững kiểm soát data leakage khi "
            "tiền xử lý dữ liệu, biết xây dựng pipeline RAG và xử lý mất cân bằng lớp."
        ),
        "skills": ["PyTorch", "RAG"],
        "cv_projects": [
            "ZXQ-PROJECT-MARKER em xây dựng hệ thống phân loại đánh giá khách hàng bằng PyTorch "
            "và pipeline RAG tìm kiếm tài liệu kỹ thuật.",
            "Dự án phân tích cảm xúc trên bình luận tiếng Việt.",
        ],
        "technical_language": "vi",
    }
    payload.update(overrides)
    return CandidateInput.model_validate(payload)


def _make_concept_hit(
    *,
    concept_id: str = "ml_leakage_01",
    topic: Topic = "ML_Fundamentals",
    question: str = "Làm sao tránh rò rỉ dữ liệu khi tiền xử lý tập huấn luyện?",
    reviewed: bool = True,
    with_truth: bool = True,
    cosine: float = 0.78,
    rrf_score: float = 0.032,
) -> RetrievalHit:
    """Tạo RetrievalHit loại concept_question mang chuỗi niêm phong dễ kiểm tra rò rỉ."""
    concept = ConceptQuestion(
        id=concept_id,
        topic=topic,
        difficulty_tier="fundamental",
        question=question,
        core_technical_truth="TRUTH-SEALED-ALPHA giải thích bản chất rò rỉ dữ liệu."
        if with_truth
        else None,
        must_have_keys=[
            MustHaveKey(key="KEY-SEALED-ALPHA khớp quy trình chuẩn.", points=10.0),
        ],
        red_flags=[
            RedFlag(trap="TRAP-SEALED-ALPHA là quan niệm sai.", penalty=2.5, critical=True),
        ],
        review_status=REVIEWED_STATUS if reviewed else "draft",
        reviewed_by="human_reviewer" if reviewed else None,
        reviewed_at=_REVIEWED_AT if reviewed else None,
    )
    chunk = BankChunk(
        chunk_id=f"cq:{concept_id}",
        kind="concept_question",
        embed_text=concept.question,
        bm25_text=concept.question,
        topic=concept.topic,
        difficulty_tier=concept.difficulty_tier,
        review_status=concept.review_status,
        source=ChunkSource(file="fake.pdf", source_slug="fake", pages=[1]),
        chapter_title=None,
        section_title=None,
        question=concept.question,
        body="BODY-SEALED-ALPHA nội dung giải thích trong kho.",
        concept=concept,
    )
    return RetrievalHit(
        chunk=chunk,
        rrf_score=rrf_score,
        cosine=cosine,
        dense_rank=1,
        bm25_rank=1,
        bm25_score=2.1,
        query_indices=(0,),
    )


def _make_note_hit(
    *,
    chunk_id: str = "note_01",
    kind: str = "note_qa",
    cosine: float = 0.72,
    rrf_score: float = 0.028,
) -> RetrievalHit:
    """Tạo RetrievalHit loại note_qa hoặc note_section mang body niêm phong."""
    chunk = BankChunk(
        chunk_id=chunk_id,
        kind=kind,  # type: ignore[arg-type]
        embed_text="Cơ chế tìm kiếm hybrid trong RAG",
        bm25_text="Cơ chế tìm kiếm hybrid trong RAG",
        topic="GenAI_RAG_Agents",
        difficulty_tier=None,
        review_status=None,
        source=ChunkSource(file="fake_notes.pdf", source_slug="fake_notes", pages=[3]),
        chapter_title="Kiến trúc RAG",
        section_title="Hybrid Retrieval",
        question="Khi nào nên kết hợp BM25 và embedding?" if kind == "note_qa" else None,
        body="BODY-SEALED-ALPHA chi tiết bài giảng nội bộ.",
        concept=None,
    )
    return RetrievalHit(
        chunk=chunk,
        rrf_score=rrf_score,
        cosine=cosine,
        dense_rank=2,
        bm25_rank=1,
        bm25_score=1.8,
        query_indices=(0,),
    )


def _make_probing_patterns() -> ProbingPatternBank:
    """Tạo kho khuôn hỏi xoáy công khai giả phục vụ truyền vào prompt planning."""
    return ProbingPatternBank(
        patterns=[
            ProbingPattern(
                id="leakage_split",
                category="data_leakage",
                intent="Kiểm tra thứ tự chia tập dữ liệu và bước chuẩn hóa đặc trưng",
                templates=[
                    ProbingTemplate(
                        lang="vi",
                        text="Bạn thực hiện bước chuẩn hóa trước hay sau khi chia tập?",
                    ),
                    ProbingTemplate(
                        lang="en",
                        text="Did you apply feature scaling before or after splitting?",
                    ),
                ],
            )
        ]
    )


def _make_needs_result() -> NeedsResult:
    """Tạo NeedsResult giả gồm R1, R2, R3, P1, S1."""
    needs = [
        Need(
            id="R1",
            source="jd",
            summary="Kiểm soát data leakage khi tiền xử lý",
            evidence="kiểm soát data leakage khi tiền xử lý dữ liệu",
            topic="ML_Fundamentals",
            tier="fundamental",
            importance="must",
            queries=[
                SearchQuery(text="data leakage preprocessing", lang="en"),
                SearchQuery(text="tránh rò rỉ dữ liệu", lang="vi"),
            ],
        ),
        Need(
            id="R2",
            source="jd",
            summary="Xây dựng pipeline RAG tìm kiếm tài liệu",
            evidence="biết xây dựng pipeline RAG",
            topic="GenAI_RAG_Agents",
            tier="advanced",
            importance="must",
            queries=[
                SearchQuery(text="RAG retrieval pipeline", lang="en"),
                SearchQuery(text="thiết kế hệ thống RAG", lang="vi"),
            ],
        ),
        Need(
            id="R3",
            source="jd",
            summary="Xử lý mất cân bằng lớp trong phân loại",
            evidence="xử lý mất cân bằng lớp",
            topic="ML_Fundamentals",
            tier="fundamental",
            importance="nice",
            queries=[
                SearchQuery(text="class imbalance handling", lang="en"),
                SearchQuery(text="xử lý mất cân bằng nhãn", lang="vi"),
            ],
        ),
        Need(
            id="P1",
            source="project",
            summary="Thiết kế mô hình phân loại đánh giá khách hàng",
            evidence="phân loại đánh giá khách hàng bằng PyTorch",
            topic="DL_PyTorch",
            tier="fundamental",
            importance="must",
            queries=[
                SearchQuery(text="PyTorch text classification", lang="en"),
                SearchQuery(text="phân loại văn bản bằng PyTorch", lang="vi"),
            ],
        ),
        Need(
            id="S1",
            source="skill",
            summary="Thực hành debug và tối ưu bằng PyTorch",
            evidence="PyTorch",
            topic="DL_PyTorch",
            tier="fundamental",
            importance="must",
            queries=[
                SearchQuery(text="PyTorch training debug", lang="en"),
                SearchQuery(text="gỡ lỗi huấn luyện PyTorch", lang="vi"),
            ],
        ),
    ]
    jd_reqs = [
        JdRequirement(
            id=n.id,
            summary=n.summary,
            evidence=n.evidence,
            topic=n.topic,
            difficulty_tier=n.tier,
            importance=n.importance,
            evidenced_in_profile=(n.id == "R2"),
        )
        for n in needs
        if n.source == "jd"
    ]
    return NeedsResult(
        needs=needs,
        jd_requirements=jd_reqs,
        dropped_unsupported=0,
        merged_duplicates=0,
        dropped_over_cap=0,
        model_id="fake-llm-v1",
        usage=LLMUsage(input_tokens=100, output_tokens=80),
    )


def _valid_stage_goals(*, include_scenario_seed: bool = True) -> list[StageGoal]:
    """Tạo đủ 6 StageGoal chuẩn cho PlanningDraft."""
    return [
        StageGoal(
            stage="intro_project",
            objective="Giới thiệu bản thân và dự án bằng tiếng Anh",
            seed_question="Could you introduce yourself and explain your main AI project?",
        ),
        StageGoal(
            stage="project_deep_dive",
            objective="Đào sâu thiết kế dữ liệu và mô hình trong dự án",
            seed_question=None,
        ),
        StageGoal(
            stage="skills",
            objective="Kiểm tra kỹ năng kỹ thuật ứng viên đã khai báo",
            seed_question="Bạn thường dùng cơ chế nào của PyTorch để theo dõi gradient?",
        ),
        StageGoal(
            stage="technical",
            objective="Kiểm tra kiến thức nền tảng và chuyên sâu theo JD",
            seed_question=None,
        ),
        StageGoal(
            stage="jd_gap",
            objective="Hỏi bổ sung các yêu cầu JD còn thiếu ở bước trước",
            seed_question=None,
        ),
        StageGoal(
            stage="scenario",
            objective="Giải quyết tình huống thực tế khi triển khai mô hình",
            seed_question=(
                "Nếu dữ liệu thực tế có phân bố khác tập huấn luyện thì bạn xử lý sao?"
                if include_scenario_seed
                else None
            ),
        ),
    ]


def _valid_planning_draft(
    *,
    reuse_question_id: str | None = None,
    cover_r3: bool = True,
    extra_topics: list[TopicDraft] | None = None,
) -> PlanningDraft:
    """Tạo PlanningDraft hợp lệ gồm các chủ đề cho project_deep_dive, skills, technical,
    scenario.
    """
    r_ids_tech = ["R1", "R2", "R3"] if cover_r3 else ["R1", "R2"]
    topics = [
        TopicDraft(
            need_ids=["P1", "R2"],
            name="Thiết kế pipeline dự án phân loại",
            stage="project_deep_dive",
            difficulty_tier="fundamental",
            reuse_question_id=None,
            seed_question="Bạn đã chia dữ liệu và kiểm thử pipeline trong dự án như thế nào?",
            probe_hints=["Đào sâu cách chia tập dữ liệu"],
        ),
        TopicDraft(
            need_ids=["S1"],
            name="Thực hành PyTorch và gỡ lỗi huấn luyện",
            stage="skills",
            difficulty_tier="fundamental",
            reuse_question_id=None,
            seed_question=None,
            probe_hints=["Hỏi cách theo dõi loss và kiểm tra quá khớp"],
        ),
        TopicDraft(
            need_ids=r_ids_tech,
            name="Kiểm soát chất lượng dữ liệu và RAG",
            stage="technical",
            difficulty_tier="fundamental",
            reuse_question_id=reuse_question_id,
            seed_question="Làm sao tránh rò rỉ dữ liệu khi tiền xử lý tập huấn luyện?",
            probe_hints=["Kiểm tra hiểu biết về thứ tự xử lý dữ liệu"],
        ),
        TopicDraft(
            need_ids=[],
            name="Xử lý sự cố dữ liệu thực tế",
            stage="scenario",
            difficulty_tier="advanced",
            reuse_question_id=None,
            seed_question=None,
            probe_hints=["Đổi ràng buộc sang dữ liệu nhiễu và tài nguyên hạn chế"],
        ),
    ]
    if extra_topics:
        topics.extend(extra_topics)
    return PlanningDraft(
        stage_goals=_valid_stage_goals(),
        projects=["Hệ thống phân loại đánh giá khách hàng"],
        inferred_skills=["PyTorch", "RAG"],
        glossary=["PyTorch", "RAG"],
        topics=topics,
    )


def _clean_rubric_draft(label: str = "chủ đề") -> TopicRubricDraft:
    """Tạo TopicRubricDraft sạch không trùng từ với các câu seed/hint công khai."""
    return TopicRubricDraft.model_validate(
        {
            "core_technical_truth": (
                f"Nguyên tắc chuẩn mực dành riêng cho {label} giúp đánh giá đúng năng lực."
            ),
            "common_misconceptions_traps": [
                {
                    "trap": f"Sai lầm kinh điển không nói rõ ở {label}",
                    "penalty": 2.0,
                    "critical": False,
                }
            ],
            "must_have_keys": [
                {"key": f"Khía cạnh chuyên môn thứ nhất của {label}", "points": 5.0},
                {"key": f"Khía cạnh chuyên môn thứ hai của {label}", "points": 5.0},
            ],
        }
    )


def _clean_product_thinking() -> ProductThinkingRubric:
    """Tạo tiêu chí Product Thinking sạch."""
    return ProductThinkingRubric(
        criteria=["Biết gắn quyết định thuật toán với trải nghiệm người dùng cuối."]
    )


def _build_extraction_for_e2e() -> NeedsExtraction:
    """Tạo NeedsExtraction khớp nguyên văn với _make_candidate() cho luồng T6."""
    needs_res = _make_needs_result()
    return NeedsExtraction(needs=needs_res.needs)


def test_topic_draft_rejects_intro_project_stage() -> None:
    """T1.4: TopicDraft từ chối stage='intro_project' vì giai đoạn giới thiệu không có chủ đề."""
    with pytest.raises(ValidationError):
        TopicDraft.model_validate(
            {
                "need_ids": ["P1"],
                "name": "Giới thiệu dự án cá nhân",
                "stage": "intro_project",
                "difficulty_tier": "fundamental",
            }
        )


def test_is_reusable_checks_kind_status_truth_and_cosine() -> None:
    """T3.1: is_reusable chỉ True khi concept reviewed, có truth và cosine >= min_cosine."""
    assert is_reusable(
        _make_concept_hit(reviewed=True, with_truth=True, cosine=0.6), min_cosine=0.5
    )
    assert is_reusable(
        _make_concept_hit(reviewed=True, with_truth=True, cosine=0.5), min_cosine=0.5
    )
    assert not is_reusable(
        _make_concept_hit(reviewed=True, with_truth=True, cosine=0.4), min_cosine=0.5
    )
    assert not is_reusable(
        _make_concept_hit(reviewed=False, with_truth=True, cosine=0.9), min_cosine=0.5
    )
    assert not is_reusable(
        _make_concept_hit(reviewed=True, with_truth=False, cosine=0.9), min_cosine=0.5
    )
    assert not is_reusable(_make_note_hit(kind="note_qa", cosine=0.95), min_cosine=0.5)


def test_to_candidate_view_strips_all_sealed_fields() -> None:
    """T3.2: to_candidate_view loại bỏ hoàn toàn key, trap, truth và body khỏi CandidateView."""
    concept_hit = _make_concept_hit(reviewed=True, with_truth=True, cosine=0.8)
    concept_view = to_candidate_view(concept_hit, min_cosine=0.5)

    assert isinstance(concept_view, CandidateView)
    assert concept_view.candidate_id == "ml_leakage_01"
    assert concept_view.reusable is True
    concept_json = concept_view.model_dump_json()
    for secret_marker in (
        "KEY-SEALED-ALPHA",
        "TRAP-SEALED-ALPHA",
        "TRUTH-SEALED-ALPHA",
        "BODY-SEALED-ALPHA",
    ):
        assert secret_marker not in concept_json

    note_hit = _make_note_hit(chunk_id="note_sec_1", kind="note_section", cosine=0.75)
    note_view = to_candidate_view(note_hit, min_cosine=0.5)
    assert note_view.candidate_id == "note_sec_1"
    assert note_view.reusable is False
    assert "BODY-SEALED-ALPHA" not in note_view.model_dump_json()


def test_empty_bank_skips_search_many_and_still_plans() -> None:
    """T3.3: Kho rỗng không gọi search_many, trả list rỗng và plan_topics vẫn chạy bình thường."""
    needs_res = _make_needs_result()
    searcher = _FakeBankSearcher(is_empty=True)
    assert isinstance(searcher, BankSearcher)

    hits = asyncio.run(retrieve_candidates(needs_res.needs, searcher))
    assert searcher.calls == []
    assert set(hits.keys()) == {need.id for need in needs_res.needs}
    assert all(val == [] for val in hits.values())

    llm = FakeLLM(structured_responses={PlanningDraft: [_valid_planning_draft()]})
    stage_plan, planned_topics, _ = asyncio.run(
        plan_topics(
            _make_candidate(),
            needs_res,
            hits,
            llm,
            settings=Settings(_env_file=None),
        )
    )
    assert isinstance(stage_plan, StagePlan)
    assert all(item.reuse_hit is None for item in planned_topics)


def test_retrieve_candidates_builds_one_request_per_need() -> None:
    """T3.4: retrieve_candidates tạo đúng một RetrievalRequest cho mỗi need với id và topic khớp."""
    needs_res = _make_needs_result()
    searcher = _FakeBankSearcher(is_empty=False)

    asyncio.run(retrieve_candidates(needs_res.needs, searcher))

    assert len(searcher.calls) == 1
    sent = searcher.calls[0]
    assert len(sent) == len(needs_res.needs)
    for req, need in zip(sent, needs_res.needs, strict=True):
        assert req.request_id == need.id
        assert req.topic == need.topic
        assert req.queries == [q.text for q in need.queries]


def test_plan_topics_happy_path_with_reusable_question() -> None:
    """T3.5: Chủ đề dùng câu reviewed hợp lệ giữ được reuse_hit và gán đúng T1..Tn, R*."""
    needs_res = _make_needs_result()
    concept_hit = _make_concept_hit(concept_id="ml_leakage_01", reviewed=True, cosine=0.8)
    hits = {need.id: ([] if need.id != "R1" else [concept_hit]) for need in needs_res.needs}
    draft = _valid_planning_draft(reuse_question_id="ml_leakage_01", cover_r3=True)
    llm = FakeLLM(structured_responses={PlanningDraft: [draft]})

    stage_plan, planned_topics, glossary = asyncio.run(
        plan_topics(
            _make_candidate(),
            needs_res,
            hits,
            llm,
            settings=Settings(_env_file=None, planner_reuse_min_cosine=0.5),
        )
    )

    assert isinstance(stage_plan, StagePlan)
    assert glossary == ["PyTorch", "RAG"]
    assert [item.public.topic_id for item in planned_topics] == [
        f"T{i}" for i in range(1, len(planned_topics) + 1)
    ]
    assert all(item.public.stage != "intro_project" for item in planned_topics)

    tech_topic = next(item for item in planned_topics if item.public.stage == "technical")
    assert tech_topic.reuse_hit is not None
    assert tech_topic.reuse_hit.chunk.concept is not None
    assert tech_topic.reuse_hit.chunk.concept.id == "ml_leakage_01"
    assert tech_topic.public.jd_requirement_ids == ["R1", "R2", "R3"]

    proj_topic = next(item for item in planned_topics if item.public.stage == "project_deep_dive")
    assert proj_topic.public.jd_requirement_ids == ["R2"]


def test_plan_topics_rejects_non_reusable_question_without_retry() -> None:
    """T3.6: reuse_question_id trỏ tới câu draft bị hạ về generated (reuse_hit=None), không
    retry.
    """
    candidate = _make_candidate()
    draft_concept = _make_concept_hit(concept_id="ml_draft_01", reviewed=False, cosine=0.9)
    hits_by_id = {"R1": [draft_concept]}
    draft = _valid_planning_draft(reuse_question_id="ml_draft_01", cover_r3=True)

    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [draft],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 5)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )
    result = asyncio.run(
        build_interview_plan(
            "sess-rej",
            candidate,
            llm=llm,
            retriever=_FakeBankSearcher(hits_by_id),
            settings=Settings(_env_file=None, planner_reuse_min_cosine=0.5),
        )
    )

    planning_calls = [call for call in llm.calls if call.output_type is PlanningDraft]
    assert len(planning_calls) == 1
    assert result.meta.counts["reuse_rejected"] == 1
    assert all(item.provenance == "generated" for item in result.rubric.topic_rubrics)


def test_plan_topics_retries_on_stage_budget_violation_with_feedback() -> None:
    """T3.7: Vi phạm ngân sách giai đoạn ở lần đầu kích hoạt thử lại kèm danh sách lỗi cho LLM."""
    needs_res = _make_needs_result()
    hits = {need.id: [] for need in needs_res.needs}
    extra_scenarios = [
        TopicDraft(
            need_ids=[],
            name="Tình huống vượt ngân sách 1",
            stage="scenario",
            difficulty_tier="advanced",
        ),
        TopicDraft(
            need_ids=[],
            name="Tình huống vượt ngân sách 2",
            stage="scenario",
            difficulty_tier="advanced",
        ),
    ]
    bad_draft = _valid_planning_draft(extra_topics=extra_scenarios)
    good_draft = _valid_planning_draft()
    llm = FakeLLM(structured_responses={PlanningDraft: [bad_draft, good_draft]})

    _, planned_topics, _ = asyncio.run(
        plan_topics(
            _make_candidate(),
            needs_res,
            hits,
            llm,
            settings=Settings(
                _env_file=None,
                stage_budget_scenario=1,
                planner_semantic_retries=1,
            ),
        )
    )

    assert len(llm.calls) == 2
    second_msgs = llm.calls[1].messages
    assert len(second_msgs) >= 3
    assert second_msgs[-2].role == "assistant"
    assert second_msgs[-1].role == "user"
    assert "scenario" in second_msgs[-1].content
    assert sum(1 for item in planned_topics if item.public.stage == "scenario") == 1


def test_plan_topics_raises_after_exhausting_semantic_retries() -> None:
    """T3.8: Hết lượt thử lại mà vẫn vi phạm ngân sách hoặc need_ids lạ thì raise LLMOutputError."""
    needs_res = _make_needs_result()
    hits = {need.id: [] for need in needs_res.needs}
    bad_budget = _valid_planning_draft(
        extra_topics=[
            TopicDraft(
                need_ids=[],
                name="Tình huống dư 1",
                stage="scenario",
                difficulty_tier="advanced",
            )
        ]
    )
    bad_need_ref = _valid_planning_draft(
        extra_topics=[
            TopicDraft(
                need_ids=["R99"],
                name="Chủ đề trỏ sai mã need",
                stage="jd_gap",
                difficulty_tier="fundamental",
            )
        ]
    )
    llm = FakeLLM(structured_responses={PlanningDraft: [bad_budget, bad_need_ref]})

    with pytest.raises(LLMOutputError):
        asyncio.run(
            plan_topics(
                _make_candidate(),
                needs_res,
                hits,
                llm,
                settings=Settings(
                    _env_file=None,
                    stage_budget_scenario=1,
                    planner_semantic_retries=1,
                ),
            )
        )


def test_plan_topics_retries_when_required_stage_seed_missing() -> None:
    """T3.9: Thiếu seed_question bắt buộc (ví dụ ở scenario) bị xem là vi phạm và kích hoạt
    retry.
    """
    needs_res = _make_needs_result()
    hits = {need.id: [] for need in needs_res.needs}
    missing_seed_draft = _valid_planning_draft()
    missing_seed_draft.stage_goals = _valid_stage_goals(include_scenario_seed=False)
    valid_draft = _valid_planning_draft()

    llm = FakeLLM(structured_responses={PlanningDraft: [missing_seed_draft, valid_draft]})

    stage_plan, _, _ = asyncio.run(
        plan_topics(
            _make_candidate(),
            needs_res,
            hits,
            llm,
            settings=Settings(_env_file=None, planner_semantic_retries=1),
        )
    )

    assert len(llm.calls) == 2
    assert stage_plan.goal_for("scenario").seed_question is not None


def test_plan_topics_patches_uncovered_jd_requirement_into_jd_gap() -> None:
    """T3.10: Yêu cầu JD còn thiếu được vá bằng CoveragePatch và luôn ép về stage='jd_gap'."""
    needs_res = _make_needs_result()
    concept_hit = _make_concept_hit(concept_id="ml_imbalance_01", reviewed=True, cosine=0.8)
    hits = {need.id: ([concept_hit] if need.id == "R3" else []) for need in needs_res.needs}

    draft = _valid_planning_draft(cover_r3=False)
    patch = CoveragePatch(
        topics=[
            TopicDraft(
                need_ids=["R3"],
                name="Bổ sung xử lý mất cân bằng lớp",
                stage="technical",
                difficulty_tier="fundamental",
                seed_question="Bạn xử lý dữ liệu mất cân bằng lớp như thế nào?",
                probe_hints=["Hỏi về chọn metric phù hợp khi lệch lớp"],
            )
        ]
    )
    llm = FakeLLM(
        structured_responses={
            PlanningDraft: [draft],
            CoveragePatch: [patch],
        }
    )

    _, planned_topics, _ = asyncio.run(
        plan_topics(
            _make_candidate(),
            needs_res,
            hits,
            llm,
            settings=Settings(_env_file=None),
        )
    )

    patch_calls = [call for call in llm.calls if call.output_type is CoveragePatch]
    assert len(patch_calls) == 1
    patch_prompt = patch_calls[0].system + "\n".join(m.content for m in patch_calls[0].messages)
    for sealed_marker in ("KEY-SEALED-ALPHA", "TRAP-SEALED-ALPHA", "TRUTH-SEALED-ALPHA"):
        assert sealed_marker not in patch_prompt

    covered = {rid for item in planned_topics for rid in item.public.jd_requirement_ids}
    assert "R3" in covered
    r3_topic = next(item for item in planned_topics if "R3" in item.public.jd_requirement_ids)
    assert r3_topic.public.stage == "jd_gap"


def test_plan_topics_forces_coverage_when_patch_empty() -> None:
    """T3.11: CoveragePatch rỗng -> gắn vào jd_gap ít mã nhất hoặc tự tạo chủ đề 'JD: ...'."""
    # Ca A: đã có 2 chủ đề jd_gap (T4 phủ 2 mã, T5 phủ 1 mã) -> gắn R3 vào chủ đề ít mã nhất.
    needs_base = _make_needs_result()
    extra_r4 = Need(
        id="R4",
        source="jd",
        summary="Hiểu đánh giá mô hình bằng cross-validation",
        evidence="tiền xử lý dữ liệu",
        topic="ML_Fundamentals",
        tier="fundamental",
        importance="must",
        queries=[SearchQuery(text="cross validation", lang="en")],
    )
    needs_four = NeedsResult(
        needs=[*needs_base.needs, extra_r4],
        jd_requirements=[
            *needs_base.jd_requirements,
            JdRequirement(
                id="R4",
                summary=extra_r4.summary,
                evidence=extra_r4.evidence,
                topic=extra_r4.topic,
                difficulty_tier=extra_r4.tier,
                importance=extra_r4.importance,
            ),
        ],
        dropped_unsupported=0,
        merged_duplicates=0,
        dropped_over_cap=0,
        model_id="fake-llm-v1",
        usage=LLMUsage(input_tokens=10, output_tokens=10),
    )
    hits_a = {need.id: [] for need in needs_four.needs}
    draft_a = _valid_planning_draft(
        cover_r3=False,
        extra_topics=[
            TopicDraft(
                need_ids=["R1", "R2"],
                name="Nhóm JD bổ sung nhiều mã",
                stage="jd_gap",
                difficulty_tier="fundamental",
            ),
            TopicDraft(
                need_ids=["R4"],
                name="Nhóm JD bổ sung ít mã",
                stage="jd_gap",
                difficulty_tier="fundamental",
            ),
        ],
    )
    llm_a = FakeLLM(
        structured_responses={
            PlanningDraft: [draft_a],
            CoveragePatch: [CoveragePatch(topics=[])],
        }
    )
    _, topics_a, _ = asyncio.run(
        plan_topics(
            _make_candidate(),
            needs_four,
            hits_a,
            llm_a,
            settings=Settings(_env_file=None, stage_budget_jd_gap=2),
        )
    )
    least_loaded = next(item for item in topics_a if item.public.name == "Nhóm JD bổ sung ít mã")
    assert "R3" in least_loaded.public.jd_requirement_ids

    # Ca B: không có chủ đề jd_gap nào -> tạo chủ đề "JD: <summary>"[:120], không seed/hint.
    llm_b = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [_valid_planning_draft(cover_r3=False)],
            CoveragePatch: [CoveragePatch(topics=[])],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 6)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )
    result_b = asyncio.run(
        build_interview_plan(
            "sess-forced",
            _make_candidate(),
            llm=llm_b,
            retriever=_FakeBankSearcher(is_empty=True),
            settings=Settings(_env_file=None),
        )
    )
    forced_topic = next(item for item in result_b.plan.topics if item.stage == "jd_gap")
    assert forced_topic.name.startswith("JD: ")
    assert len(forced_topic.name) <= 120
    assert "R3" in forced_topic.jd_requirement_ids
    assert forced_topic.seed_question is None
    assert forced_topic.probe_hints == []
    assert result_b.meta.counts["coverage_forced"] == 1


def test_plan_topics_dedupes_sorts_and_caps_example_hits() -> None:
    """T3.12: example_hits bỏ trùng chunk_id, xếp giảm dần, giới hạn số lượng và loại reuse_hit."""
    needs_res = _make_needs_result()
    reused = _make_concept_hit(concept_id="reused_01", reviewed=True, cosine=0.95, rrf_score=0.05)
    shared = _make_note_hit(chunk_id="note_shared", cosine=0.70, rrf_score=0.04)
    hit_tie_high = _make_note_hit(chunk_id="note_z", cosine=0.80, rrf_score=0.03)
    hit_tie_low_a = _make_note_hit(chunk_id="note_a", cosine=0.60, rrf_score=0.03)
    hit_tie_low_b = _make_note_hit(chunk_id="note_b", cosine=0.60, rrf_score=0.03)
    hit_extra = _make_note_hit(chunk_id="note_extra", cosine=0.50, rrf_score=0.01)

    hits = {
        "R1": [reused, shared, hit_tie_low_b],
        "R2": [shared, hit_tie_high, hit_tie_low_a],
        "R3": [shared, hit_extra],
        "P1": [],
        "S1": [],
    }
    draft = _valid_planning_draft(reuse_question_id="reused_01", cover_r3=True)
    llm = FakeLLM(structured_responses={PlanningDraft: [draft]})

    _, planned_topics, _ = asyncio.run(
        plan_topics(
            _make_candidate(),
            needs_res,
            hits,
            llm,
            settings=Settings(
                _env_file=None,
                planner_reuse_min_cosine=0.5,
                planner_examples_per_topic=3,
            ),
        )
    )

    tech_topic = next(item for item in planned_topics if item.public.stage == "technical")
    example_ids = [hit.chunk.chunk_id for hit in tech_topic.example_hits]
    assert "cq:reused_01" not in example_ids
    assert len(example_ids) == len(set(example_ids)) == 3
    assert example_ids == ["note_shared", "note_z", "note_a"]


def test_plan_topics_prompt_never_contains_sealed_bank_fields() -> None:
    """T3.13: Prompt planning dùng vai planner và không chứa key, trap, truth hay body."""
    needs_res = _make_needs_result()
    hits = {need.id: [_make_concept_hit(), _make_note_hit()] for need in needs_res.needs}
    llm = FakeLLM(structured_responses={PlanningDraft: [_valid_planning_draft()]})

    asyncio.run(
        plan_topics(
            _make_candidate(),
            needs_res,
            hits,
            llm,
            settings=Settings(_env_file=None),
            probing_patterns=_make_probing_patterns(),
        )
    )

    assert len(llm.calls) == 1
    call = llm.calls[0]
    assert call.role == "planner"
    prompt_blob = "\n".join([call.system, *(msg.content for msg in call.messages)])
    for marker in (
        "KEY-SEALED-ALPHA",
        "TRAP-SEALED-ALPHA",
        "TRUTH-SEALED-ALPHA",
        "BODY-SEALED-ALPHA",
    ):
        assert marker not in prompt_blob


def test_plan_topics_uses_inferred_skills_only_when_candidate_skills_empty() -> None:
    """T3.14: candidate.skills rỗng mới dùng inferred_skills; khác rỗng thì giữ nguyên của ứng
    viên.
    """
    needs_res = _make_needs_result()
    hits = {need.id: [] for need in needs_res.needs}

    draft_empty_skills = _valid_planning_draft()
    draft_empty_skills.inferred_skills = ["FastAPI", "Docker"]
    llm_empty = FakeLLM(structured_responses={PlanningDraft: [draft_empty_skills]})
    stage_plan_empty, _, _ = asyncio.run(
        plan_topics(
            _make_candidate(skills=[]),
            needs_res,
            hits,
            llm_empty,
            settings=Settings(_env_file=None),
        )
    )
    assert stage_plan_empty.skills == ["FastAPI", "Docker"]

    draft_with_skills = _valid_planning_draft()
    draft_with_skills.inferred_skills = ["FastAPI", "Docker"]
    llm_given = FakeLLM(structured_responses={PlanningDraft: [draft_with_skills]})
    stage_plan_given, _, _ = asyncio.run(
        plan_topics(
            _make_candidate(skills=["PyTorch", "SQL"]),
            needs_res,
            hits,
            llm_given,
            settings=Settings(_env_file=None),
        )
    )
    assert stage_plan_given.skills == ["PyTorch", "SQL"]


def test_plan_topics_drops_out_of_range_probe_hints() -> None:
    """T3.15: Hint quá dài (250 ký tự) hoặc quá ngắn (<5 ký tự) bị bỏ, hint hợp lệ giữ nguyên."""
    needs_res = _make_needs_result()
    hits = {need.id: [] for need in needs_res.needs}
    draft = _valid_planning_draft()
    draft.topics[0].probe_hints = [
        "Ngắn",
        "x" * 250,
        "Hỏi về lý do chọn kích thước batch và tốc độ học",
    ]
    llm = FakeLLM(structured_responses={PlanningDraft: [draft]})

    _, planned_topics, _ = asyncio.run(
        plan_topics(
            _make_candidate(),
            needs_res,
            hits,
            llm,
            settings=Settings(_env_file=None),
        )
    )

    assert planned_topics[0].public.probe_hints == [
        "Hỏi về lý do chọn kích thước batch và tốc độ học"
    ]


def test_build_interview_plan_end_to_end_happy_path() -> None:
    """T6.1: Luồng đầy đủ trả PlanningResult hợp lệ, không rò, đúng thứ tự lời gọi và thống kê."""
    candidate = _make_candidate()
    reused_hit = _make_concept_hit(concept_id="ml_leakage_01", reviewed=True, cosine=0.85)
    note_hit = _make_note_hit(chunk_id="note_rag_01", cosine=0.80)
    searcher = _FakeBankSearcher(
        {
            "R1": [reused_hit],
            "R2": [note_hit],
        }
    )
    draft = _valid_planning_draft(reuse_question_id="ml_leakage_01", cover_r3=True)
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [draft],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 4)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )
    settings = Settings(_env_file=None, planner_reuse_min_cosine=0.5)

    result = asyncio.run(
        build_interview_plan(
            "sess-e2e",
            candidate,
            llm=llm,
            retriever=searcher,
            settings=settings,
            embedder=FakeEmbeddingClient(),
            probing_patterns=_make_probing_patterns(),
        )
    )

    assert isinstance(result, PlanningResult)
    check_rubric_matches_plan(result.plan, result.rubric)
    assert result.plan.uncovered_jd_requirement_ids() == []
    assert (
        find_leaks(result.plan, result.rubric, settings=settings, embedder=FakeEmbeddingClient())
        == []
    )
    for item in result.rubric.topic_rubrics:
        assert abs(sum(k.points for k in item.must_have_keys) - 10.0) < 1e-6

    call_types = [call.output_type for call in llm.calls]
    assert call_types[0] is NeedsExtraction
    assert call_types[1] is PlanningDraft
    assert set(call_types[2:]) == {TopicRubricDraft, ProductThinkingRubric}
    assert call_types.count(TopicRubricDraft) == 3
    assert call_types.count(ProductThinkingRubric) == 1

    assert result.meta.prompt_versions == {k: PROMPT_VERSIONS[k] for k in PLANNING_PROMPT_KEYS}
    assert result.meta.llm_calls == len(llm.calls)
    assert result.meta.counts["rubrics_reviewed"] == 1
    assert result.meta.counts["rubrics_generated"] == 3
    assert result.meta.counts["leaks_found"] == 0


def test_build_interview_plan_empty_bank_generates_all_rubrics() -> None:
    """T6.2: Khi kho rỗng, toàn bộ rubric đều có provenance='generated' và rubrics_reviewed == 0."""
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [_valid_planning_draft()],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 5)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )

    result = asyncio.run(
        build_interview_plan(
            "sess-empty",
            _make_candidate(),
            llm=llm,
            retriever=_FakeBankSearcher(is_empty=True),
            settings=Settings(_env_file=None),
        )
    )

    assert result.meta.counts["rubrics_reviewed"] == 0
    assert result.meta.counts["rubrics_generated"] == len(result.rubric.topic_rubrics)
    assert all(item.provenance == "generated" for item in result.rubric.topic_rubrics)


def test_build_interview_plan_rewrites_leaked_hint_without_exposing_rubric() -> None:
    """T6.3: Hint rò được viết lại sạch qua PublicTextRewrite mà prompt không thấy nội dung kín."""
    draft = _valid_planning_draft()
    draft.topics[0].probe_hints = ["Hỏi xem ứng viên có fit scaler trên tập train trước không"]

    leaked_rubric = TopicRubricDraft(
        core_technical_truth="Sự thật kỹ thuật riêng của bước tiền xử lý dữ liệu chuẩn.",
        common_misconceptions_traps=[
            DraftTrap(trap="Bẫy riêng: tính thống kê trên cả tập kiểm thử", penalty=2.0),
        ],
        must_have_keys=[
            DraftKey(key="Fit scaler trên tập train trước khi áp dụng", points=5.0),
            DraftKey(key="Đánh giá mô hình bằng tập kiểm thử độc lập", points=5.0),
        ],
    )
    rewrite = PublicTextRewrite(
        items=[
            RewrittenText(
                location="topics[T1].probe_hints[0]",
                text="Đào sâu cách xử lý đặc trưng giữa các tập dữ liệu",
            )
        ]
    )
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [draft],
            TopicRubricDraft: [
                leaked_rubric,
                _clean_rubric_draft("T2"),
                _clean_rubric_draft("T3"),
                _clean_rubric_draft("T4"),
            ],
            ProductThinkingRubric: [_clean_product_thinking()],
            PublicTextRewrite: [rewrite],
        }
    )
    settings = Settings(_env_file=None, leak_rewrite_attempts=1)

    result = asyncio.run(
        build_interview_plan(
            "sess-rewrite-ok",
            _make_candidate(),
            llm=llm,
            retriever=_FakeBankSearcher(is_empty=True),
            settings=settings,
        )
    )

    assert result.plan.topics[0].probe_hints == [
        "Đào sâu cách xử lý đặc trưng giữa các tập dữ liệu"
    ]
    assert result.meta.counts["leaks_rewritten"] == 1
    assert find_leaks(result.plan, result.rubric, settings=settings) == []

    rewrite_calls = [call for call in llm.calls if call.output_type is PublicTextRewrite]
    assert len(rewrite_calls) == 1
    assert rewrite_calls[0].role == "planner"
    rw_prompt = rewrite_calls[0].system + "\n".join(m.content for m in rewrite_calls[0].messages)
    assert "Bẫy riêng: tính thống kê trên cả tập kiểm thử" not in rw_prompt
    assert "Sự thật kỹ thuật riêng của bước tiền xử lý dữ liệu chuẩn." not in rw_prompt
    assert "Đánh giá mô hình bằng tập kiểm thử độc lập" not in rw_prompt


def test_build_interview_plan_drops_hint_when_rewrite_still_leaks() -> None:
    """T6.4: Hint vẫn rò sau khi hết lượt viết lại thì bị bỏ và tăng public_items_dropped."""
    draft = _valid_planning_draft()
    draft.topics[0].probe_hints = ["Hỏi xem ứng viên có fit scaler trên tập train trước không"]

    leaked_rubric = TopicRubricDraft(
        core_technical_truth="Sự thật kỹ thuật riêng của bước tiền xử lý dữ liệu chuẩn.",
        common_misconceptions_traps=[],
        must_have_keys=[
            DraftKey(key="Fit scaler trên tập train trước khi áp dụng", points=10.0),
        ],
    )
    bad_rewrite = PublicTextRewrite(
        items=[
            RewrittenText(
                location="topics[T1].probe_hints[0]",
                text="Gợi ý vẫn nhắc fit scaler trên tập train trước",
            )
        ]
    )
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [draft],
            TopicRubricDraft: [
                leaked_rubric,
                _clean_rubric_draft("T2"),
                _clean_rubric_draft("T3"),
                _clean_rubric_draft("T4"),
            ],
            ProductThinkingRubric: [_clean_product_thinking()],
            PublicTextRewrite: [bad_rewrite],
        }
    )
    settings = Settings(_env_file=None, leak_rewrite_attempts=1)

    result = asyncio.run(
        build_interview_plan(
            "sess-drop-hint",
            _make_candidate(),
            llm=llm,
            retriever=_FakeBankSearcher(is_empty=True),
            settings=settings,
        )
    )

    assert result.plan.topics[0].probe_hints == []
    assert result.meta.counts["public_items_dropped"] == 1
    assert find_leaks(result.plan, result.rubric, settings=settings) == []


def test_build_interview_plan_raises_on_persistent_stage_plan_seed_leak() -> None:
    """T6.5: Rò dai dẳng ở seed của stage_plan hoặc tên chủ đề phải raise RubricIsolationError."""
    draft = _valid_planning_draft()
    draft.stage_goals = [
        goal
        if goal.stage != "skills"
        else StageGoal(
            stage="skills",
            objective=goal.objective,
            seed_question="Bạn có fit scaler trên tập train trước khi kiểm thử không?",
        )
        for goal in draft.stage_goals
    ]
    leaked_rubric = TopicRubricDraft(
        core_technical_truth="Nguyên tắc xử lý dữ liệu chuẩn cho bước kỹ năng.",
        common_misconceptions_traps=[],
        must_have_keys=[DraftKey(key="Fit scaler trên tập train trước", points=10.0)],
    )
    bad_rewrite = PublicTextRewrite(
        items=[
            RewrittenText(
                location="stage_plan[skills].seed_question",
                text="Lần viết lại vẫn chứa fit scaler trên tập train trước?",
            )
        ]
    )
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [draft],
            TopicRubricDraft: [
                leaked_rubric,
                _clean_rubric_draft("T2"),
                _clean_rubric_draft("T3"),
                _clean_rubric_draft("T4"),
            ],
            ProductThinkingRubric: [_clean_product_thinking()],
            PublicTextRewrite: [bad_rewrite],
        }
    )

    with pytest.raises(RubricIsolationError):
        asyncio.run(
            build_interview_plan(
                "sess-stage-leak",
                _make_candidate(),
                llm=llm,
                retriever=_FakeBankSearcher(is_empty=True),
                settings=Settings(_env_file=None, leak_rewrite_attempts=1),
            )
        )


def test_build_interview_plan_clears_persistent_topic_seed_and_glossary_leak() -> None:
    """T6.6: Seed của chủ đề và mục glossary rò dai dẳng bị xóa sạch và vẫn trả plan hợp lệ."""
    draft = _valid_planning_draft()
    draft.topics[0].seed_question = "Bạn có biết dùng F1-score cho bài toán lệch lớp không?"
    draft.glossary = ["PyTorch", "Dùng F1-score"]

    leaked_rubric = TopicRubricDraft(
        core_technical_truth="Thước đo hiệu năng phù hợp cho dữ liệu phân phối lệch.",
        common_misconceptions_traps=[],
        must_have_keys=[DraftKey(key="Dùng F1-score", points=10.0)],
    )
    bad_rewrite = PublicTextRewrite(
        items=[
            RewrittenText(
                location="topics[T1].seed_question",
                text="Bạn có dùng F1-score không?",
            ),
            RewrittenText(
                location="glossary[1]",
                text="Dùng F1-score",
            ),
        ]
    )
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [draft],
            TopicRubricDraft: [
                leaked_rubric,
                _clean_rubric_draft("T2"),
                _clean_rubric_draft("T3"),
                _clean_rubric_draft("T4"),
            ],
            ProductThinkingRubric: [_clean_product_thinking()],
            PublicTextRewrite: [bad_rewrite],
        }
    )
    settings = Settings(_env_file=None, leak_rewrite_attempts=1)

    result = asyncio.run(
        build_interview_plan(
            "sess-clear-seed",
            _make_candidate(),
            llm=llm,
            retriever=_FakeBankSearcher(is_empty=True),
            settings=settings,
        )
    )

    assert result.plan.topics[0].seed_question is None
    assert "Dùng F1-score" not in result.plan.glossary
    assert result.plan.glossary == ["PyTorch"]
    assert find_leaks(result.plan, result.rubric, settings=settings) == []


def test_build_interview_plan_skips_rewrite_when_attempts_zero() -> None:
    """T6.7: Với leak_rewrite_attempts=0, hint rò bị bỏ ngay và không gọi PublicTextRewrite."""
    draft = _valid_planning_draft()
    draft.topics[0].probe_hints = ["Hỏi xem ứng viên có dùng F1-score không"]

    leaked_rubric = TopicRubricDraft(
        core_technical_truth="Thước đo hiệu năng phù hợp cho dữ liệu phân phối lệch.",
        common_misconceptions_traps=[],
        must_have_keys=[DraftKey(key="Dùng F1-score", points=10.0)],
    )
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [draft],
            TopicRubricDraft: [
                leaked_rubric,
                _clean_rubric_draft("T2"),
                _clean_rubric_draft("T3"),
                _clean_rubric_draft("T4"),
            ],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )
    settings = Settings(_env_file=None, leak_rewrite_attempts=0)

    result = asyncio.run(
        build_interview_plan(
            "sess-no-rewrite",
            _make_candidate(),
            llm=llm,
            retriever=_FakeBankSearcher(is_empty=True),
            settings=settings,
        )
    )

    assert result.plan.topics[0].probe_hints == []
    assert result.meta.counts["public_items_dropped"] == 1
    assert not any(call.output_type is PublicTextRewrite for call in llm.calls)


def test_build_interview_plan_compatible_with_isolated_session_state() -> None:
    """T6.8: Đầu ra PublicInterviewPlan và SealedRubric lắp được ngay vào hai state cô lập."""
    candidate = _make_candidate()
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [_valid_planning_draft()],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 5)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )

    result = asyncio.run(
        build_interview_plan(
            "s1",
            candidate,
            llm=llm,
            retriever=_FakeBankSearcher(is_empty=True),
            settings=Settings(_env_file=None),
        )
    )

    assert result.rubric.session_id == "s1"
    agent2_state = IsolatedInterviewSessionState.from_plan("s1", result.plan)
    assert agent2_state.session_id == "s1"
    assert len(agent2_state.topic_progress) == len(result.plan.topics)

    agent1_state = AcademicPlannerEvaluatorState(
        session_id="s1",
        candidate=candidate,
        plan=result.plan,
        rubric=result.rubric,
    )
    assert agent1_state.session_id == "s1"


def test_build_interview_plan_logs_no_sensitive_markers(caplog: pytest.LogCaptureFixture) -> None:
    """T6.9: Log toàn luồng build_interview_plan không chứa dấu vết JD, dự án CV hay rubric."""
    candidate = _make_candidate()
    draft = _valid_planning_draft()
    draft.topics[0].probe_hints = ["HINT-MARKER-ALPHA kiểm tra cách đánh giá"]
    rubric_marked = TopicRubricDraft(
        core_technical_truth="TRUTH-MARKER-ALPHA nguyên lý kỹ thuật cốt lõi.",
        common_misconceptions_traps=[DraftTrap(trap="TRAP-MARKER-ALPHA bẫy", penalty=2.0)],
        must_have_keys=[DraftKey(key="KEY-MARKER-ALPHA ý chính", points=10.0)],
    )
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [draft],
            TopicRubricDraft: [
                rubric_marked,
                _clean_rubric_draft("T2"),
                _clean_rubric_draft("T3"),
                _clean_rubric_draft("T4"),
            ],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )

    with caplog.at_level(logging.DEBUG):
        asyncio.run(
            build_interview_plan(
                "sess-log-clean",
                candidate,
                llm=llm,
                retriever=_FakeBankSearcher(is_empty=True),
                settings=Settings(_env_file=None),
            )
        )

    log_dump = caplog.text + "\n" + "\n".join(record.getMessage() for record in caplog.records)
    for marker in (
        "ZXQ-JD-MARKER",
        "ZXQ-PROJECT-MARKER",
        "KEY-MARKER-ALPHA",
        "TRAP-MARKER-ALPHA",
        "TRUTH-MARKER-ALPHA",
        "HINT-MARKER-ALPHA",
    ):
        assert marker not in log_dump


def test_build_interview_plan_serialized_plan_contains_no_sealed_fields() -> None:
    """T6.10: JSON serialize của PublicInterviewPlan không chứa tên trường rubric niêm phong."""
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [_valid_planning_draft()],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 5)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )

    result = asyncio.run(
        build_interview_plan(
            "sess-json-safe",
            _make_candidate(),
            llm=llm,
            retriever=_FakeBankSearcher(is_empty=True),
            settings=Settings(_env_file=None),
        )
    )

    serialized = json.dumps(result.plan.model_dump(mode="json"), ensure_ascii=False)
    for forbidden_field in (
        "must_have_keys",
        "common_misconceptions_traps",
        "core_technical_truth",
        "red_flags",
        "criteria",
    ):
        assert forbidden_field not in serialized


def test_build_interview_plan_prompt_versions_contains_only_planning_keys() -> None:
    """PlanningMeta.prompt_versions chỉ giữ đúng 6 khóa lập kế hoạch, không chứa khóa Pha 3."""
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [_valid_planning_draft()],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 5)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )

    result = asyncio.run(
        build_interview_plan(
            "sess-prompt-keys",
            _make_candidate(),
            llm=llm,
            retriever=_FakeBankSearcher(is_empty=True),
            settings=Settings(_env_file=None),
        )
    )

    expected_planning_keys = {
        "needs",
        "planning",
        "coverage_patch",
        "rubric",
        "product_thinking",
        "public_rewrite",
    }
    assert set(result.meta.prompt_versions) == expected_planning_keys
    assert len(result.meta.prompt_versions) == 6
    assert set(result.meta.prompt_versions).isdisjoint(set(EVALUATION_PROMPT_KEYS))
    for key in expected_planning_keys:
        assert result.meta.prompt_versions[key] == PROMPT_VERSIONS[key]


def test_reuse_rejects_off_topic_reviewed_question_and_keeps_llm_seed() -> None:
    """T5b.a: reuse_question_id trỏ câu reviewed khác topic -> từ chối và giữ seed LLM."""
    off_topic_q = "Cơ chế autograd của PyTorch xây dựng đồ thị tính toán ra sao?"
    off_topic_hit = _make_concept_hit(
        concept_id="dl_autograd_01",
        topic="DL_PyTorch",
        question=off_topic_q,
        reviewed=True,
        cosine=0.88,
    )
    llm_seed = "Bạn kiểm soát chất lượng dữ liệu huấn luyện và đánh giá pipeline thế nào?"
    draft = _valid_planning_draft(reuse_question_id="dl_autograd_01", cover_r3=True)
    draft.topics[2].seed_question = llm_seed

    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [draft],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 5)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )
    settings = Settings(_env_file=None, planner_reuse_min_cosine=0.5)
    result = asyncio.run(
        build_interview_plan(
            "sess-t5b-off",
            _make_candidate(),
            llm=llm,
            retriever=_FakeBankSearcher({"R1": [off_topic_hit]}),
            settings=settings,
        )
    )

    assert result.meta.counts["reuse_rejected"] == 1
    assert result.meta.counts["rubrics_reviewed"] == 0
    assert all(item.provenance == "generated" for item in result.rubric.topic_rubrics)
    tech_topic = next(t for t in result.plan.topics if t.stage == "technical")
    assert tech_topic.seed_question == llm_seed
    assert tech_topic.seed_question != off_topic_q

    # Hit khác topic vẫn được giữ trong example_hits làm ngữ cảnh cho bước sinh rubric.
    needs_res = _make_needs_result()
    hits = {need.id: ([off_topic_hit] if need.id == "R1" else []) for need in needs_res.needs}
    _, planned_topics, _ = asyncio.run(
        plan_topics(
            _make_candidate(),
            needs_res,
            hits,
            FakeLLM(structured_responses={PlanningDraft: [draft]}),
            settings=settings,
        )
    )
    tech_planned = next(item for item in planned_topics if item.public.stage == "technical")
    assert tech_planned.reuse_hit is None
    assert any(h.chunk.chunk_id == "cq:dl_autograd_01" for h in tech_planned.example_hits)


def test_reuse_accepts_same_topic_reviewed_question() -> None:
    """T5b.b: câu reviewed cùng topic được dùng lại rubric, seed giữ câu LLM đã ngữ cảnh hóa."""
    bank_q = "Vì sao cần tách riêng tập kiểm thử trước bước tiền xử lý đặc trưng?"
    same_topic_hit = _make_concept_hit(
        concept_id="ml_split_01",
        topic="ML_Fundamentals",
        question=bank_q,
        reviewed=True,
        cosine=0.88,
    )
    draft = _valid_planning_draft(reuse_question_id="ml_split_01", cover_r3=True)
    draft.topics[2].seed_question = "Câu hỏi dự phòng do LLM tự viết cho chủ đề kỹ thuật?"

    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [draft],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 4)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )
    result = asyncio.run(
        build_interview_plan(
            "sess-t5b-same",
            _make_candidate(),
            llm=llm,
            retriever=_FakeBankSearcher({"R1": [same_topic_hit]}),
            settings=Settings(_env_file=None, planner_reuse_min_cosine=0.5),
        )
    )

    assert result.meta.counts["reuse_rejected"] == 0
    assert result.meta.counts["rubrics_reviewed"] == 1
    tech_topic = next(t for t in result.plan.topics if t.stage == "technical")
    assert tech_topic.seed_question == draft.topics[2].seed_question
    assert tech_topic.seed_question != bank_q
    tech_rubric = result.rubric.rubric_for(tech_topic.topic_id)
    assert tech_rubric.provenance == "reviewed"
    assert tech_rubric.source_question_id == "ml_split_01"


def test_reuse_allows_any_topic_when_need_topic_is_other() -> None:
    """T5b.c: nhu cầu không gắn topic cụ thể ('Other') giữ hành vi dùng lại cũ."""
    extraction = _build_extraction_for_e2e()
    extraction = NeedsExtraction(
        needs=[
            need.model_copy(update={"topic": "Other"}) if need.id == "R1" else need
            for need in extraction.needs
        ]
    )
    bank_q = "Cơ chế autograd của PyTorch lưu đồ thị tính toán như thế nào?"
    any_topic_hit = _make_concept_hit(
        concept_id="dl_autograd_01",
        topic="DL_PyTorch",
        question=bank_q,
        reviewed=True,
        cosine=0.88,
    )
    draft = PlanningDraft(
        stage_goals=_valid_stage_goals(),
        projects=["Hệ thống phân loại đánh giá khách hàng"],
        inferred_skills=["PyTorch", "RAG"],
        glossary=["PyTorch", "RAG"],
        topics=[
            TopicDraft(
                need_ids=["P1", "R2"],
                name="Thiết kế pipeline dự án phân loại",
                stage="project_deep_dive",
                difficulty_tier="fundamental",
                seed_question=("Bạn đã chia dữ liệu và kiểm thử pipeline trong dự án như thế nào?"),
                probe_hints=["Đào sâu cách chia tập dữ liệu"],
            ),
            TopicDraft(
                need_ids=["S1"],
                name="Thực hành PyTorch và gỡ lỗi huấn luyện",
                stage="skills",
                difficulty_tier="fundamental",
                probe_hints=["Hỏi cách theo dõi loss và kiểm tra quá khớp"],
            ),
            TopicDraft(
                need_ids=["R1"],
                name="Chủ đề kỹ thuật theo nhu cầu chung",
                stage="technical",
                difficulty_tier="fundamental",
                reuse_question_id="dl_autograd_01",
                seed_question="Câu seed do LLM viết cho nhu cầu chung không gắn topic?",
                probe_hints=["Kiểm tra nắm vững cơ chế cốt lõi"],
            ),
            TopicDraft(
                need_ids=["R2", "R3"],
                name="Đánh giá RAG và xử lý lệch lớp",
                stage="technical",
                difficulty_tier="advanced",
                seed_question="Bạn đánh giá pipeline RAG và xử lý mất cân bằng lớp ra sao?",
                probe_hints=["Hỏi về chỉ số truy hồi và hàm loss"],
            ),
            TopicDraft(
                need_ids=[],
                name="Xử lý sự cố dữ liệu thực tế",
                stage="scenario",
                difficulty_tier="advanced",
                probe_hints=["Đổi ràng buộc sang dữ liệu nhiễu và tài nguyên hạn chế"],
            ),
        ],
    )
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [extraction],
            PlanningDraft: [draft],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 5)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )
    result = asyncio.run(
        build_interview_plan(
            "sess-t5b-other",
            _make_candidate(),
            llm=llm,
            retriever=_FakeBankSearcher({"R1": [any_topic_hit]}),
            settings=Settings(_env_file=None, planner_reuse_min_cosine=0.5),
        )
    )

    assert result.meta.counts["reuse_rejected"] == 0
    assert result.meta.counts["rubrics_reviewed"] == 1
    r1_topic = next(t for t in result.plan.topics if t.jd_requirement_ids == ["R1"])
    assert r1_topic.seed_question == "Câu seed do LLM viết cho nhu cầu chung không gắn topic?"
    assert r1_topic.seed_question != bank_q
    r1_rubric = result.rubric.rubric_for(r1_topic.topic_id)
    assert r1_rubric.provenance == "reviewed"
    assert r1_rubric.source_question_id == "dl_autograd_01"


def test_reuse_rejects_hit_from_r1_with_topic_of_r2_in_merged_topic() -> None:
    """B1.1: chủ đề gộp R1(ML) + R2(RAG), hit của R1 mang topic RAG phải bị từ chối."""
    rag_hit = _make_concept_hit(
        concept_id="rag_hybrid_01",
        topic="GenAI_RAG_Agents",
        question="Khi nào nên dùng hybrid search trong hệ thống RAG?",
        reviewed=True,
        cosine=0.88,
    )
    llm_seed = "Bạn trình bày cách kiểm tra độ chính xác của mô hình và pipeline RAG?"
    draft = PlanningDraft(
        stage_goals=_valid_stage_goals(),
        projects=["Hệ thống phân loại đánh giá khách hàng"],
        inferred_skills=["PyTorch", "RAG"],
        glossary=["PyTorch", "RAG"],
        topics=[
            TopicDraft(
                need_ids=["P1", "R2"],
                name="Thiết kế pipeline dự án phân loại",
                stage="project_deep_dive",
                difficulty_tier="fundamental",
                seed_question="Bạn đã chia dữ liệu và kiểm thử pipeline trong dự án như thế nào?",
                probe_hints=["Đào sâu cách chia tập dữ liệu"],
            ),
            TopicDraft(
                need_ids=["S1"],
                name="Thực hành PyTorch và gỡ lỗi huấn luyện",
                stage="skills",
                difficulty_tier="fundamental",
                probe_hints=["Hỏi cách theo dõi loss và kiểm tra quá khớp"],
            ),
            TopicDraft(
                need_ids=["R1", "R2"],
                name="Kiểm soát chất lượng dữ liệu và pipeline RAG",
                stage="technical",
                difficulty_tier="fundamental",
                reuse_question_id="rag_hybrid_01",
                seed_question=llm_seed,
                probe_hints=["Kiểm tra cách xử lý dữ liệu và đánh giá truy xuất"],
            ),
            TopicDraft(
                need_ids=["R3"],
                name="Xử lý mất cân bằng lớp trong phân loại",
                stage="technical",
                difficulty_tier="fundamental",
                seed_question="Bạn xử lý dữ liệu mất cân bằng lớp bằng kỹ thuật nào?",
                probe_hints=["Hỏi về chọn hàm mất mát và thước đo"],
            ),
            TopicDraft(
                need_ids=[],
                name="Xử lý sự cố dữ liệu thực tế",
                stage="scenario",
                difficulty_tier="advanced",
                probe_hints=["Đổi ràng buộc sang dữ liệu nhiễu và tài nguyên hạn chế"],
            ),
        ],
    )
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [draft],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 6)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )

    result = asyncio.run(
        build_interview_plan(
            "sess-b1-cross",
            _make_candidate(),
            llm=llm,
            retriever=_FakeBankSearcher({"R1": [rag_hit]}),
            settings=Settings(_env_file=None, planner_reuse_min_cosine=0.5),
        )
    )

    assert result.meta.counts["reuse_rejected"] == 1
    assert result.meta.counts["rubrics_reviewed"] == 0
    assert all(item.provenance == "generated" for item in result.rubric.topic_rubrics)
    merged_topic = next(t for t in result.plan.topics if t.jd_requirement_ids == ["R1", "R2"])
    assert merged_topic.seed_question == llm_seed
    assert merged_topic.seed_question != rag_hit.chunk.question


def test_reuse_allows_hit_from_other_need_when_merged_with_typed_need() -> None:
    """B1.2: chủ đề gộp R1(ML) + R4(Other), hit của R4 mang topic PyTorch vẫn cho dùng lại."""
    base = _build_extraction_for_e2e()
    extra_r4 = Need(
        id="R4",
        source="jd",
        summary="Tư duy tối ưu hóa hiệu năng huấn luyện mô hình",
        evidence="Tuyển thực tập sinh AI/ML",
        topic="Other",
        tier="fundamental",
        importance="nice",
        queries=[SearchQuery(text="training optimization", lang="en")],
    )
    jd_needs = [n for n in base.needs if n.source == "jd"]
    other_needs = [n for n in base.needs if n.source != "jd"]
    extraction = NeedsExtraction(needs=[*jd_needs, extra_r4, *other_needs])

    bank_q = "Cơ chế autograd của PyTorch lưu đồ thị tính toán như thế nào?"
    dl_hit = _make_concept_hit(
        concept_id="dl_autograd_01",
        topic="DL_PyTorch",
        question=bank_q,
        reviewed=True,
        cosine=0.88,
    )
    draft = PlanningDraft(
        stage_goals=_valid_stage_goals(),
        projects=["Hệ thống phân loại đánh giá khách hàng"],
        inferred_skills=["PyTorch", "RAG"],
        glossary=["PyTorch", "RAG"],
        topics=[
            TopicDraft(
                need_ids=["P1", "R2"],
                name="Thiết kế pipeline dự án phân loại",
                stage="project_deep_dive",
                difficulty_tier="fundamental",
                seed_question="Bạn đã chia dữ liệu và kiểm thử pipeline trong dự án như thế nào?",
                probe_hints=["Đào sâu cách chia tập dữ liệu"],
            ),
            TopicDraft(
                need_ids=["S1"],
                name="Thực hành PyTorch và gỡ lỗi huấn luyện",
                stage="skills",
                difficulty_tier="fundamental",
                probe_hints=["Hỏi cách theo dõi loss và kiểm tra quá khớp"],
            ),
            TopicDraft(
                need_ids=["R1", "R4"],
                name="Nền tảng xử lý dữ liệu và tối ưu huấn luyện",
                stage="technical",
                difficulty_tier="fundamental",
                reuse_question_id="dl_autograd_01",
                seed_question="Câu seed dự phòng do LLM viết cho chủ đề gộp R1 và R4?",
                probe_hints=["Kiểm tra nắm vững cơ chế cốt lõi"],
            ),
            TopicDraft(
                need_ids=["R2", "R3"],
                name="Đánh giá RAG và xử lý mất cân bằng lớp",
                stage="technical",
                difficulty_tier="advanced",
                seed_question="Bạn đánh giá pipeline RAG và xử lý mất cân bằng lớp ra sao?",
                probe_hints=["Hỏi về chỉ số truy hồi và hàm loss"],
            ),
            TopicDraft(
                need_ids=[],
                name="Xử lý sự cố dữ liệu thực tế",
                stage="scenario",
                difficulty_tier="advanced",
                probe_hints=["Đổi ràng buộc sang dữ liệu nhiễu và tài nguyên hạn chế"],
            ),
        ],
    )
    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [extraction],
            PlanningDraft: [draft],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 5)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )

    result = asyncio.run(
        build_interview_plan(
            "sess-b1-other-merge",
            _make_candidate(),
            llm=llm,
            retriever=_FakeBankSearcher({"R4": [dl_hit]}),
            settings=Settings(_env_file=None, planner_reuse_min_cosine=0.5),
        )
    )

    assert result.meta.counts["reuse_rejected"] == 0
    assert result.meta.counts["rubrics_reviewed"] == 1
    merged_topic = next(t for t in result.plan.topics if t.jd_requirement_ids == ["R1", "R4"])
    assert merged_topic.seed_question == "Câu seed dự phòng do LLM viết cho chủ đề gộp R1 và R4?"
    assert merged_topic.seed_question != bank_q
    merged_rubric = result.rubric.rubric_for(merged_topic.topic_id)
    assert merged_rubric.provenance == "reviewed"
    assert merged_rubric.source_question_id == "dl_autograd_01"


def test_is_reusable_and_candidate_view_respect_need_topic() -> None:
    """B2: is_reusable và to_candidate_view đặt reusable=False khi lệch topic của need."""
    hit = _make_concept_hit(
        concept_id="dl_autograd_01",
        topic="DL_PyTorch",
        reviewed=True,
        with_truth=True,
        cosine=0.85,
    )

    assert is_reusable(hit, min_cosine=0.5)
    assert is_reusable(hit, min_cosine=0.5, need_topic=None)
    assert is_reusable(hit, min_cosine=0.5, need_topic="Other")
    assert is_reusable(hit, min_cosine=0.5, need_topic="DL_PyTorch")
    assert not is_reusable(hit, min_cosine=0.5, need_topic="ML_Fundamentals")

    assert to_candidate_view(hit, min_cosine=0.5).reusable is True
    assert to_candidate_view(hit, min_cosine=0.5, need_topic=None).reusable is True
    assert to_candidate_view(hit, min_cosine=0.5, need_topic="Other").reusable is True
    assert to_candidate_view(hit, min_cosine=0.5, need_topic="DL_PyTorch").reusable is True

    off_view = to_candidate_view(hit, min_cosine=0.5, need_topic="ML_Fundamentals")
    assert off_view.reusable is False
    off_json = off_view.model_dump_json()
    for secret_marker in (
        "KEY-SEALED-ALPHA",
        "TRAP-SEALED-ALPHA",
        "TRUTH-SEALED-ALPHA",
        "BODY-SEALED-ALPHA",
    ):
        assert secret_marker not in off_json


def test_plan_topics_prompt_marks_off_topic_hit_non_reusable_and_keeps_other_need_reusable() -> (
    None
):
    """B2: prompt planning ghi reusable=false cho hit lệch topic và giữ nguyên cho need Other."""
    base = _make_needs_result()
    needs = [
        need.model_copy(update={"topic": "Other"}) if need.id == "R3" else need
        for need in base.needs
    ]
    needs_res = NeedsResult(
        needs=needs,
        jd_requirements=base.jd_requirements,
        dropped_unsupported=base.dropped_unsupported,
        merged_duplicates=base.merged_duplicates,
        dropped_over_cap=base.dropped_over_cap,
        model_id=base.model_id,
        usage=base.usage,
    )
    ml_same = _make_concept_hit(
        concept_id="ml_same_01",
        topic="ML_Fundamentals",
        reviewed=True,
        cosine=0.88,
    )
    dl_off = _make_concept_hit(
        concept_id="dl_off_01",
        topic="DL_PyTorch",
        reviewed=True,
        cosine=0.88,
    )
    dl_other = _make_concept_hit(
        concept_id="dl_other_01",
        topic="DL_PyTorch",
        reviewed=True,
        cosine=0.88,
    )
    hits = {need.id: [] for need in needs_res.needs}
    hits["R1"] = [ml_same, dl_off]
    hits["R3"] = [dl_other]

    llm = FakeLLM(structured_responses={PlanningDraft: [_valid_planning_draft()]})
    asyncio.run(
        plan_topics(
            _make_candidate(),
            needs_res,
            hits,
            llm,
            settings=Settings(_env_file=None, planner_reuse_min_cosine=0.5),
        )
    )

    assert len(llm.calls) == 1
    prompt_body = "\n".join(msg.content for msg in llm.calls[0].messages)
    lines = prompt_body.splitlines()
    same_line = next(line for line in lines if "[ml_same_01]" in line)
    off_line = next(line for line in lines if "[dl_off_01]" in line)
    other_line = next(line for line in lines if "[dl_other_01]" in line)

    assert "reusable=true" in same_line
    assert "reusable=false" in off_line
    assert "reusable=true" in other_line
    for secret_marker in (
        "KEY-SEALED-ALPHA",
        "TRAP-SEALED-ALPHA",
        "TRUTH-SEALED-ALPHA",
        "BODY-SEALED-ALPHA",
    ):
        assert secret_marker not in prompt_body


def test_planning_prompts_ask_for_contextual_seed_questions() -> None:
    """Prompt planning và coverage_patch yêu cầu seed một ý, gắn bối cảnh, giữ cấm lộ đáp án."""
    assert PROMPT_VERSIONS["planning"] == "planning-v3"
    assert PROMPT_VERSIONS["coverage_patch"] == "coverage_patch-v2"

    planning_system, _ = build_planning_prompt(_make_candidate(), [], {}, {}, [], "vi", "en")
    assert "đúng MỘT ý" in planning_system
    assert "neo câu hỏi vào một dự án cụ thể" in planning_system
    assert "đúng bản chất kỹ thuật cốt lõi" in planning_system
    assert "`seed_question` không được chứa đáp án" in planning_system

    patch_system, _ = build_coverage_patch_prompt([], [], {}, 1, "vi")
    assert "sách giáo khoa" in patch_system
    assert "không để lộ đáp án" in patch_system


def test_reuse_english_session_uses_llm_seed_instead_of_vietnamese_bank_question() -> None:
    """B4: phiên technical_language='en' dùng lại rubric kho tiếng Việt nhưng seed lấy câu LLM."""
    bank_q_vi = "Vì sao cần tách riêng tập kiểm thử trước bước tiền xử lý đặc trưng?"
    same_topic_hit = _make_concept_hit(
        concept_id="ml_split_01",
        topic="ML_Fundamentals",
        question=bank_q_vi,
        reviewed=True,
        cosine=0.88,
    )
    llm_seed_en = "How do you prevent data leakage during preprocessing in a training pipeline?"
    draft = _valid_planning_draft(reuse_question_id="ml_split_01", cover_r3=True)
    draft.topics[2].seed_question = llm_seed_en

    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [draft],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 4)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )
    result = asyncio.run(
        build_interview_plan(
            "sess-b4-en",
            _make_candidate(technical_language="en"),
            llm=llm,
            retriever=_FakeBankSearcher({"R1": [same_topic_hit]}),
            settings=Settings(_env_file=None, planner_reuse_min_cosine=0.5),
        )
    )

    assert result.meta.counts["reuse_rejected"] == 0
    assert result.meta.counts["rubrics_reviewed"] == 1
    tech_topic = next(t for t in result.plan.topics if t.stage == "technical")
    assert tech_topic.seed_question == llm_seed_en
    assert tech_topic.seed_question != bank_q_vi
    tech_rubric = result.rubric.rubric_for(tech_topic.topic_id)
    assert tech_rubric.provenance == "reviewed"
    assert tech_rubric.source_question_id == "ml_split_01"
    plan_json = result.plan.model_dump_json()
    for secret_marker in (
        "KEY-SEALED-ALPHA",
        "TRAP-SEALED-ALPHA",
        "TRUTH-SEALED-ALPHA",
        "BODY-SEALED-ALPHA",
    ):
        assert secret_marker not in plan_json


def test_reuse_vietnamese_session_falls_back_to_bank_question_without_llm_seed() -> None:
    """B4: LLM không viết seed thì phiên tiếng Việt mới lấy nguyên văn câu kho làm seed."""
    bank_q_vi = "Vì sao cần tách riêng tập kiểm thử trước bước tiền xử lý đặc trưng?"
    same_topic_hit = _make_concept_hit(
        concept_id="ml_split_01",
        topic="ML_Fundamentals",
        question=bank_q_vi,
        reviewed=True,
        cosine=0.88,
    )
    draft = _valid_planning_draft(reuse_question_id="ml_split_01", cover_r3=True)
    draft.topics[2].seed_question = None

    llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [draft],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 4)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )
    result = asyncio.run(
        build_interview_plan(
            "sess-b4-vi",
            _make_candidate(technical_language="vi"),
            llm=llm,
            retriever=_FakeBankSearcher({"R1": [same_topic_hit]}),
            settings=Settings(_env_file=None, planner_reuse_min_cosine=0.5),
        )
    )

    assert result.meta.counts["reuse_rejected"] == 0
    assert result.meta.counts["rubrics_reviewed"] == 1
    tech_topic = next(t for t in result.plan.topics if t.stage == "technical")
    assert tech_topic.seed_question == bank_q_vi
    tech_rubric = result.rubric.rubric_for(tech_topic.topic_id)
    assert tech_rubric.provenance == "reviewed"
    assert tech_rubric.source_question_id == "ml_split_01"


def test_seed_question_respects_stage_language_for_scenario_and_technical() -> None:
    """_seed_question ưu tiên seed LLM; thiếu hoặc quá ngắn mới lấy câu kho ở giai đoạn 'vi'."""
    bank_q = "Khi mô hình ngoài thực tế bị trôi phân phối dữ liệu thì bạn xử lý ra sao?"
    llm_seed = "How would you handle data drift after deploying a model?"
    reuse_hit = _make_concept_hit(
        concept_id="scen_drift_01",
        question=bank_q,
        reviewed=True,
        cosine=0.9,
    )
    draft_scen = TopicDraft(
        need_ids=["R3"],
        name="Xử lý sự cố dữ liệu thực tế",
        stage="scenario",
        difficulty_tier="advanced",
        reuse_question_id="scen_drift_01",
        seed_question=llm_seed,
    )
    draft_tech = TopicDraft(
        need_ids=["R1"],
        name="Kiểm soát rò rỉ dữ liệu",
        stage="technical",
        difficulty_tier="fundamental",
        reuse_question_id="scen_drift_01",
        seed_question=llm_seed,
    )

    for draft in (draft_scen, draft_tech):
        for technical, hr in (("vi", "en"), ("en", "vi")):
            assert _seed_question(draft, reuse_hit, technical, hr) == llm_seed
            assert _seed_question(draft, None, technical, hr) == llm_seed

    # Seed LLM thiếu, hoặc chỉ dài nhờ khoảng trắng: lấy câu kho khi giai đoạn hỏi bằng tiếng Việt.
    for weak_seed in (None, "Drift?" + " " * 10):
        scen = draft_scen.model_copy(update={"seed_question": weak_seed})
        tech = draft_tech.model_copy(update={"seed_question": weak_seed})
        assert _seed_question(scen, reuse_hit, "en", "vi") == bank_q
        assert _seed_question(tech, reuse_hit, "vi", "en") == bank_q
        assert _seed_question(scen, reuse_hit, "vi", "en") == weak_seed
        assert _seed_question(tech, reuse_hit, "en", "vi") == weak_seed


def test_build_interview_plan_scenario_reuse_follows_hr_language_and_prompt_mentions_both() -> None:
    """Scenario dùng lại rubric kho, giữ seed LLM theo hr_language, prompt nêu cả hai ngôn ngữ."""
    bank_q_vi = "Khi mô hình ngoài thực tế bị trôi phân phối dữ liệu thì bạn xử lý ra sao?"
    llm_seed_en = "How would you detect and mitigate data drift in production?"
    llm_seed_vi = "Dịch vụ phân loại đánh giá của bạn chạy kém dần thì bạn kiểm tra gì trước?"
    same_topic_hit = _make_concept_hit(
        concept_id="ml_drift_01",
        topic="ML_Fundamentals",
        question=bank_q_vi,
        reviewed=True,
        cosine=0.88,
    )

    def _build_draft(scenario_seed: str) -> PlanningDraft:
        return PlanningDraft(
            stage_goals=_valid_stage_goals(),
            projects=["Hệ thống phân loại đánh giá khách hàng"],
            inferred_skills=["PyTorch", "RAG"],
            glossary=["PyTorch", "RAG"],
            topics=[
                TopicDraft(
                    need_ids=["P1", "R2"],
                    name="Thiết kế pipeline dự án phân loại",
                    stage="project_deep_dive",
                    difficulty_tier="fundamental",
                    seed_question="Bạn đã chia dữ liệu và kiểm thử pipeline trong dự án ra sao?",
                    probe_hints=["Đào sâu cách chia tập dữ liệu"],
                ),
                TopicDraft(
                    need_ids=["S1"],
                    name="Thực hành PyTorch và gỡ lỗi huấn luyện",
                    stage="skills",
                    difficulty_tier="fundamental",
                    probe_hints=["Hỏi cách theo dõi loss và kiểm tra quá khớp"],
                ),
                TopicDraft(
                    need_ids=["R1", "R2"],
                    name="Kiểm soát chất lượng dữ liệu và RAG",
                    stage="technical",
                    difficulty_tier="fundamental",
                    seed_question="Làm sao tránh rò rỉ dữ liệu khi tiền xử lý tập huấn luyện?",
                    probe_hints=["Kiểm tra hiểu biết về thứ tự xử lý dữ liệu"],
                ),
                TopicDraft(
                    need_ids=["R3"],
                    name="Xử lý sự cố dữ liệu thực tế",
                    stage="scenario",
                    difficulty_tier="advanced",
                    reuse_question_id="ml_drift_01",
                    seed_question=scenario_seed,
                    probe_hints=["Đổi ràng buộc sang dữ liệu nhiễu và tài nguyên hạn chế"],
                ),
            ],
        )

    llm_en_hr = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [_build_draft(llm_seed_en)],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 4)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )
    res_en_hr = asyncio.run(
        build_interview_plan(
            "sess-scen-hr-en",
            _make_candidate(technical_language="vi", hr_language="en"),
            llm=llm_en_hr,
            retriever=_FakeBankSearcher({"R3": [same_topic_hit]}),
            settings=Settings(_env_file=None, planner_reuse_min_cosine=0.5),
        )
    )
    assert res_en_hr.plan.technical_language == "vi"
    assert res_en_hr.plan.hr_language == "en"
    scen_en = next(t for t in res_en_hr.plan.topics if t.stage == "scenario")
    assert scen_en.seed_question == llm_seed_en
    assert scen_en.seed_question != bank_q_vi
    assert res_en_hr.rubric.rubric_for(scen_en.topic_id).provenance == "reviewed"
    assert res_en_hr.rubric.rubric_for(scen_en.topic_id).source_question_id == "ml_drift_01"

    plan_call_en = next(c for c in llm_en_hr.calls if c.output_type is PlanningDraft)
    prompt_en = "\n".join([plan_call_en.system, *(m.content for m in plan_call_en.messages)])
    assert "Ngôn ngữ phần HR (giai đoạn intro_project và scenario): tiếng Anh." in prompt_en
    assert (
        "Ngôn ngữ kỹ thuật (giai đoạn project_deep_dive, skills, technical, jd_gap): tiếng Việt."
        in prompt_en
    )
    for secret_marker in (
        "KEY-SEALED-ALPHA",
        "TRAP-SEALED-ALPHA",
        "TRUTH-SEALED-ALPHA",
        "BODY-SEALED-ALPHA",
    ):
        assert secret_marker not in prompt_en

    llm_vi_hr = FakeLLM(
        structured_responses={
            NeedsExtraction: [_build_extraction_for_e2e()],
            PlanningDraft: [_build_draft(llm_seed_vi)],
            TopicRubricDraft: [_clean_rubric_draft(f"T{i}") for i in range(1, 4)],
            ProductThinkingRubric: [_clean_product_thinking()],
        }
    )
    res_vi_hr = asyncio.run(
        build_interview_plan(
            "sess-scen-hr-vi",
            _make_candidate(technical_language="en", hr_language="vi"),
            llm=llm_vi_hr,
            retriever=_FakeBankSearcher({"R3": [same_topic_hit]}),
            settings=Settings(_env_file=None, planner_reuse_min_cosine=0.5),
        )
    )
    assert res_vi_hr.plan.technical_language == "en"
    assert res_vi_hr.plan.hr_language == "vi"
    scen_vi = next(t for t in res_vi_hr.plan.topics if t.stage == "scenario")
    assert scen_vi.seed_question == llm_seed_vi
    assert scen_vi.seed_question != bank_q_vi
    assert res_vi_hr.rubric.rubric_for(scen_vi.topic_id).provenance == "reviewed"

    plan_call_vi = next(c for c in llm_vi_hr.calls if c.output_type is PlanningDraft)
    prompt_vi = "\n".join([plan_call_vi.system, *(m.content for m in plan_call_vi.messages)])
    assert "Ngôn ngữ phần HR (giai đoạn intro_project và scenario): tiếng Việt." in prompt_vi
    assert (
        "Ngôn ngữ kỹ thuật (giai đoạn project_deep_dive, skills, technical, jd_gap): tiếng Anh."
        in prompt_vi
    )
