"""Sinh rubric niêm phong theo chủ đề cho một phiên phỏng vấn (vùng Agent 1).

- Chủ đề dùng lại câu `reviewed` trong kho: chép nguyên keys/traps/truth, không gọi LLM.
- Chủ đề còn lại: một lời gọi LLM mỗi chủ đề (rubric `generated`), cộng một lời gọi Product
  Thinking; chạy song song có giới hạn bằng semaphore.
- Code làm mọi việc số học: gán mã `K*`/`M*`, chuẩn hóa điểm key về 10, làm tròn điểm phạt.
Log chỉ ghi số đếm và độ trễ; không ghi nội dung rubric.
"""

import asyncio
import logging
import math
import time
from collections.abc import Awaitable, Callable, Sequence

from pydantic import BaseModel

from src.agent1_evaluator.planning_schemas import PlannedTopic
from src.agent1_evaluator.prompts import build_product_thinking_prompt, build_rubric_prompt
from src.core.config import Settings
from src.ports.llm import LLMClient, LLMStructuredResult
from src.schemas.public import REVIEWED_STATUS, UNSCORED_STAGES, CandidateInput, TopicPublic
from src.schemas.sealed import (
    ConceptQuestion,
    ProductThinkingRubric,
    RubricKey,
    RubricTrap,
    SealedRubric,
    TopicRubric,
    TopicRubricDraft,
)

logger = logging.getLogger(__name__)

_TOTAL_UNITS = 20  # tổng điểm 10 chia theo đơn vị 0.5
_UNIT = 0.5
_MIN_PENALTY = 0.5
_MAX_PENALTY = 10.0
_PRODUCT_THINKING_CALL = "product_thinking"
_RUBRIC_CALL = "rubric"


def normalize_key_points(points: Sequence[float]) -> list[float]:
    """Chuẩn hóa điểm các key về tổng đúng 10.0, mỗi key là bội của 0.5 và tối thiểu 0.5.

    Chia theo 20 đơn vị 0.5: lấy phần nguyên của phần chia tỉ lệ, đảm bảo mỗi key tối thiểu 1 đơn vị
    (nếu tổng vượt 20 thì trừ dần từ key có đơn vị lớn nhất, hòa thì key đứng sau), phần còn thiếu
    chia cho key có phần lẻ lớn nhất (hòa thì key đứng trước).
    """
    count = len(points)
    if count == 0:
        raise ValueError("Danh sách điểm key không được rỗng.")
    if count > _TOTAL_UNITS:
        raise ValueError("Quá nhiều key để chia theo đơn vị 0.5.")
    if any(value <= 0 for value in points):
        raise ValueError("Điểm của mọi key phải lớn hơn 0.")

    total = sum(points)
    exact = [value / total * _TOTAL_UNITS for value in points]
    units = [max(1, math.floor(value)) for value in exact]

    while sum(units) > _TOTAL_UNITS:
        largest = max(range(count), key=lambda i: (units[i], i))
        units[largest] -= 1

    missing = _TOTAL_UNITS - sum(units)
    if missing > 0:
        order = sorted(range(count), key=lambda i: (-(exact[i] - units[i]), i))
        for step in range(missing):
            units[order[step % count]] += 1
    return [unit * _UNIT for unit in units]


def round_penalty(value: float) -> float:
    """Làm tròn điểm phạt về bội 0.5 gần nhất (half-up) rồi kẹp vào `[0.5, 10]`."""
    rounded = math.floor(value / _UNIT + 0.5 + 1e-9) * _UNIT
    return min(_MAX_PENALTY, max(_MIN_PENALTY, rounded))


def rubric_from_concept(topic_id: str, concept: ConceptQuestion) -> TopicRubric:
    """Rubric từ câu hỏi `reviewed` trong kho: giữ nguyên câu chữ keys/traps/truth đã được duyệt."""
    if concept.review_status != REVIEWED_STATUS:
        raise ValueError("Chỉ được dùng lại rubric của câu hỏi đã được người dùng duyệt.")
    if concept.core_technical_truth is None:
        raise ValueError("Câu hỏi dùng lại phải có core_technical_truth.")
    return TopicRubric(
        topic_id=topic_id,
        core_technical_truth=concept.core_technical_truth,
        common_misconceptions_traps=[
            RubricTrap(
                trap_id=f"M{index}", trap=flag.trap, penalty=flag.penalty, critical=flag.critical
            )
            for index, flag in enumerate(concept.red_flags, start=1)
        ],
        must_have_keys=[
            RubricKey(key_id=f"K{index}", key=item.key, points=item.points)
            for index, item in enumerate(concept.must_have_keys, start=1)
        ],
        provenance="reviewed",
        source_question_id=concept.id,
    )


def rubric_from_draft(topic_id: str, draft: TopicRubricDraft) -> TopicRubric:
    """Rubric từ bản nháp LLM: code gán mã, chuẩn hóa điểm key về 10 và làm tròn điểm phạt."""
    points = normalize_key_points([item.points for item in draft.must_have_keys])
    return TopicRubric(
        topic_id=topic_id,
        core_technical_truth=draft.core_technical_truth,
        common_misconceptions_traps=[
            RubricTrap(
                trap_id=f"M{index}",
                trap=item.trap,
                penalty=round_penalty(item.penalty),
                critical=item.critical,
            )
            for index, item in enumerate(draft.common_misconceptions_traps, start=1)
        ],
        must_have_keys=[
            RubricKey(key_id=f"K{index}", key=item.key, points=score)
            for index, (item, score) in enumerate(
                zip(draft.must_have_keys, points, strict=True), start=1
            )
        ],
        provenance="generated",
        source_question_id=None,
    )


async def _run_limited[T: BaseModel](
    semaphore: asyncio.Semaphore, start_call: Callable[[], Awaitable[LLMStructuredResult[T]]]
) -> LLMStructuredResult[T]:
    """Chạy một lời gọi LLM trong giới hạn đồng thời (chỉ tạo lời gọi khi đã có chỗ)."""
    async with semaphore:
        return await start_call()


async def _gather_or_cancel[T](tasks: Sequence["asyncio.Task[T]"]) -> list[T]:
    """Chờ mọi task; một task lỗi thì hủy các task còn lại và raise lỗi đó."""
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in tasks:
            if task in done:
                task.result()  # raise lỗi của task đã hỏng (theo thứ tự tạo)
        return [task.result() for task in tasks]
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()


def _topic_call(
    llm: LLMClient,
    candidate: CandidateInput,
    all_public: Sequence[TopicPublic],
    item: PlannedTopic,
) -> Callable[[], Awaitable[LLMStructuredResult[TopicRubricDraft]]]:
    """Dựng thunk gọi LLM sinh rubric cho một chủ đề."""
    system, messages = build_rubric_prompt(candidate, all_public, item.public, item.example_hits)

    def start() -> Awaitable[LLMStructuredResult[TopicRubricDraft]]:
        return llm.generate_structured(
            role="planner", system=system, messages=messages, output_type=TopicRubricDraft
        )

    return start


def _product_thinking_call(
    llm: LLMClient, candidate: CandidateInput, all_public: Sequence[TopicPublic]
) -> Callable[[], Awaitable[LLMStructuredResult[ProductThinkingRubric]]]:
    """Dựng thunk gọi LLM sinh tiêu chí Product Thinking."""
    system, messages = build_product_thinking_prompt(candidate, all_public)

    def start() -> Awaitable[LLMStructuredResult[ProductThinkingRubric]]:
        return llm.generate_structured(
            role="planner", system=system, messages=messages, output_type=ProductThinkingRubric
        )

    return start


async def build_sealed_rubric(
    session_id: str,
    candidate: CandidateInput,
    topics: Sequence[PlannedTopic],
    llm: LLMClient,
    *,
    settings: Settings,
) -> tuple[SealedRubric, list[tuple[str, LLMStructuredResult]]]:
    """Dựng `SealedRubric` cho các chủ đề được chấm; trả kèm kết quả các lời gọi LLM (đếm token).

    Một lời gọi lỗi (`ExternalProviderError`/`LLMOutputError`) thì hủy các lời gọi còn lại và
    raise, không bao giờ trả rubric thiếu chủ đề.
    """
    started = time.perf_counter()
    all_public = [item.public for item in topics]
    scored = [item for item in topics if item.public.stage not in UNSCORED_STAGES]
    semaphore = asyncio.Semaphore(settings.planner_max_concurrency)

    generated = [item for item in scored if item.reuse_hit is None]
    topic_tasks = [
        asyncio.create_task(_run_limited(semaphore, _topic_call(llm, candidate, all_public, item)))
        for item in generated
    ]
    pt_task = asyncio.create_task(
        _run_limited(semaphore, _product_thinking_call(llm, candidate, all_public))
    )

    results = await _gather_or_cancel([*topic_tasks, pt_task])
    drafts = {
        item.public.topic_id: result for item, result in zip(generated, results[:-1], strict=True)
    }

    rubrics: list[TopicRubric] = []
    for item in scored:
        topic_id = item.public.topic_id
        if item.reuse_hit is None:
            rubrics.append(rubric_from_draft(topic_id, drafts[topic_id].parsed))
        elif item.reuse_hit.chunk.concept is None:
            raise ValueError("Câu hỏi dùng lại phải là mẩu concept_question.")
        else:
            rubrics.append(rubric_from_concept(topic_id, item.reuse_hit.chunk.concept))
    sealed = SealedRubric(
        session_id=session_id, topic_rubrics=rubrics, product_thinking=results[-1].parsed
    )

    named: list[tuple[str, LLMStructuredResult]] = [(_RUBRIC_CALL, r) for r in results[:-1]]
    named.append((_PRODUCT_THINKING_CALL, results[-1]))
    logger.info(
        "Sinh rubric niêm phong: %d chủ đề, %d lời gọi LLM",
        len(rubrics),
        len(named),
        extra={
            "session_id": session_id,
            "call": "rubric",
            "latency_ms": int((time.perf_counter() - started) * 1000),
        },
    )
    return sealed, named
