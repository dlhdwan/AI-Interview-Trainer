"""Luật phỏng vấn thuần cho 6 giai đoạn của Agent 2: không LLM, không I/O, không đọc đồng hồ.

Mỗi lượt, code nhận state, kế hoạch công khai, đánh giá sơ bộ có kiểu của Agent 2 và thời điểm
`now` truyền vào, rồi trả về một quyết định có kiểu (hỏi xoáy, câu chính tiếp, chuyển giai đoạn
hoặc kết thúc). Các hàm cập nhật state luôn trả state mới (không sửa đầu vào) và dựng lại bằng
`model_validate` để validator của schema chạy lại sau mỗi bước.

Tiền điều kiện: `answer_raw` truyền vào đã đi qua `pii_redactor` (module này không tự ẩn PII).
Module này chỉ dùng kiểu công khai; không có dữ liệu rubric nào đi qua đây.
"""

import logging
from datetime import datetime, timedelta
from typing import Annotated, Final, Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from src.core.config import Settings, get_settings
from src.core.errors import InterviewFlowError
from src.schemas.public import (
    MAX_PROBES_PER_MAIN_QUESTION,
    UNSCORED_STAGES,
    InterviewTurn,
    IsolatedInterviewSessionState,
    JdRequirementId,
    Language,
    ProbeType,
    PublicInterviewPlan,
    Stage,
    TopicStatus,
)

logger = logging.getLogger(__name__)

STAGE_ORDER: Final[tuple[Stage, ...]] = get_args(Stage)
# Phần HR (giới thiệu + dự án, tình huống) hỏi theo `hr_language`; các giai đoạn còn lại (đào sâu
# dự án, skills, technical, jd_gap) hỏi theo `technical_language`. Hai công tắc độc lập nhau.
HR_STAGES: Final[frozenset[Stage]] = frozenset({"intro_project", "scenario"})

ProposedAction = Literal["probe", "next_main", "end_stage"]
EndReason = Literal["time_limit", "main_question_limit", "enough_signal", "all_stages_done"]

# Số câu chính chừa lại cho giai đoạn cuối (Tình huống) khi tính giới hạn của `jd_gap`.
_SCENARIO_RESERVE: Final = 1


# --- Kiểu dữ liệu của luật ---


class FlowLimits(BaseModel):
    """Giới hạn cứng của buổi phỏng vấn, đọc từ cấu hình."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_main_questions: int = Field(ge=1)
    time_limit: timedelta | None = None
    max_probes_per_main: int = Field(ge=0, le=MAX_PROBES_PER_MAIN_QUESTION)
    stage_main_budgets: dict[Stage, int]

    @model_validator(mode="after")
    def _check_time_and_budgets(self) -> Self:
        """Thời gian (nếu đặt) phải dương; ngân sách đủ 6 giai đoạn, mỗi giai đoạn ít nhất 1 câu."""
        if self.time_limit is not None and self.time_limit <= timedelta(0):
            raise ValueError("time_limit phải lớn hơn 0.")
        if set(self.stage_main_budgets) != set(STAGE_ORDER):
            raise ValueError("stage_main_budgets phải có đủ 6 giai đoạn.")
        if any(budget < 1 for budget in self.stage_main_budgets.values()):
            raise ValueError("Ngân sách câu chính của mỗi giai đoạn phải từ 1 trở lên.")
        return self

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> Self:
        """Dựng giới hạn từ `Settings`; không truyền thì dùng cấu hình dùng chung."""
        cfg = settings if settings is not None else get_settings()
        return cls(
            max_main_questions=cfg.max_main_questions,
            time_limit=(
                None
                if cfg.interview_time_limit_minutes is None
                else timedelta(minutes=cfg.interview_time_limit_minutes)
            ),
            max_probes_per_main=cfg.max_probes_per_question,
            stage_main_budgets={
                stage: getattr(cfg, f"stage_budget_{stage}") for stage in STAGE_ORDER
            },
        )


class PreliminaryAssessment(BaseModel):
    """Đánh giá sơ bộ của Agent 2 cho câu trả lời vừa rồi (chưa phải điểm chấm)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    topic_status: TopicStatus
    jd_requirements_answered: list[JdRequirementId] = Field(default_factory=list)
    proposed_action: ProposedAction
    probe_type: ProbeType | None = None

    @model_validator(mode="after")
    def _check_probe_and_ids(self) -> Self:
        """Hỏi xoáy bắt buộc có probe_type, hành động khác thì không; mã yêu cầu không trùng."""
        if self.proposed_action == "probe" and self.probe_type is None:
            raise ValueError("proposed_action='probe' bắt buộc có probe_type.")
        if self.proposed_action != "probe" and self.probe_type is not None:
            raise ValueError("probe_type chỉ hợp lệ khi proposed_action='probe'.")
        if len(self.jd_requirements_answered) != len(set(self.jd_requirements_answered)):
            raise ValueError("jd_requirements_answered bị trùng.")
        return self


class ProbeDecision(BaseModel):
    """Hỏi xoáy tiếp trên câu chính hiện tại."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: Literal["probe"] = "probe"
    stage: Stage
    topic_id: str | None
    main_question_index: int = Field(ge=1)
    probe_type: ProbeType
    language: Language


class NextMainDecision(BaseModel):
    """Hỏi câu chính tiếp theo trong cùng giai đoạn."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: Literal["next_main"] = "next_main"
    stage: Stage
    main_question_index: int = Field(ge=1)
    language: Language
    open_topic_ids: list[str]
    target_jd_requirement_ids: list[str]
    seed_question: str | None = None


class StageChangeDecision(BaseModel):
    """Chuyển sang giai đoạn mới (có thể bỏ qua `jd_gap`) và hỏi câu chính đầu tiên."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: Literal["change_stage"] = "change_stage"
    from_stage: Stage
    to_stage: Stage
    skipped_stages: list[Stage]
    main_question_index: int = Field(ge=1)
    language: Language
    seed_question: str | None
    open_topic_ids: list[str]
    target_jd_requirement_ids: list[str]


class EndDecision(BaseModel):
    """Kết thúc buổi phỏng vấn kèm lý do."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: Literal["end"] = "end"
    reason: EndReason


FlowDecision = Annotated[
    ProbeDecision | NextMainDecision | StageChangeDecision | EndDecision,
    Field(discriminator="action"),
]
AskDecision = ProbeDecision | NextMainDecision | StageChangeDecision


# --- Hàm kiểm tra nội bộ ---


def _require_aware(now: datetime) -> None:
    """Thời điểm truyền vào bắt buộc có múi giờ."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise InterviewFlowError("Thời điểm `now` phải có múi giờ.")


def _check_state_matches_plan(
    state: IsolatedInterviewSessionState, plan: PublicInterviewPlan
) -> None:
    """State và kế hoạch phải cùng ngôn ngữ, cùng tập chủ đề và cùng tập yêu cầu JD."""
    if state.technical_language != plan.technical_language:
        raise InterviewFlowError("State và kế hoạch khác ngôn ngữ kỹ thuật.")
    if state.hr_language != plan.hr_language:
        raise InterviewFlowError("State và kế hoạch khác ngôn ngữ phần HR.")
    if {item.topic_id for item in state.topic_progress} != {t.topic_id for t in plan.topics}:
        raise InterviewFlowError("Tập chủ đề của state lệch với kế hoạch.")
    if {item.jd_requirement_id for item in state.jd_coverage} != {
        req.id for req in plan.jd_requirements
    }:
        raise InterviewFlowError("Tập yêu cầu JD của state lệch với kế hoạch.")


def _pending_turn(state: IsolatedInterviewSessionState) -> InterviewTurn | None:
    """Lượt cuối nếu chưa có câu trả lời, ngược lại None."""
    if state.turns and state.turns[-1].answer_raw is None:
        return state.turns[-1]
    return None


def _validate_state(data: dict[str, object]) -> IsolatedInterviewSessionState:
    """Dựng lại state để validator chạy; lỗi bọc thành `InterviewFlowError` (không lộ giá trị)."""
    try:
        return IsolatedInterviewSessionState.model_validate(data)
    except ValidationError:
        raise InterviewFlowError("State phiên không hợp lệ sau khi cập nhật.") from None


# --- Hàm truy vấn thuần ---


def language_for_stage(
    stage: Stage, technical_language: Language, hr_language: Language
) -> Language:
    """Giai đoạn HR (1 và 6) theo `hr_language`; giai đoạn 2-5 theo `technical_language`."""
    return hr_language if stage in HR_STAGES else technical_language


def next_stage(stage: Stage) -> Stage | None:
    """Giai đoạn kế tiếp theo `STAGE_ORDER`; `scenario` trả None."""
    position = STAGE_ORDER.index(stage)
    return STAGE_ORDER[position + 1] if position + 1 < len(STAGE_ORDER) else None


def main_questions_in_stage(state: IsolatedInterviewSessionState, stage: Stage) -> int:
    """Số câu hỏi chính (không tính hỏi xoáy) đã hỏi ở `stage`."""
    return sum(1 for turn in state.turns if turn.kind == "main" and turn.stage == stage)


def uncovered_jd_requirement_ids(state: IsolatedInterviewSessionState) -> list[str]:
    """Mã yêu cầu JD chưa có lượt trả lời nào, giữ thứ tự `jd_coverage`."""
    return [entry.jd_requirement_id for entry in state.jd_coverage if not entry.covered]


def unclear_topic_ids(
    state: IsolatedInterviewSessionState,
    plan: PublicInterviewPlan,
    stage: Stage | None = None,
) -> list[str]:
    """Chủ đề còn 'unclear' theo thứ tự kế hoạch; `stage` khác None thì chỉ lấy chủ đề của stage."""
    unclear = {item.topic_id for item in state.topic_progress if item.status == "unclear"}
    return [
        topic.topic_id
        for topic in plan.topics
        if topic.topic_id in unclear and (stage is None or topic.stage == stage)
    ]


def scored_unclear_topic_ids(
    state: IsolatedInterviewSessionState, plan: PublicInterviewPlan
) -> list[str]:
    """Chủ đề 'unclear' thuộc giai đoạn có chấm điểm (chủ đề chưa từng hỏi vẫn được tính)."""
    return [
        topic_id
        for topic_id in unclear_topic_ids(state, plan)
        if _topic_stage(plan, topic_id) not in UNSCORED_STAGES
    ]


def _topic_stage(plan: PublicInterviewPlan, topic_id: str) -> Stage | None:
    """Giai đoạn của chủ đề trong kế hoạch (None nếu không có)."""
    for topic in plan.topics:
        if topic.topic_id == topic_id:
            return topic.stage
    return None


def has_enough_signal(state: IsolatedInterviewSessionState, plan: PublicInterviewPlan) -> bool:
    """Đủ tín hiệu để dừng sớm.

    Đúng khi đang ở `scenario`, câu chính cuối của `scenario` đã có trả lời, mọi yêu cầu JD đã
    phủ và không còn chủ đề chấm điểm nào 'unclear'.
    """
    if state.current_stage != "scenario":
        return False
    scenario_mains = [t for t in state.turns if t.kind == "main" and t.stage == "scenario"]
    if not scenario_mains or scenario_mains[-1].answer_raw is None:
        return False
    return not uncovered_jd_requirement_ids(state) and not scored_unclear_topic_ids(state, plan)


# --- Bắt đầu phiên ---


def start_interview(
    state: IsolatedInterviewSessionState, plan: PublicInterviewPlan, *, now: datetime
) -> tuple[IsolatedInterviewSessionState, NextMainDecision]:
    """Đặt `started_at` và trả quyết định hỏi câu chính đầu tiên (câu seed của giai đoạn 1)."""
    _require_aware(now)
    _check_state_matches_plan(state, plan)
    if state.turns or state.started_at is not None:
        raise InterviewFlowError("Phiên đã bắt đầu.")
    if state.current_stage != STAGE_ORDER[0]:
        raise InterviewFlowError("Phiên mới phải ở giai đoạn đầu tiên.")
    data = state.model_dump()
    data["started_at"] = now
    new_state = _validate_state(data)
    decision = NextMainDecision(
        stage=STAGE_ORDER[0],
        main_question_index=1,
        language=language_for_stage(STAGE_ORDER[0], state.technical_language, state.hr_language),
        seed_question=plan.stage_plan.goal_for(STAGE_ORDER[0]).seed_question,
        open_topic_ids=unclear_topic_ids(state, plan, STAGE_ORDER[0]),
        target_jd_requirement_ids=[],
    )
    return new_state, decision


# --- Ghi câu trả lời ---


def record_answer(
    state: IsolatedInterviewSessionState,
    plan: PublicInterviewPlan,
    *,
    turn_id: str,
    answer_raw: str,
    assessment: PreliminaryAssessment,
    now: datetime,
) -> IsolatedInterviewSessionState:
    """Ghi câu trả lời cho lượt đang chờ, cập nhật độ phủ JD và trạng thái chủ đề.

    Hết giờ vẫn ghi câu trả lời này; việc kết thúc do `decide_next` quyết định.
    """
    _require_aware(now)
    _check_state_matches_plan(state, plan)
    pending = _pending_turn(state)
    if pending is None or pending.turn_id != turn_id:
        raise InterviewFlowError("Không có lượt đang chờ khớp với turn_id.")
    try:
        too_early = now < pending.asked_at
    except TypeError:
        raise InterviewFlowError("Mốc thời gian của lượt hỏi không so sánh được.") from None
    if too_early:
        raise InterviewFlowError("Thời điểm trả lời sớm hơn thời điểm hỏi.")
    if pending.topic_id is not None and pending.topic_id not in {
        item.topic_id for item in state.topic_progress
    }:
        raise InterviewFlowError("Chủ đề của lượt không có trong topic_progress.")

    covered_ids = _accepted_requirement_ids(state, answer_raw, assessment)
    data = state.model_dump()
    turn_data = data["turns"][-1]
    turn_data["answer_raw"] = answer_raw
    turn_data["answered_at"] = now
    turn_data["jd_requirement_ids_answered"] = covered_ids
    for entry in data["jd_coverage"]:
        if entry["jd_requirement_id"] in covered_ids and turn_id not in entry["answered_turn_ids"]:
            entry["answered_turn_ids"].append(turn_id)
    if pending.topic_id is not None:
        for item in data["topic_progress"]:
            if item["topic_id"] == pending.topic_id:
                item["status"] = assessment.topic_status
    return _validate_state(data)


def _accepted_requirement_ids(
    state: IsolatedInterviewSessionState, answer_raw: str, assessment: PreliminaryAssessment
) -> list[str]:
    """Mã yêu cầu JD được ghi nhận: bỏ mã không có trong kế hoạch; trả lời rỗng thì không phủ gì."""
    if not answer_raw.strip():
        return []
    known = {entry.jd_requirement_id for entry in state.jd_coverage}
    accepted = [rid for rid in assessment.jd_requirements_answered if rid in known]
    dropped = len(assessment.jd_requirements_answered) - len(accepted)
    if dropped:
        logger.warning(
            "Bỏ %d mã yêu cầu JD không có trong kế hoạch (session_id=%s).",
            dropped,
            state.session_id,
        )
    return accepted


# --- Quyết định bước tiếp theo ---


def decide_next(
    state: IsolatedInterviewSessionState,
    plan: PublicInterviewPlan,
    assessment: PreliminaryAssessment,
    *,
    now: datetime,
    limits: FlowLimits,
) -> FlowDecision:
    """Quyết định bước kế tiếp sau khi đã `record_answer`.

    Thứ tự ưu tiên: trần thời gian > trần tổng câu chính > đủ tín hiệu > hỏi xoáy > câu chính
    tiếp > chuyển giai đoạn.
    """
    _require_aware(now)
    _check_state_matches_plan(state, plan)
    if state.started_at is None or not state.turns:
        raise InterviewFlowError("Phiên chưa bắt đầu hoặc chưa có lượt nào.")
    if _pending_turn(state) is not None:
        raise InterviewFlowError("Lượt cuối chưa có câu trả lời.")

    probe_allowed = (
        assessment.proposed_action == "probe"
        and state.probes_on_current_main < limits.max_probes_per_main
    )
    ended = _check_end_conditions(state, plan, now, limits, probe_allowed=probe_allowed)
    if ended is not None:
        return ended
    if probe_allowed and assessment.probe_type is not None:
        return _build_probe(state, assessment.probe_type)

    action = _effective_action(state, assessment, limits)
    if action == "next_main":
        return _build_next_main(state, plan)
    return _resolve_stage_end(state, plan, limits)


def _check_end_conditions(
    state: IsolatedInterviewSessionState,
    plan: PublicInterviewPlan,
    now: datetime,
    limits: FlowLimits,
    *,
    probe_allowed: bool,
) -> EndDecision | None:
    """Kiểm trần thời gian, trần tổng câu chính và đủ tín hiệu theo thứ tự ưu tiên."""
    if (
        limits.time_limit is not None
        and state.started_at is not None
        and now - state.started_at >= limits.time_limit
    ):
        return EndDecision(reason="time_limit")
    if state.main_questions_asked >= limits.max_main_questions and not probe_allowed:
        return EndDecision(reason="main_question_limit")
    if has_enough_signal(state, plan):
        return EndDecision(reason="enough_signal")
    return None


def _build_probe(state: IsolatedInterviewSessionState, probe_type: ProbeType) -> ProbeDecision:
    """Hỏi xoáy trên câu chính hiện tại (cùng stage, chủ đề và chỉ số)."""
    last = state.turns[-1]
    return ProbeDecision(
        stage=last.stage,
        topic_id=last.topic_id,
        main_question_index=last.main_question_index,
        probe_type=probe_type,
        language=language_for_stage(last.stage, state.technical_language, state.hr_language),
    )


def _jd_gap_has_room(state: IsolatedInterviewSessionState, limits: FlowLimits) -> bool:
    """Còn chỗ hỏi bù JD: còn yêu cầu chưa phủ và vẫn chừa câu chính cho `scenario`."""
    reserved_limit = limits.max_main_questions - _SCENARIO_RESERVE
    return bool(uncovered_jd_requirement_ids(state)) and state.main_questions_asked < reserved_limit


def _stage_exhausted(state: IsolatedInterviewSessionState, limits: FlowLimits) -> bool:
    """Giai đoạn hiện tại hết ngân sách câu chính (với `jd_gap`: hết yêu cầu hoặc hết chỗ)."""
    stage = state.current_stage
    if main_questions_in_stage(state, stage) >= limits.stage_main_budgets[stage]:
        return True
    return stage == "jd_gap" and not _jd_gap_has_room(state, limits)


def _effective_action(
    state: IsolatedInterviewSessionState, assessment: PreliminaryAssessment, limits: FlowLimits
) -> Literal["next_main", "end_stage"]:
    """Hành động thực tế khi không hỏi xoáy: hỏi xoáy bị chặn coi như câu chính mới.

    Câu chính mới bị đổi thành kết thúc giai đoạn khi giai đoạn đã hết ngân sách.
    """
    if assessment.proposed_action == "end_stage":
        return "end_stage"
    return "end_stage" if _stage_exhausted(state, limits) else "next_main"


def _resolve_stage_end(
    state: IsolatedInterviewSessionState, plan: PublicInterviewPlan, limits: FlowLimits
) -> EndDecision | StageChangeDecision:
    """Rời giai đoạn hiện tại: kết thúc ở `scenario`, bỏ qua `jd_gap` khi không cần."""
    current = state.current_stage
    target = next_stage(current)
    if target is None:
        return EndDecision(reason="all_stages_done")
    if target == "jd_gap" and not _jd_gap_has_room(state, limits):
        return _build_stage_change(state, plan, "scenario", skipped=["jd_gap"])
    return _build_stage_change(state, plan, target, skipped=[])


def _build_next_main(
    state: IsolatedInterviewSessionState, plan: PublicInterviewPlan
) -> NextMainDecision:
    """Câu chính tiếp theo trong giai đoạn hiện tại."""
    stage = state.current_stage
    return NextMainDecision(
        stage=stage,
        main_question_index=state.main_questions_asked + 1,
        language=language_for_stage(stage, state.technical_language, state.hr_language),
        open_topic_ids=unclear_topic_ids(state, plan, stage),
        target_jd_requirement_ids=_target_jd_ids(state, stage),
    )


def _build_stage_change(
    state: IsolatedInterviewSessionState,
    plan: PublicInterviewPlan,
    to_stage: Stage,
    *,
    skipped: list[Stage],
) -> StageChangeDecision:
    """Chuyển sang `to_stage`, kèm câu seed và dữ liệu công khai của giai đoạn mới."""
    return StageChangeDecision(
        from_stage=state.current_stage,
        to_stage=to_stage,
        skipped_stages=skipped,
        main_question_index=state.main_questions_asked + 1,
        language=language_for_stage(to_stage, state.technical_language, state.hr_language),
        seed_question=plan.stage_plan.goal_for(to_stage).seed_question,
        open_topic_ids=unclear_topic_ids(state, plan, to_stage),
        target_jd_requirement_ids=_target_jd_ids(state, to_stage),
    )


def _target_jd_ids(state: IsolatedInterviewSessionState, stage: Stage) -> list[str]:
    """Yêu cầu JD cần nhắm tới: chỉ ở `jd_gap` mới khác rỗng."""
    return uncovered_jd_requirement_ids(state) if stage == "jd_gap" else []


# --- Áp quyết định: thêm lượt hỏi mới ---


def apply_decision(
    state: IsolatedInterviewSessionState,
    plan: PublicInterviewPlan,
    decision: AskDecision,
    *,
    turn_id: str,
    question: str,
    now: datetime,
    topic_id: str | None = None,
) -> IsolatedInterviewSessionState:
    """Áp quyết định hỏi: thêm một lượt mới (và đổi giai đoạn nếu là `StageChangeDecision`)."""
    _require_aware(now)
    _check_state_matches_plan(state, plan)
    if not isinstance(decision, ProbeDecision | NextMainDecision | StageChangeDecision):
        raise InterviewFlowError("Quyết định này không tạo lượt hỏi mới.")
    if state.started_at is None:
        raise InterviewFlowError("Phiên chưa bắt đầu.")
    if _pending_turn(state) is not None:
        raise InterviewFlowError("Còn lượt chờ chưa trả lời.")

    if isinstance(decision, ProbeDecision):
        turn = _probe_turn_data(state, decision, topic_id)
    else:
        turn = _main_turn_data(state, plan, decision, topic_id)
    turn.update({"turn_id": turn_id, "question": question, "asked_at": now})

    data = state.model_dump()
    if isinstance(decision, StageChangeDecision):
        data["current_stage"] = decision.to_stage
    data["turns"].append(turn)
    return _validate_state(data)


def _probe_turn_data(
    state: IsolatedInterviewSessionState, decision: ProbeDecision, topic_id: str | None
) -> dict[str, object]:
    """Dữ liệu lượt hỏi xoáy; kiểm decision còn khớp state."""
    if decision.stage != state.current_stage:
        raise InterviewFlowError("Quyết định hỏi xoáy lệch giai đoạn với state.")
    if decision.main_question_index != state.main_questions_asked:
        raise InterviewFlowError("Quyết định hỏi xoáy lệch chỉ số câu chính với state.")
    if topic_id is not None and topic_id != decision.topic_id:
        raise InterviewFlowError("topic_id không khớp với quyết định hỏi xoáy.")
    return {
        "kind": "probe",
        "stage": decision.stage,
        "topic_id": decision.topic_id,
        "main_question_index": decision.main_question_index,
        "probe_type": decision.probe_type,
    }


def _main_turn_data(
    state: IsolatedInterviewSessionState,
    plan: PublicInterviewPlan,
    decision: NextMainDecision | StageChangeDecision,
    topic_id: str | None,
) -> dict[str, object]:
    """Dữ liệu lượt câu chính; kiểm decision còn khớp state và chủ đề thuộc đúng giai đoạn."""
    if isinstance(decision, StageChangeDecision):
        stage, origin = decision.to_stage, decision.from_stage
    else:
        stage, origin = decision.stage, decision.stage
    if origin != state.current_stage:
        raise InterviewFlowError("Quyết định lệch giai đoạn với state.")
    if decision.main_question_index != state.main_questions_asked + 1:
        raise InterviewFlowError("Quyết định lệch chỉ số câu chính với state.")
    if topic_id is not None and _topic_stage(plan, topic_id) != stage:
        raise InterviewFlowError("topic_id không có trong kế hoạch hoặc thuộc giai đoạn khác.")
    return {
        "kind": "main",
        "stage": stage,
        "topic_id": topic_id,
        "main_question_index": decision.main_question_index,
    }
