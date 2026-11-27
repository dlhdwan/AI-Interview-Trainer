"""Unit tests cho chuẩn hóa điểm và sinh rubric niêm phong (`rubric_builder.py`)."""

import asyncio
import math
import random
from collections.abc import Sequence
from datetime import UTC, datetime

import pytest
from pydantic import BaseModel

from src.adapters.fake_llm import FakeLLM
from src.agent1_evaluator.bank_index import BankChunk, ChunkSource
from src.agent1_evaluator.planner import PlannedTopic
from src.agent1_evaluator.retriever import RetrievalHit
from src.agent1_evaluator.rubric_builder import (
    build_sealed_rubric,
    normalize_key_points,
    round_penalty,
    rubric_from_concept,
    rubric_from_draft,
)
from src.core.config import Settings
from src.core.errors import ExternalProviderError, LLMOutputError
from src.ports.llm import LLMMessage, LLMRole, LLMStructuredResult, LLMTextResult
from src.schemas.public import REVIEWED_STATUS, CandidateInput, Stage, TopicPublic
from src.schemas.sealed import (
    ConceptQuestion,
    DraftKey,
    DraftTrap,
    MustHaveKey,
    ProductThinkingRubric,
    RedFlag,
    SealedRubric,
    TopicRubricDraft,
)

_REVIEWED_TIME = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)


class _ConcurrencyTrackingLLM:
    """Bọc FakeLLM để đo số lời gọi generate_structured chạy đồng thời tối đa."""

    def __init__(self, inner: FakeLLM) -> None:
        self._inner = inner
        self.active = 0
        self.peak = 0

    @property
    def provider(self) -> str:
        return self._inner.provider

    async def generate_text(
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        max_output_tokens: int | None = None,
    ) -> LLMTextResult:
        return await self._inner.generate_text(
            role=role,
            system=system,
            messages=messages,
            max_output_tokens=max_output_tokens,
        )

    async def generate_structured[T: BaseModel](
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        output_type: type[T],
        max_output_tokens: int | None = None,
    ) -> LLMStructuredResult[T]:
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(0)
            return await self._inner.generate_structured(
                role=role,
                system=system,
                messages=messages,
                output_type=output_type,
                max_output_tokens=max_output_tokens,
            )
        finally:
            self.active -= 1


def _make_candidate() -> CandidateInput:
    """Tạo CandidateInput giả phục vụ build_sealed_rubric."""
    return CandidateInput(
        jd_text=(
            "Tuyển thực tập sinh AI/ML có nền tảng về học máy, xử lý mất cân bằng lớp và RAG."
        ),
        project_pitch=(
            "Em xây dựng pipeline phân loại đánh giá sản phẩm dùng PyTorch và tối ưu F1-score."
        ),
        skills=["PyTorch", "scikit-learn"],
        technical_language="vi",
    )


def _make_concept_hit(concept: ConceptQuestion) -> RetrievalHit:
    """Đóng gói ConceptQuestion thành RetrievalHit giả."""
    chunk = BankChunk(
        chunk_id=f"cq:{concept.id}",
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
        body="Nội dung giải thích chi tiết trong kho câu hỏi.",
        concept=concept,
    )
    return RetrievalHit(
        chunk=chunk,
        rrf_score=0.032,
        cosine=0.88,
        dense_rank=1,
        bm25_rank=1,
        bm25_score=2.5,
        query_indices=(0,),
    )


def _make_planned_topic(
    topic_id: str,
    *,
    stage: Stage = "technical",
    reuse_hit: RetrievalHit | None = None,
    example_hits: tuple[RetrievalHit, ...] = (),
) -> PlannedTopic:
    """Tạo PlannedTopic giả cho test sinh rubric."""
    public = TopicPublic(
        topic_id=topic_id,
        name=f"Chủ đề kỹ thuật {topic_id}",
        stage=stage,
        difficulty_tier="fundamental" if stage == "technical" else None,
        jd_requirement_ids=["R1"],
        seed_question=f"Bạn hãy giải thích nguyên lý cốt lõi của chủ đề {topic_id}?",
        probe_hints=["Đào sâu cách xử lý dữ liệu và chọn chỉ số đánh giá."],
    )
    return PlannedTopic(
        public=public,
        need_ids=("R1",),
        reuse_hit=reuse_hit,
        example_hits=example_hits,
    )


def _make_rubric_draft(label: str = "chủ đề") -> TopicRubricDraft:
    """Tạo TopicRubricDraft giả hợp lệ với tổng điểm chưa chuẩn hóa."""
    return TopicRubricDraft(
        core_technical_truth=f"Sự thật kỹ thuật cốt lõi dành cho {label} trong hệ thống.",
        common_misconceptions_traps=[
            DraftTrap(trap=f"Ngộ nhận thường gặp ở {label}.", penalty=1.25, critical=False),
            DraftTrap(trap=f"Lỗi nghiêm trọng ở {label}.", penalty=10.0, critical=True),
        ],
        must_have_keys=[
            DraftKey(key=f"Ý bắt buộc thứ nhất của {label}.", points=3.5),
            DraftKey(key=f"Ý bắt buộc thứ hai của {label}.", points=3.0),
            DraftKey(key=f"Ý bắt buộc thứ ba của {label}.", points=3.0),
        ],
    )


def _is_half_step(value: float) -> bool:
    """Kiểm tra số thực là bội của 0.5."""
    return math.isclose(value * 2.0, round(value * 2.0), abs_tol=1e-9)


def test_normalize_key_points_specific_cases_and_errors() -> None:
    """Kiểm tra các ca biên chuẩn hóa điểm key về 10.0 theo bước 0.5 và báo lỗi đầu vào sai."""
    assert normalize_key_points([3, 3, 3]) == [3.5, 3.5, 3.0]
    assert normalize_key_points([9.5]) == [10.0]
    assert normalize_key_points([1, 100]) == [0.5, 9.5]
    assert normalize_key_points([2, 2, 2, 2, 2]) == [2.0, 2.0, 2.0, 2.0, 2.0]

    eight_small = normalize_key_points([0.1] * 8)
    assert len(eight_small) == 8
    assert math.isclose(sum(eight_small), 10.0, abs_tol=1e-9)
    assert all(val >= 0.5 and _is_half_step(val) for val in eight_small)

    # Khi đặt sàn 0.5 cho 8 key làm tổng ban đầu vượt 10.0, trừ dần từ phần tử lớn nhất.
    skewed = normalize_key_points([1, 1, 1, 1, 1, 1, 1, 100])
    assert skewed == [0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 6.5]

    for bad in ([], [0, 5], [-1.0, 4.0]):
        with pytest.raises(ValueError):
            normalize_key_points(bad)


def test_normalize_key_points_random_property_50_cases() -> None:
    """Với 50 bộ số dương ngẫu nhiên (1..8 phần tử), tổng luôn là 10.0 và mỗi phần tử bội 0.5."""
    rng = random.Random(20261128)
    for _ in range(50):
        count = rng.randint(1, 8)
        raw = [rng.uniform(0.05, 50.0) for _ in range(count)]
        normalized = normalize_key_points(raw)

        assert len(normalized) == count
        assert math.isclose(sum(normalized), 10.0, abs_tol=1e-9)
        assert all(val >= 0.5 and _is_half_step(val) for val in normalized)


def test_round_penalty_half_up_and_clamp() -> None:
    """round_penalty làm tròn half-up về bội 0.5 và kẹp trong đoạn [0.5, 10.0]."""
    assert round_penalty(0.2) == 0.5
    assert round_penalty(-2.0) == 0.5
    assert round_penalty(1.25) == 1.5
    assert round_penalty(1.24) == 1.0
    assert round_penalty(2.75) == 3.0
    assert round_penalty(12.0) == 10.0


def test_rubric_from_concept_preserves_reviewed_content_and_rejects_missing_truth() -> None:
    """rubric_from_concept giữ nguyên câu chữ đã duyệt, gán mã K*/M* và từ chối thiếu truth."""
    concept = ConceptQuestion(
        id="ml_leakage_01",
        topic="ML_Fundamentals",
        difficulty_tier="fundamental",
        question="Data leakage là gì và khắc phục như thế nào?",
        core_technical_truth="Thông tin từ tập kiểm thử rò rỉ vào quá trình huấn luyện mô hình.",
        must_have_keys=[
            MustHaveKey(key="Ý thứ nhất giữ nguyên văn câu chữ.", points=4.0),
            MustHaveKey(key="Ý thứ hai giữ nguyên văn câu chữ.", points=3.5),
            MustHaveKey(key="Ý thứ ba giữ nguyên văn câu chữ.", points=2.5),
        ],
        red_flags=[
            RedFlag(
                trap="Fit scaler trên toàn bộ dataset trước khi chia.", penalty=3.0, critical=True
            ),
            RedFlag(trap="Bỏ qua kiểm tra trùng lặp dữ liệu.", penalty=1.0, critical=False),
        ],
        review_status=REVIEWED_STATUS,
        reviewed_by="human_reviewer",
        reviewed_at=_REVIEWED_TIME,
    )

    rubric = rubric_from_concept("T1", concept)

    assert rubric.topic_id == "T1"
    assert rubric.provenance == "reviewed"
    assert rubric.source_question_id == "ml_leakage_01"
    assert rubric.core_technical_truth == concept.core_technical_truth
    assert [item.key_id for item in rubric.must_have_keys] == ["K1", "K2", "K3"]
    assert [item.key for item in rubric.must_have_keys] == [k.key for k in concept.must_have_keys]
    assert [item.points for item in rubric.must_have_keys] == [4.0, 3.5, 2.5]
    assert [item.trap_id for item in rubric.common_misconceptions_traps] == ["M1", "M2"]
    assert [item.critical for item in rubric.common_misconceptions_traps] == [True, False]
    assert [item.penalty for item in rubric.common_misconceptions_traps] == [3.0, 1.0]

    missing_truth = concept.model_copy(update={"core_technical_truth": None})
    with pytest.raises(ValueError):
        rubric_from_concept("T1", missing_truth)


def test_rubric_from_draft_normalizes_points_and_penalties() -> None:
    """rubric_from_draft chuẩn hóa tổng key về 10.0, làm tròn phạt và đặt provenance='generated'."""
    draft = _make_rubric_draft("T2")
    rubric = rubric_from_draft("T2", draft)

    assert rubric.topic_id == "T2"
    assert rubric.provenance == "generated"
    assert rubric.source_question_id is None
    assert [item.key_id for item in rubric.must_have_keys] == ["K1", "K2", "K3"]
    assert math.isclose(sum(item.points for item in rubric.must_have_keys), 10.0, abs_tol=1e-9)
    assert all(_is_half_step(item.points) for item in rubric.must_have_keys)
    assert [item.trap_id for item in rubric.common_misconceptions_traps] == ["M1", "M2"]
    assert [item.penalty for item in rubric.common_misconceptions_traps] == [1.5, 10.0]
    assert [item.critical for item in rubric.common_misconceptions_traps] == [False, True]


def test_build_sealed_rubric_reuses_reviewed_and_generates_rest() -> None:
    """Chủ đề reuse không gọi LLM; các chủ đề còn lại và Product Thinking gọi đúng vai planner."""
    reviewed_concept = ConceptQuestion(
        id="ml_f1_01",
        topic="ML_Fundamentals",
        difficulty_tier="fundamental",
        question="Khi nào nên dùng F1-score thay vì Accuracy?",
        core_technical_truth=(
            "Khi dữ liệu lệch lớp nặng, Accuracy gây ngộ nhận vì dự đoán lớp đa số."
        ),
        must_have_keys=[MustHaveKey(key="Dùng F1-score khi lớp bị mất cân bằng.", points=10.0)],
        red_flags=[],
        review_status=REVIEWED_STATUS,
        reviewed_by="human_reviewer",
        reviewed_at=_REVIEWED_TIME,
    )
    topics = [
        _make_planned_topic("T1", stage="technical", reuse_hit=_make_concept_hit(reviewed_concept)),
        _make_planned_topic("T2", stage="project_deep_dive"),
        _make_planned_topic("T3", stage="scenario"),
    ]
    pt_rubric = ProductThinkingRubric(
        criteria=["Cân nhắc độ trễ và chi phí suy luận khi triển khai thực tế."]
    )
    llm = FakeLLM(
        structured_responses={
            TopicRubricDraft: [_make_rubric_draft("A"), _make_rubric_draft("B")],
            ProductThinkingRubric: [pt_rubric],
        }
    )

    sealed, results = asyncio.run(
        build_sealed_rubric(
            "sess-1",
            _make_candidate(),
            topics,
            llm,
            settings=Settings(_env_file=None),
        )
    )

    assert isinstance(sealed, SealedRubric)
    assert sealed.session_id == "sess-1"
    assert [item.topic_id for item in sealed.topic_rubrics] == ["T1", "T2", "T3"]
    assert sealed.topic_rubrics[0].provenance == "reviewed"
    assert sealed.topic_rubrics[1].provenance == "generated"
    assert sealed.topic_rubrics[2].provenance == "generated"
    assert sealed.product_thinking == pt_rubric

    assert len(llm.calls) == 3
    assert all(call.role == "planner" for call in llm.calls)
    topic_calls = [call for call in llm.calls if call.output_type is TopicRubricDraft]
    pt_calls = [call for call in llm.calls if call.output_type is ProductThinkingRubric]
    assert len(topic_calls) == 2
    assert len(pt_calls) == 1
    assert len(results) == 3


def test_build_sealed_rubric_respects_max_concurrency() -> None:
    """Semaphore trong build_sealed_rubric giới hạn số lời gọi LLM song song theo cấu hình."""
    topics = [_make_planned_topic(f"T{i}") for i in range(1, 5)]
    pt_rubric = ProductThinkingRubric(criteria=["Biết đặt câu hỏi làm rõ mục tiêu người dùng."])

    # Trường hợp 1: planner_max_concurrency=1 -> đỉnh đồng thời phải đúng bằng 1.
    inner_one = FakeLLM(
        structured_responses={
            TopicRubricDraft: [_make_rubric_draft(f"T{i}") for i in range(1, 5)],
            ProductThinkingRubric: [pt_rubric],
        }
    )
    tracked_one = _ConcurrencyTrackingLLM(inner_one)
    asyncio.run(
        build_sealed_rubric(
            "sess-seq",
            _make_candidate(),
            topics,
            tracked_one,
            settings=Settings(_env_file=None, planner_max_concurrency=1),
        )
    )
    assert tracked_one.peak == 1

    # Trường hợp 2: planner_max_concurrency=4 -> chạy đồng thời nhưng đỉnh không vượt quá 4.
    inner_four = FakeLLM(
        structured_responses={
            TopicRubricDraft: [_make_rubric_draft(f"T{i}") for i in range(1, 5)],
            ProductThinkingRubric: [pt_rubric],
        }
    )
    tracked_four = _ConcurrencyTrackingLLM(inner_four)
    asyncio.run(
        build_sealed_rubric(
            "sess-par",
            _make_candidate(),
            topics,
            tracked_four,
            settings=Settings(_env_file=None, planner_max_concurrency=4),
        )
    )
    assert 2 <= tracked_four.peak <= 4


def test_build_sealed_rubric_raises_on_single_topic_error() -> None:
    """Một lời gọi rubric lỗi thì build_sealed_rubric hủy và lan lỗi, không trả rubric thiếu."""
    topics = [_make_planned_topic("T1"), _make_planned_topic("T2")]
    pt_rubric = ProductThinkingRubric(criteria=["Đánh giá đánh đổi chi phí và độ chính xác."])

    llm_output_err = FakeLLM(
        structured_responses={
            TopicRubricDraft: [LLMOutputError("JSON sai schema"), _make_rubric_draft("T2")],
            ProductThinkingRubric: [pt_rubric],
        }
    )
    with pytest.raises(LLMOutputError):
        asyncio.run(
            build_sealed_rubric(
                "sess-err-1",
                _make_candidate(),
                topics,
                llm_output_err,
                settings=Settings(_env_file=None),
            )
        )

    llm_provider_err = FakeLLM(
        structured_responses={
            TopicRubricDraft: [_make_rubric_draft("T1"), _make_rubric_draft("T2")],
            ProductThinkingRubric: [ExternalProviderError("Timeout")],
        }
    )
    with pytest.raises(ExternalProviderError):
        asyncio.run(
            build_sealed_rubric(
                "sess-err-2",
                _make_candidate(),
                topics,
                llm_provider_err,
                settings=Settings(_env_file=None),
            )
        )


def test_build_sealed_rubric_prompt_includes_examples_and_shared_prefix() -> None:
    """Prompt sinh rubric được phép chứa keys ví dụ và đặt phần chung trước phần riêng."""
    example_concept = ConceptQuestion(
        id="example_q_01",
        topic="ML_Fundamentals",
        difficulty_tier="fundamental",
        question="Câu hỏi ví dụ về chuẩn hóa dữ liệu?",
        core_technical_truth="EXAMPLE-TRUTH-ALPHA nằm trong lời giải mẫu.",
        must_have_keys=[MustHaveKey(key="EXAMPLE-KEY-ALPHA cần học phong cách.", points=10.0)],
        red_flags=[RedFlag(trap="EXAMPLE-TRAP-ALPHA cần lưu ý.", penalty=2.0, critical=False)],
        review_status="draft",
    )
    topics = [
        _make_planned_topic("T1", example_hits=(_make_concept_hit(example_concept),)),
        _make_planned_topic("T2", example_hits=()),
    ]
    pt_rubric = ProductThinkingRubric(criteria=["Phân tích rủi ro dữ liệu thực tế."])
    llm = FakeLLM(
        structured_responses={
            TopicRubricDraft: [_make_rubric_draft("T1"), _make_rubric_draft("T2")],
            ProductThinkingRubric: [pt_rubric],
        }
    )

    asyncio.run(
        build_sealed_rubric(
            "sess-prompt",
            _make_candidate(),
            topics,
            llm,
            settings=Settings(_env_file=None),
        )
    )

    topic_calls = [call for call in llm.calls if call.output_type is TopicRubricDraft]
    assert len(topic_calls) == 2
    assert topic_calls[0].system == topic_calls[1].system

    prompt_one = "\n".join(msg.content for msg in topic_calls[0].messages)
    prompt_two = "\n".join(msg.content for msg in topic_calls[1].messages)
    if "EXAMPLE-KEY-ALPHA" in prompt_one:
        with_example_call, without_example_call = topic_calls[0], topic_calls[1]
    else:
        with_example_call, without_example_call = topic_calls[1], topic_calls[0]

    example_messages = [msg.content for msg in with_example_call.messages]
    plain_messages = [msg.content for msg in without_example_call.messages]
    assert "EXAMPLE-KEY-ALPHA" in example_messages[-1]
    assert "EXAMPLE-KEY-ALPHA" not in plain_messages[-1]
    if len(example_messages) > 1 and len(plain_messages) > 1:
        assert example_messages[:-1] == plain_messages[:-1]
    assert "EXAMPLE-KEY-ALPHA" in prompt_one or "EXAMPLE-KEY-ALPHA" in prompt_two


def test_build_sealed_rubric_skips_unscored_intro_project_topics() -> None:
    """Chủ đề thuộc giai đoạn không chấm (intro_project) không có rubric trong SealedRubric."""
    topics = [
        _make_planned_topic("T1", stage="intro_project"),
        _make_planned_topic("T2", stage="technical"),
    ]
    pt_rubric = ProductThinkingRubric(criteria=["Giải thích rõ giá trị bài toán cho người dùng."])
    llm = FakeLLM(
        structured_responses={
            TopicRubricDraft: [_make_rubric_draft("T2")],
            ProductThinkingRubric: [pt_rubric],
        }
    )

    sealed, _ = asyncio.run(
        build_sealed_rubric(
            "sess-unscored",
            _make_candidate(),
            topics,
            llm,
            settings=Settings(_env_file=None),
        )
    )

    assert [item.topic_id for item in sealed.topic_rubrics] == ["T2"]
