"""Agent 1 Pha 3: gán lượt hỏi-đáp vào chủ đề, cho LLM judge phán quyết, kiểm trích dẫn, chấm điểm.

Luồng `evaluate_session`: kiểm đầu vào -> `assign_turns` -> `judge_topics` -> `aggregate_scores`
-> `jd_match_map` -> `build_report` -> kiểm nhất quán. Nguyên tắc:
- LLM chỉ phán quyết kèm trích dẫn; code kiểm trích dẫn có thật trong câu trả lời rồi mới tính
  điểm theo đúng công thức Blueprint 5.5 (`scoring.py`).
- Lượt `intro_project` không chấm kỹ thuật nên không đưa vào gán chủ đề hay judge.
- Transcript được giả định ĐÃ ẩn PII (xem docstring `Transcript`); module này không ẩn lại.
Log chỉ ghi `session_id`, số đếm, token và độ trễ; không ghi transcript, rubric, prompt hay đầu ra
LLM.
"""

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial

from pydantic import BaseModel

from src.agent1_evaluator.evaluation_schemas import (
    AssignmentOutput,
    EvaluationMeta,
    EvaluationResult,
    JudgeOutput,
)
from src.agent1_evaluator.llm_utils import UsageTally, gather_or_cancel, run_limited
from src.agent1_evaluator.prompts import (
    EVALUATION_PROMPT_KEYS,
    PROMPT_VERSIONS,
    build_judge_prompt,
    build_turn_assignment_prompt,
)
from src.agent1_evaluator.quotes import is_answered, verify_quote
from src.agent1_evaluator.report import build_report
from src.agent1_evaluator.scoring import aggregate_scores, jd_match_map, topic_score
from src.core.config import Settings
from src.core.errors import LLMOutputError
from src.ports.llm import LLMClient, LLMMessage
from src.schemas.public import (
    UNSCORED_STAGES,
    InterviewTurn,
    PublicInterviewPlan,
    TopicPublic,
    Transcript,
)
from src.schemas.sealed import (
    KeyVerdict,
    SealedRubric,
    TopicJudgement,
    TopicRubric,
    TopicScoreResult,
    TrapVerdict,
    TurnAssignment,
    check_evaluation_consistency,
    check_rubric_matches_plan,
)

logger = logging.getLogger(__name__)

__all__ = [
    "VerificationStats",
    "assign_turns",
    "evaluate_session",
    "is_answered",
    "judge_topics",
    "judge_violations",
    "scorable_turns",
    "turns_by_topic",
    "verify_judgement",
    "verify_quote",
]

_ASSIGN_CALL = "turn_assignment"
_JUDGE_CALL = "judge"
_MAX_LISTED_VIOLATIONS = 10


@dataclass(frozen=True)
class VerificationStats:
    """Số phán quyết bị code hạ vì không kiểm chứng được (không chứa nội dung)."""

    unverified_key_claims: int = 0
    unverified_trap_claims: int = 0
    followup_rejected: int = 0

    def __add__(self, other: "VerificationStats") -> "VerificationStats":
        return VerificationStats(
            self.unverified_key_claims + other.unverified_key_claims,
            self.unverified_trap_claims + other.unverified_trap_claims,
            self.followup_rejected + other.followup_rejected,
        )


def scorable_turns(transcript: Transcript) -> list[InterviewTurn]:
    """Các lượt đã trả lời và thuộc giai đoạn được chấm, giữ thứ tự transcript."""
    return [
        turn for turn in transcript.turns if is_answered(turn) and turn.stage not in UNSCORED_STAGES
    ]


def _retry_messages(
    previous: BaseModel, header: str, violations: Sequence[str]
) -> list[LLMMessage]:
    """Lượt `assistant` (đầu ra cũ) và lượt `user` liệt kê vi phạm để LLM sửa."""
    listed = "\n".join(f"- {item}" for item in violations[:_MAX_LISTED_VIOLATIONS])
    return [
        LLMMessage(role="assistant", content=previous.model_dump_json()),
        LLMMessage(role="user", content=f"{header}\n{listed}"),
    ]


# ----------------------------------------------------------------------------------------
# Gán lượt vào chủ đề
# ----------------------------------------------------------------------------------------


def _assignment_violations(
    output: AssignmentOutput, allowed_turn_ids: set[str], rubric_topic_ids: set[str]
) -> list[str]:
    """Mô tả các lỗi của bản gán: lượt ngoài danh sách, chủ đề ngoài rubric, lượt gán hai lần."""
    violations: list[str] = []
    counts = Counter(item.turn_id for item in output.assignments)
    for item in output.assignments:
        if item.turn_id not in allowed_turn_ids:
            violations.append(f"turn_id {item.turn_id} không nằm trong danh sách lượt cần gán.")
        for topic_id in item.topic_ids:
            if topic_id not in rubric_topic_ids:
                violations.append(f"topic_id {topic_id} không có trong danh sách chủ đề.")
    violations.extend(
        f"turn_id {turn_id} xuất hiện {count} lần, chỉ được một lần."
        for turn_id, count in counts.items()
        if count > 1
    )
    return violations


def _finalize_assignments(
    output: AssignmentOutput, turns: Sequence[InterviewTurn], rubric_topic_ids: set[str]
) -> list[TurnAssignment]:
    """Bỏ mục sai, gộp lượt trùng, rồi dùng `topic_id` gợi ý của Agent 2 cho lượt bị bỏ sót."""
    allowed = {turn.turn_id for turn in turns}
    merged: dict[str, list[str]] = {}
    for item in output.assignments:
        if item.turn_id not in allowed:
            continue
        slot = merged.setdefault(item.turn_id, [])
        slot.extend(t for t in item.topic_ids if t in rubric_topic_ids and t not in slot)
    result: list[TurnAssignment] = []
    for turn in turns:
        topic_ids = merged.get(turn.turn_id) or []
        if not topic_ids and turn.topic_id in rubric_topic_ids:
            topic_ids = [turn.topic_id]
        if topic_ids:
            result.append(TurnAssignment(turn_id=turn.turn_id, topic_ids=topic_ids))
    return result


async def assign_turns(
    transcript: Transcript,
    plan: PublicInterviewPlan,
    rubric: SealedRubric,
    llm: LLMClient,
    *,
    settings: Settings,
    tally: UsageTally,
) -> list[TurnAssignment]:
    """Gán từng lượt đã trả lời (trừ intro) vào chủ đề rubric bằng một lời gọi LLM (vai `judge`).

    Vi phạm thì thử lại tối đa `evaluator_semantic_retries` lần; hết lượt thì bỏ mục sai và dùng
    `topic_id` gợi ý của Agent 2 (không raise). Kết quả theo thứ tự transcript; không có lượt
    cần gán thì trả `[]` và không gọi LLM.
    """
    turns = scorable_turns(transcript)
    if not turns:
        return []
    rubric_topic_ids = {item.topic_id for item in rubric.topic_rubrics}
    topics = [topic for topic in plan.topics if topic.topic_id in rubric_topic_ids]
    allowed = {turn.turn_id for turn in turns}
    system, messages = build_turn_assignment_prompt(transcript, turns, topics)

    retries = settings.evaluator_semantic_retries
    output: AssignmentOutput | None = None
    for attempt in range(retries + 1):
        result = await llm.generate_structured(
            role="judge", system=system, messages=messages, output_type=AssignmentOutput
        )
        tally.add(_ASSIGN_CALL, result.model_id, result.usage)
        output = result.parsed
        violations = _assignment_violations(output, allowed, rubric_topic_ids)
        if not violations or attempt == retries:
            break
        header = "Bản gán vừa rồi vi phạm các điểm sau. Hãy sửa và trả lại TOÀN BỘ bản gán:"
        messages = [*messages, *_retry_messages(output, header, violations)]
    if output is None:  # pragma: no cover - vòng lặp luôn chạy ít nhất một lần
        raise AssertionError("unreachable")
    return _finalize_assignments(output, turns, rubric_topic_ids)


def turns_by_topic(
    assignments: Sequence[TurnAssignment], transcript: Transcript
) -> dict[str, list[str]]:
    """Chủ đề -> danh sách `turn_id` đã gán, theo thứ tự transcript."""
    by_turn = {item.turn_id: item.topic_ids for item in assignments}
    grouped: dict[str, list[str]] = {}
    for turn in transcript.turns:
        for topic_id in by_turn.get(turn.turn_id, ()):
            grouped.setdefault(topic_id, []).append(turn.turn_id)
    return grouped


# ----------------------------------------------------------------------------------------
# Kiểm phán quyết của judge
# ----------------------------------------------------------------------------------------


def judge_violations(output: JudgeOutput, rubric: TopicRubric) -> list[str]:
    """Mã key/bẫy lạ (ngoài rubric của chủ đề) và mã còn thiếu phán quyết."""
    key_ids = [item.key_id for item in rubric.must_have_keys]
    trap_ids = [item.trap_id for item in rubric.common_misconceptions_traps]
    given_keys = {item.key_id for item in output.key_verdicts}
    given_traps = {item.trap_id for item in output.trap_verdicts}
    violations = [
        f"key_id {item} không thuộc chủ đề này." for item in sorted(given_keys - set(key_ids))
    ]
    violations.extend(
        f"trap_id {item} không thuộc chủ đề này." for item in sorted(given_traps - set(trap_ids))
    )
    violations.extend(
        f"Thiếu phán quyết cho key {item}." for item in key_ids if item not in given_keys
    )
    violations.extend(
        f"Thiếu phán quyết cho bẫy {item}." for item in trap_ids if item not in given_traps
    )
    return violations


def _clean_trap(verdict: TrapVerdict) -> TrapVerdict:
    """Bẫy chưa dính: xóa mọi trường bằng chứng và cờ."""
    return TrapVerdict(trap_id=verdict.trap_id, turn_id=None, evidence_quote=None, triggered=False)


def verify_judgement(
    output: JudgeOutput,
    rubric: TopicRubric,
    topic_turn_ids: Sequence[str],
    transcript: Transcript,
    *,
    settings: Settings,
) -> tuple[TopicJudgement, VerificationStats]:
    """Hạ phán quyết nào không có trích dẫn kiểm chứng được; trả bản ĐÃ kiểm và số đếm.

    Trích dẫn phải nằm trong câu trả lời của một lượt đã gán cho chủ đề. Cờ tự sửa/bảo vệ cần
    thêm bằng chứng riêng: lượt follow-up phải là lượt `probe`, cùng `main_question_index` và
    đứng SAU lượt dính bẫy, thuộc lượt đã gán, kèm trích dẫn kiểm được; không đạt thì bỏ cờ.
    Hàm thuần, không gọi LLM.
    """
    turns = {turn.turn_id: turn for turn in transcript.turns}
    position = {turn.turn_id: index for index, turn in enumerate(transcript.turns)}
    allowed = set(topic_turn_ids)

    def quote_ok(quote: str | None, turn_id: str | None) -> bool:
        turn = turns.get(turn_id) if turn_id is not None and turn_id in allowed else None
        return turn is not None and verify_quote(
            quote,
            turn,
            min_ratio=settings.evaluator_quote_min_ratio,
            min_chars=settings.evaluator_quote_min_chars,
        )

    def followup_ok(verdict: TrapVerdict) -> bool:
        trigger = turns.get(verdict.turn_id or "")
        follow = turns.get(verdict.followup_turn_id or "")
        return (
            trigger is not None
            and follow is not None
            and follow.kind == "probe"
            and follow.main_question_index == trigger.main_question_index
            and position[follow.turn_id] > position[trigger.turn_id]
            and quote_ok(verdict.followup_quote, verdict.followup_turn_id)
        )

    unverified_keys = unverified_traps = followup_rejected = 0
    keys: list[KeyVerdict] = []
    for key in output.key_verdicts:
        if key.matched and quote_ok(key.evidence_quote, key.turn_id):
            keys.append(key)
            continue
        if key.matched:
            unverified_keys += 1
        keys.append(KeyVerdict(key_id=key.key_id, turn_id=None, evidence_quote=None, matched=False))

    traps: list[TrapVerdict] = []
    for trap in output.trap_verdicts:
        if not trap.triggered:
            traps.append(_clean_trap(trap))
        elif not quote_ok(trap.evidence_quote, trap.turn_id):
            unverified_traps += 1
            traps.append(_clean_trap(trap))
        elif not (trap.self_corrected or trap.defended_after_probe) or followup_ok(trap):
            traps.append(trap)
        else:
            followup_rejected += 1
            traps.append(
                TrapVerdict(
                    trap_id=trap.trap_id,
                    turn_id=trap.turn_id,
                    evidence_quote=trap.evidence_quote,
                    triggered=True,
                )
            )

    judgement = TopicJudgement(
        topic_id=rubric.topic_id,
        key_verdicts=keys,
        trap_verdicts=traps,
        suspected_stt_errors=list(output.suspected_stt_errors),
    )
    stats = VerificationStats(unverified_keys, unverified_traps, followup_rejected)
    return judgement, stats


async def _judge_one(
    transcript: Transcript,
    topic_public: TopicPublic,
    rubric: TopicRubric,
    turn_ids: Sequence[str],
    llm: LLMClient,
    *,
    settings: Settings,
    tally: UsageTally,
    semaphore: asyncio.Semaphore,
) -> JudgeOutput:
    """Gọi judge cho một chủ đề; vi phạm thì thử lại, hết lượt thì raise `LLMOutputError`."""
    system, messages = build_judge_prompt(transcript, topic_public, rubric, turn_ids)
    retries = settings.evaluator_semantic_retries
    for attempt in range(retries + 1):
        result = await run_limited(
            semaphore,
            partial(
                llm.generate_structured,
                role="judge",
                system=system,
                messages=messages,
                output_type=JudgeOutput,
            ),
        )
        tally.add(_JUDGE_CALL, result.model_id, result.usage)
        violations = judge_violations(result.parsed, rubric)
        if not violations:
            return result.parsed
        if attempt == retries:
            raise LLMOutputError(
                f"Phán quyết chủ đề vẫn vi phạm {len(violations)} điều sau {retries + 1} lần gọi."
            )
        header = "Phán quyết vừa rồi vi phạm các điểm sau. Hãy sửa và trả lại TOÀN BỘ phán quyết:"
        messages = [*messages, *_retry_messages(result.parsed, header, violations)]
    raise AssertionError("unreachable")  # vòng lặp luôn return hoặc raise


async def judge_topics(
    transcript: Transcript,
    plan: PublicInterviewPlan,
    rubric: SealedRubric,
    assignments: Sequence[TurnAssignment],
    llm: LLMClient,
    *,
    settings: Settings,
    tally: UsageTally,
) -> tuple[list[TopicJudgement], list[TopicScoreResult], VerificationStats]:
    """Chấm mọi chủ đề có lượt được gán: judge song song, kiểm trích dẫn, rồi tính điểm.

    Chủ đề không có lượt nào thì không gọi judge. Một lời gọi lỗi thì hủy các lời gọi còn lại và
    raise (không bao giờ trả kết quả thiếu). Kết quả theo thứ tự `rubric.topic_rubrics`.
    """
    grouped = turns_by_topic(assignments, transcript)
    public_by_id = {topic.topic_id: topic for topic in plan.topics}
    asked = [item for item in rubric.topic_rubrics if grouped.get(item.topic_id)]
    semaphore = asyncio.Semaphore(settings.evaluator_max_concurrency)
    tasks = [
        asyncio.create_task(
            _judge_one(
                transcript,
                public_by_id[item.topic_id],
                item,
                grouped[item.topic_id],
                llm,
                settings=settings,
                tally=tally,
                semaphore=semaphore,
            )
        )
        for item in asked
    ]
    outputs = await gather_or_cancel(tasks) if tasks else []

    judgements: list[TopicJudgement] = []
    scores: list[TopicScoreResult] = []
    stats = VerificationStats()
    for item, output in zip(asked, outputs, strict=True):
        judgement, item_stats = verify_judgement(
            output, item, grouped[item.topic_id], transcript, settings=settings
        )
        judgements.append(judgement)
        scores.append(topic_score(item, judgement))
        stats += item_stats
    return judgements, scores, stats


# ----------------------------------------------------------------------------------------
# Điểm vào của Pha 3
# ----------------------------------------------------------------------------------------


def _validate_inputs(
    rubric: SealedRubric, transcript: Transcript, plan: PublicInterviewPlan
) -> None:
    """Kiểm đầu vào trước khi gọi LLM; sai thì `ValueError`."""
    if rubric.session_id != transcript.session_id:
        raise ValueError("rubric.session_id khác transcript.session_id.")
    check_rubric_matches_plan(plan, rubric)
    if transcript.technical_language != plan.technical_language:
        raise ValueError("Ngôn ngữ transcript khác ngôn ngữ của plan.")


async def evaluate_session(
    rubric: SealedRubric,
    transcript: Transcript,
    plan: PublicInterviewPlan,
    llm: LLMClient,
    *,
    settings: Settings,
    bank_version: str | None = None,
) -> EvaluationResult:
    """Chấm một phiên đã kết thúc và dựng báo cáo; không đọc hay ghi database.

    Raise `ValueError` nếu đầu vào không khớp nhau (trước khi gọi LLM), `LLMOutputError` hoặc
    `ExternalProviderError` nếu LLM lỗi (job của worker sẽ tự chạy lại).
    """
    started = time.perf_counter()
    _validate_inputs(rubric, transcript, plan)
    tally = UsageTally()

    assignments = await assign_turns(transcript, plan, rubric, llm, settings=settings, tally=tally)
    judgements, topic_scores, stats = await judge_topics(
        transcript, plan, rubric, assignments, llm, settings=settings, tally=tally
    )
    topic_stages = {topic.topic_id: topic.stage for topic in plan.topics}
    overall, group_scores = aggregate_scores(topic_scores, topic_stages)
    jd_match = jd_match_map(
        plan, topic_scores, strong_min_score=settings.report_jd_strong_min_score
    )
    report, report_counts = await build_report(
        plan=plan,
        rubric=rubric,
        transcript=transcript,
        judgements=judgements,
        topic_scores=topic_scores,
        overall_score=overall,
        group_scores=group_scores,
        jd_match=jd_match,
        llm=llm,
        settings=settings,
        tally=tally,
        bank_version=bank_version,
    )
    check_evaluation_consistency(rubric, transcript, assignments, judgements, topic_scores)

    counts = {
        "turns_assigned": len(assignments),
        "topics_scored": len(topic_scores),
        "unverified_key_claims": stats.unverified_key_claims,
        "unverified_trap_claims": stats.unverified_trap_claims,
        "followup_rejected": stats.followup_rejected,
        **report_counts,
    }
    meta = EvaluationMeta(
        prompt_versions={key: PROMPT_VERSIONS[key] for key in EVALUATION_PROMPT_KEYS},
        model_ids=dict(tally.model_ids),
        llm_calls=tally.calls,
        input_tokens=tally.input_tokens,
        output_tokens=tally.output_tokens,
        cached_input_tokens=tally.cached_input_tokens,
        counts=counts,
    )
    # Chỉ các trường trong ALLOWED_LOG_FIELDS được giữ; số đếm đặt trong thông điệp.
    logger.info(
        "Chấm phiên xong: chủ đề=%d, lời gọi LLM=%d, key hạ=%d, bẫy hạ=%d, follow-up bỏ=%d",
        len(topic_scores),
        tally.calls,
        stats.unverified_key_claims,
        stats.unverified_trap_claims,
        stats.followup_rejected,
        extra={
            "session_id": transcript.session_id,
            "call": "evaluate_session",
            "input_tokens": tally.input_tokens,
            "output_tokens": tally.output_tokens,
            "cached_tokens": tally.cached_input_tokens,
            "latency_ms": int((time.perf_counter() - started) * 1000),
        },
    )
    return EvaluationResult(
        report=report,
        turn_assignments=assignments,
        judgements=judgements,
        topic_scores=topic_scores,
        meta=meta,
    )
