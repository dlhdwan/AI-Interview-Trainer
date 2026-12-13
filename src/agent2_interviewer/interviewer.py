"""Bộ điều phối từng lượt của Agent 2: gọi LLM, để luật ép quyết định, trả câu hỏi kế tiếp.

Mỗi lượt `respond` gọi LLM một lần để đánh giá sơ bộ và đề xuất câu hỏi, rồi `src/interview_flow.py`
quyết định thật (hỏi vặn, câu chính, chuyển giai đoạn hoặc kết thúc). Khi quyết định khớp đề xuất,
câu hỏi là câu LLM vừa viết. Khi chuyển giai đoạn hoặc luật ép khác đề xuất, gọi LLM lần hai để
viết câu cho đúng quyết định. Câu seed chỉ là hướng hỏi tham khảo trong prompt, để câu mới nối mạch
với câu trả lời trước; riêng câu mở đầu buổi (`start`) dùng nguyên văn seed và không gọi LLM.

Hàm của module này không sửa state đầu vào. Lỗi ở bất kỳ bước nào thì raise và người gọi giữ state
cũ (lượt vẫn đang chờ). Không có câu hỏi dự phòng cứng.

Chỉ dùng dữ liệu công khai: module này không import vùng niêm phong, Agent 1, worker hay retriever.
Log chỉ chứa ID phiên và số liệu kỹ thuật, không chứa câu hỏi, câu trả lời hay prompt.
"""

import logging
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from pydantic import BaseModel

from src.agent2_interviewer.prompts import (
    PROMPT_VERSIONS,
    ForcedQuestionSpec,
    build_forced_question_prompt,
    build_turn_prompt,
)
from src.agent2_interviewer.schemas import (
    ForcedQuestion,
    InterviewerDecision,
    decision_violations,
    question_violations,
    to_preliminary_assessment,
)
from src.core.config import Settings, get_settings
from src.core.errors import InputValidationError, InterviewFlowError, LLMOutputError
from src.interview_flow import (
    EndDecision,
    EndReason,
    FlowLimits,
    NextMainDecision,
    ProbeDecision,
    StageChangeDecision,
    _check_state_matches_plan,
    apply_decision,
    decide_next,
    language_for_stage,
    record_answer,
    start_interview,
    uncovered_jd_requirement_ids,
)
from src.ports.llm import LLMClient, LLMMessage
from src.schemas.public import (
    InterviewTurn,
    IsolatedInterviewSessionState,
    Language,
    PublicInterviewPlan,
    Stage,
    TopicPublic,
)

logger = logging.getLogger(__name__)

# Khớp trần `InterviewTurn.answer_raw`.
MAX_ANSWER_CHARS: Final = 4000
_DECISION_MAX_OUTPUT_TOKENS: Final = 800
_FORCED_MAX_OUTPUT_TOKENS: Final = 300
_MAX_REPORTED_VIOLATIONS: Final = 5
_TURN_ID_ATTEMPTS: Final = 100


@dataclass(frozen=True)
class InterviewStep:
    """Kết quả một bước: state mới cùng câu hỏi kế tiếp, hoặc lý do kết thúc."""

    state: IsolatedInterviewSessionState
    question_turn: InterviewTurn | None  # lượt hỏi mới (đã nằm cuối state.turns), None khi kết thúc
    language: Language | None  # ngôn ngữ câu hỏi, None khi kết thúc
    end_reason: EndReason | None  # khác None khi kết thúc
    forced: bool  # câu hỏi không lấy từ đề xuất của LLM ở lời gọi 1
    llm_calls: int

    def __post_init__(self) -> None:
        """Đúng một trong `question_turn` và `end_reason` khác None."""
        if (self.question_turn is None) == (self.end_reason is None):
            raise ValueError("InterviewStep cần đúng một trong question_turn hoặc end_reason.")


@dataclass
class _Tally:
    """Cộng dồn số lời gọi LLM, số lần thử lại và token (không giữ nội dung)."""

    calls: int = 0
    retries: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    model_id: str = ""
    used_forced_prompt: bool = False


@dataclass(frozen=True)
class _Chosen:
    """Câu hỏi được chọn cho lượt mới."""

    question: str
    topic_id: str | None
    forced: bool


def pick_next_topic(
    state: IsolatedInterviewSessionState, plan: PublicInterviewPlan, stage: Stage
) -> TopicPublic | None:
    """Chủ đề đầu tiên của `stage` (theo thứ tự kế hoạch) chưa có câu chính nào; hết thì None.

    Giai đoạn `jd_gap` chỉ hỏi bù nên bỏ qua chủ đề mà mọi yêu cầu JD của nó đã có câu trả lời (kể
    cả khi ứng viên nói không biết), để không hỏi lại điều vừa hỏi ở giai đoạn trước.
    """
    asked = {turn.topic_id for turn in state.turns if turn.kind == "main"}
    uncovered = set(uncovered_jd_requirement_ids(state))
    for topic in plan.topics:
        if topic.stage != stage or topic.topic_id in asked:
            continue
        required = topic.jd_requirement_ids
        if stage == "jd_gap" and required and uncovered.isdisjoint(required):
            continue
        return topic
    return None


def _retry_messages(parsed: BaseModel, violations: Sequence[str]) -> list[LLMMessage]:
    """Lượt `assistant` (đầu ra cũ) và lượt `user` liệt kê vi phạm để LLM sửa."""
    listed = "\n".join(f"- {item}" for item in violations[:_MAX_REPORTED_VIOLATIONS])
    feedback = "Đầu ra vừa rồi vi phạm các điểm sau. Hãy sửa và trả lại toàn bộ:\n" + listed
    return [
        LLMMessage(role="assistant", content=parsed.model_dump_json()),
        LLMMessage(role="user", content=feedback),
    ]


def _seed_is_usable(
    seed_stage: Stage,
    target_stage: Stage,
    technical_language: Language,
    hr_language: Language,
) -> bool:
    """Seed dùng làm hướng hỏi được khi ngôn ngữ nó được viết khớp ngôn ngữ của giai đoạn đích.

    Agent 1 viết mọi seed theo `language_for_stage` của giai đoạn mà seed thuộc về (phần HR theo
    `hr_language`, còn lại theo `technical_language`). Seed của một chủ đề hay của một giai đoạn
    chỉ dùng cho đúng giai đoạn đó nên thường luôn khớp; phép kiểm giữ lại để không hỏi nhầm ngôn
    ngữ nếu có seed của giai đoạn khác lọt vào.
    """
    return language_for_stage(seed_stage, technical_language, hr_language) == language_for_stage(
        target_stage, technical_language, hr_language
    )


class Interviewer:
    """Điều phối phỏng vấn của Agent 2; không giữ state phiên (state truyền vào từng lời gọi)."""

    def __init__(
        self,
        llm: LLMClient,
        *,
        limits: FlowLimits,
        settings: Settings | None = None,
        new_turn_id: Callable[[], str] | None = None,
    ) -> None:
        self._llm = llm
        self._limits = limits
        self._settings = settings if settings is not None else get_settings()
        self._new_turn_id = new_turn_id if new_turn_id is not None else _default_turn_id

    def start(
        self, state: IsolatedInterviewSessionState, plan: PublicInterviewPlan, *, now: datetime
    ) -> InterviewStep:
        """Bắt đầu phiên: hỏi câu seed của giai đoạn 1, không gọi LLM."""
        started_state, decision = start_interview(state, plan, now=now)
        if decision.seed_question is None:
            raise InterviewFlowError("Giai đoạn đầu thiếu câu seed.")
        topic = pick_next_topic(started_state, plan, decision.stage)
        new_state = apply_decision(
            started_state,
            plan,
            decision,
            turn_id=self._fresh_turn_id(started_state),
            question=decision.seed_question,
            now=now,
            topic_id=topic.topic_id if topic else None,
        )
        return InterviewStep(
            state=new_state,
            question_turn=new_state.turns[-1],
            language=decision.language,
            end_reason=None,
            forced=False,
            llm_calls=0,
        )

    async def respond(
        self,
        state: IsolatedInterviewSessionState,
        plan: PublicInterviewPlan,
        *,
        turn_id: str,
        answer: str,
        now: datetime,
    ) -> InterviewStep:
        """Xử lý câu trả lời của lượt đang chờ và trả câu hỏi kế tiếp (hoặc kết thúc).

        `answer` đã ẩn PII. Mọi lỗi đều raise, state đầu vào không đổi.
        """
        started = time.perf_counter()
        _check_ready(state, plan, turn_id=turn_id, answer=answer, now=now)
        tally = _Tally()
        next_topic = pick_next_topic(state, plan, state.current_stage)
        decision = await self._request_decision(state, plan, answer, next_topic, tally)
        assessment, dropped = to_preliminary_assessment(decision, plan)
        recorded = record_answer(
            state, plan, turn_id=turn_id, answer_raw=answer, assessment=assessment, now=now
        )
        flow = decide_next(recorded, plan, assessment, now=now, limits=self._limits)
        if isinstance(flow, EndDecision):
            step = InterviewStep(
                state=recorded,
                question_turn=None,
                language=None,
                end_reason=flow.reason,
                forced=False,
                llm_calls=tally.calls,
            )
            self._log(step, flow.action, flow.reason, dropped, tally, started)
            return step
        chosen = await self._choose_question(recorded, plan, flow, decision, next_topic, tally)
        new_state = apply_decision(
            recorded,
            plan,
            flow,
            turn_id=self._fresh_turn_id(recorded),
            question=chosen.question.strip(),
            now=now,
            topic_id=chosen.topic_id,
        )
        step = InterviewStep(
            state=new_state,
            question_turn=new_state.turns[-1],
            language=flow.language,
            end_reason=None,
            forced=chosen.forced,
            llm_calls=tally.calls,
        )
        self._log(step, flow.action, None, dropped, tally, started)
        return step

    def _fresh_turn_id(self, state: IsolatedInterviewSessionState) -> str:
        """Mã lượt mới chưa có trong `state` (bộ sinh tiêm vào có thể trùng mã cũ)."""
        used = {turn.turn_id for turn in state.turns}
        for _ in range(_TURN_ID_ATTEMPTS):
            candidate = self._new_turn_id()
            if candidate not in used:
                return candidate
        raise InterviewFlowError("Không sinh được turn_id mới chưa dùng.")

    async def _request_decision(
        self,
        state: IsolatedInterviewSessionState,
        plan: PublicInterviewPlan,
        answer: str,
        next_topic: TopicPublic | None,
        tally: _Tally,
    ) -> InterviewerDecision:
        """Lời gọi 1: đánh giá sơ bộ và đề xuất câu hỏi (có thử lại khi vi phạm ngữ nghĩa)."""
        system, messages = build_turn_prompt(
            plan, state, answer, limits=self._limits, next_topic=next_topic
        )
        return await self._generate(
            system,
            messages,
            InterviewerDecision,
            decision_violations,
            _DECISION_MAX_OUTPUT_TOKENS,
            tally,
        )

    async def _generate[T: BaseModel](
        self,
        system: str,
        messages: list[LLMMessage],
        output_type: type[T],
        violations_of: Callable[[T], list[str]],
        max_output_tokens: int,
        tally: _Tally,
    ) -> T:
        """Gọi LLM; vi phạm ngữ nghĩa thì thử lại tối đa `interviewer_semantic_retries` lần."""
        retries = self._settings.interviewer_semantic_retries
        current = list(messages)
        for attempt in range(retries + 1):
            result = await self._llm.generate_structured(
                role="interviewer",
                system=system,
                messages=current,
                output_type=output_type,
                max_output_tokens=max_output_tokens,
            )
            tally.calls += 1
            tally.input_tokens += result.usage.input_tokens
            tally.output_tokens += result.usage.output_tokens
            tally.cached_tokens += result.usage.cached_input_tokens
            tally.model_id = result.model_id
            violations = violations_of(result.parsed)
            if not violations:
                return result.parsed
            if attempt == retries:
                raise LLMOutputError(
                    f"Đầu ra của Agent 2 vẫn vi phạm {len(violations)} điều sau "
                    f"{retries + 1} lần gọi."
                )
            tally.retries += 1
            current = [*current, *_retry_messages(result.parsed, violations)]
        raise AssertionError("unreachable")  # vòng lặp luôn return hoặc raise

    async def _choose_question(
        self,
        recorded: IsolatedInterviewSessionState,
        plan: PublicInterviewPlan,
        flow: ProbeDecision | NextMainDecision | StageChangeDecision,
        decision: InterviewerDecision,
        next_topic: TopicPublic | None,
        tally: _Tally,
    ) -> _Chosen:
        """Chọn câu hỏi hiển thị khớp quyết định của luật (xem docstring module)."""
        if isinstance(flow, ProbeDecision):
            return _Chosen(decision.question, None, forced=False)
        if isinstance(flow, NextMainDecision) and decision.action == "next_main":
            # Prompt của lời gọi 1 đã có chủ đề gợi ý và hướng hỏi nên dùng thẳng câu LLM viết.
            return _Chosen(
                decision.question, next_topic.topic_id if next_topic else None, forced=False
            )
        # Bị ép: nhờ LLM viết câu theo quyết định đã ép, kèm câu seed dùng được làm hướng hỏi.
        if isinstance(flow, StageChangeDecision):
            stage, from_stage = flow.to_stage, flow.from_stage
        else:
            stage, from_stage = flow.stage, None
        topic = pick_next_topic(recorded, plan, stage)
        # Seed chủ đề cụ thể hơn nên đi trước; `flow.seed_question` là seed chung của giai đoạn.
        candidates = (
            (topic.seed_question if topic else None, topic.stage if topic else stage),
            (flow.seed_question, stage),
        )
        reference_seed: str | None = None
        for seed, seed_stage in candidates:
            if (
                seed
                and seed.strip()
                and _seed_is_usable(
                    seed_stage, stage, recorded.technical_language, recorded.hr_language
                )
            ):
                reference_seed = seed.strip()
                break
        spec = ForcedQuestionSpec(
            stage=stage,
            language=flow.language,
            from_stage=from_stage,
            topic=topic,
            target_jd_requirement_ids=list(flow.target_jd_requirement_ids),
            reference_seed=reference_seed,
        )
        system, messages = build_forced_question_prompt(plan, recorded, spec)
        tally.used_forced_prompt = True
        forced = await self._generate(
            system,
            messages,
            ForcedQuestion,
            lambda item: question_violations(item.question),
            _FORCED_MAX_OUTPUT_TOKENS,
            tally,
        )
        return _Chosen(forced.question, topic.topic_id if topic else None, forced=True)

    def _log(
        self,
        step: InterviewStep,
        action: str,
        end_reason: EndReason | None,
        dropped: int,
        tally: _Tally,
        started: float,
    ) -> None:
        """Một dòng log mỗi lượt: chỉ ID phiên và số liệu kỹ thuật."""
        version = PROMPT_VERSIONS["interviewer_turn"]
        if tally.used_forced_prompt:
            version += "+" + PROMPT_VERSIONS["interviewer_forced_question"]
        logger.info(
            "Agent 2 xong một lượt: action=%s, llm_calls=%d",
            action,
            tally.calls,
            extra={
                "session_id": step.state.session_id,
                "action": action,
                "end_reason": end_reason,
                "forced": step.forced,
                "llm_calls": tally.calls,
                "retries": tally.retries,
                "dropped_jd_ids": dropped,
                "model_id": tally.model_id,
                "prompt_version": version,
                "input_tokens": tally.input_tokens,
                "output_tokens": tally.output_tokens,
                "cached_tokens": tally.cached_tokens,
                "latency_ms": int((time.perf_counter() - started) * 1000),
            },
        )


def _default_turn_id() -> str:
    """Mã lượt ngẫu nhiên 32 ký tự hex (khớp `TURN_ID_PATTERN`)."""
    return uuid.uuid4().hex


def _check_ready(
    state: IsolatedInterviewSessionState,
    plan: PublicInterviewPlan,
    *,
    turn_id: str,
    answer: str,
    now: datetime,
) -> None:
    """Kiểm sớm trước khi gọi LLM để khỏi tốn token khi yêu cầu sai.

    Dùng cùng lỗi `InterviewFlowError` như `record_answer`: state lệch plan, lượt chờ không khớp,
    hoặc thời điểm trả lời sớm hơn thời điểm hỏi.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise InterviewFlowError("Thời điểm `now` phải có múi giờ.")
    if state.started_at is None:
        raise InterviewFlowError("Phiên chưa bắt đầu.")
    _check_state_matches_plan(state, plan)
    pending = state.turns[-1] if state.turns else None
    if pending is None or pending.answer_raw is not None or pending.turn_id != turn_id:
        raise InterviewFlowError("Không có lượt đang chờ khớp với turn_id.")
    try:
        too_early = now < pending.asked_at
    except TypeError:
        raise InterviewFlowError("Mốc thời gian của lượt hỏi không so sánh được.") from None
    if too_early:
        raise InterviewFlowError("Thời điểm trả lời sớm hơn thời điểm hỏi.")
    if len(answer) > MAX_ANSWER_CHARS:
        raise InputValidationError(f"Câu trả lời dài quá {MAX_ANSWER_CHARS} ký tự.")
