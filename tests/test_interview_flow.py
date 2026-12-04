"""Unit tests cho bộ luật phỏng vấn thuần trong `src.interview_flow`."""

import ast
import json
import traceback
from datetime import UTC, datetime, timedelta
from typing import get_args

import pytest
from pydantic import BaseModel, ValidationError

from src.core.config import PROJECT_ROOT, Settings, get_settings
from src.core.errors import InterviewFlowError, SessionConflictError
from src.interview_flow import (
    HR_STAGES,
    STAGE_ORDER,
    EndDecision,
    FlowLimits,
    NextMainDecision,
    PreliminaryAssessment,
    ProbeDecision,
    StageChangeDecision,
    apply_decision,
    decide_next,
    has_enough_signal,
    language_for_stage,
    main_questions_in_stage,
    next_stage,
    record_answer,
    scored_unclear_topic_ids,
    start_interview,
    unclear_topic_ids,
    uncovered_jd_requirement_ids,
)
from src.schemas.public import (
    IsolatedInterviewSessionState,
    JdRequirement,
    Language,
    ProbeType,
    PublicInterviewPlan,
    Stage,
    StageGoal,
    StagePlan,
    TopicPublic,
    TopicStatus,
    Transcript,
)

NOW0 = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)

_RUBRIC_FORBIDDEN_FIELDS: frozenset[str] = frozenset(
    {
        "must_have_keys",
        "red_flags",
        "core_technical_truth",
        "common_misconceptions_traps",
        "penalty",
        "points",
        "trap",
        "criteria",
    }
)


def _step_clock(step: int) -> datetime:
    """Tạo mốc thời gian tăng đều theo số bước để tránh chạm trần 30 phút ngoài ý muốn."""
    return NOW0 + timedelta(seconds=step * 10)


def _make_plan(
    technical_language: Language = "vi",
    hr_language: Language = "en",
    *,
    extra_topics: list[TopicPublic] | None = None,
    extra_jd_requirements: list[JdRequirement] | None = None,
) -> PublicInterviewPlan:
    """Tạo PublicInterviewPlan giả với 2 yêu cầu JD (R1, R2) và các chủ đề T0..T3."""
    jd_reqs = [
        JdRequirement(
            id="R1",
            summary="Nắm chắc phân tách dữ liệu train/test để tránh rò rỉ dữ liệu.",
            evidence="Có kinh nghiệm xây dựng pipeline tiền xử lý dữ liệu sạch.",
            topic="ML_Fundamentals",
            difficulty_tier="fundamental",
            importance="must",
        ),
        JdRequirement(
            id="R2",
            summary="Hiểu cách đánh giá và cải thiện hệ thống RAG kết hợp tìm kiếm.",
            evidence="Từng triển khai và đánh giá mô hình truy xuất văn bản.",
            topic="GenAI_RAG_Agents",
            difficulty_tier="advanced",
            importance="must",
        ),
    ]
    if extra_jd_requirements:
        jd_reqs.extend(extra_jd_requirements)

    topics = [
        TopicPublic(
            topic_id="T0",
            name="Giới thiệu bản thân và tổng quan dự án",
            stage="intro_project",
            difficulty_tier=None,
            jd_requirement_ids=[],
            seed_question="Could you briefly introduce yourself and your recent AI project?",
            probe_hints=["Hỏi thêm về vai trò cụ thể của ứng viên trong dự án."],
        ),
        TopicPublic(
            topic_id="T1",
            name="Quy trình xử lý dữ liệu và tránh leakage trong dự án",
            stage="project_deep_dive",
            difficulty_tier="fundamental",
            jd_requirement_ids=["R1"],
            seed_question=None,
            probe_hints=["Kiểm tra thời điểm chuẩn hóa đặc trưng và chia tập dữ liệu."],
        ),
        TopicPublic(
            topic_id="T2",
            name="Kiến trúc truy xuất thông tin RAG",
            stage="technical",
            difficulty_tier="advanced",
            jd_requirement_ids=["R2"],
            seed_question="Vì sao hệ thống RAG cần kết hợp tìm kiếm dày và tìm kiếm thưa?",
            probe_hints=["Hỏi sâu về cơ chế xếp hạng lại kết quả truy xuất."],
        ),
        TopicPublic(
            topic_id="T3",
            name="Kỹ năng debug huấn luyện PyTorch",
            stage="skills",
            difficulty_tier="fundamental",
            jd_requirement_ids=[],
            seed_question=None,
            probe_hints=["Kiểm tra cách phát hiện gradient biến mất hoặc phát nổ."],
        ),
    ]
    if extra_topics:
        topics.extend(extra_topics)

    stage_plan = StagePlan(
        goals=[
            StageGoal(
                stage="intro_project",
                objective="Giới thiệu bản thân và tổng quan dự án bằng tiếng Anh.",
                seed_question="Could you introduce yourself and summarize your main project?",
            ),
            StageGoal(
                stage="project_deep_dive",
                objective="Đào sâu thiết kế dữ liệu, mô hình và đánh giá dự án.",
                seed_question=None,
            ),
            StageGoal(
                stage="skills",
                objective="Kiểm tra các kỹ năng ứng viên liệt kê trong hồ sơ.",
                seed_question="Bạn dùng công cụ gì để theo dõi và gỡ lỗi khi huấn luyện?",
            ),
            StageGoal(
                stage="technical",
                objective="Kiểm tra kiến thức nền tảng và chuyên sâu theo JD.",
                seed_question=None,
            ),
            StageGoal(
                stage="jd_gap",
                objective="Hỏi bổ sung các yêu cầu JD chưa được trả lời.",
                seed_question=None,
            ),
            StageGoal(
                stage="scenario",
                objective="Đánh giá cách xử lý tình huống triển khai thực tế.",
                seed_question="Dữ liệu bị trôi phân phối trên production, bạn xử lý thế nào?",
            ),
        ],
        projects=["Hệ thống phân loại tài liệu nội bộ dùng mô hình nhẹ."],
        skills=["PyTorch", "scikit-learn"],
    )

    return PublicInterviewPlan(
        technical_language=technical_language,
        hr_language=hr_language,
        jd_requirements=jd_reqs,
        stage_plan=stage_plan,
        topics=topics,
        glossary=["PyTorch", "RAG"],
    )


def _make_limits(**overrides: object) -> FlowLimits:
    """Tạo FlowLimits mặc định cho test (1/2/2/3/2/1, tổng 10 câu, 30 phút, 2 probe)."""
    payload: dict[str, object] = {
        "max_main_questions": 10,
        "time_limit": timedelta(minutes=30),
        "max_probes_per_main": 2,
        "stage_main_budgets": {
            "intro_project": 1,
            "project_deep_dive": 2,
            "skills": 2,
            "technical": 3,
            "jd_gap": 2,
            "scenario": 1,
        },
    }
    payload.update(overrides)
    return FlowLimits.model_validate(payload)


def _first_topic_for_stage(plan: PublicInterviewPlan, stage: Stage) -> str | None:
    """Tìm topic_id đầu tiên trong plan thuộc giai đoạn cho trước (None nếu không có)."""
    for topic in plan.topics:
        if topic.stage == stage:
            return topic.topic_id
    return None


def _start_and_ask_first(
    plan: PublicInterviewPlan,
    *,
    session_id: str = "sess_01",
    topic_id: str | None = "T0",
) -> tuple[IsolatedInterviewSessionState, NextMainDecision, int]:
    """Khởi tạo state từ plan, gọi start_interview và áp dụng câu hỏi chính đầu tiên."""
    raw_state = IsolatedInterviewSessionState.from_plan(session_id, plan)
    started_state, first_decision = start_interview(raw_state, plan, now=NOW0)
    asked_state = apply_decision(
        started_state,
        plan,
        first_decision,
        turn_id="turn_1",
        question=first_decision.seed_question or "Please introduce yourself and your project.",
        now=_step_clock(1),
        topic_id=topic_id,
    )
    return asked_state, first_decision, 2


def _advance_to_stage(
    plan: PublicInterviewPlan,
    target_stage: Stage,
    limits: FlowLimits,
    *,
    cover_r1: bool = False,
    cover_r2: bool = False,
    topic_statuses: TopicStatus = "unclear",
    session_id: str = "sess_01",
) -> tuple[IsolatedInterviewSessionState, int]:
    """Chạy luồng thật qua các giai đoạn cho tới khi mở câu chính đầu của `target_stage`.

    Trả về `(state_đang_chờ_trả_lời_câu_đầu_của_target_stage, step_tiếp_theo)`.
    """
    state, _, step = _start_and_ask_first(plan, session_id=session_id, topic_id="T0")
    turn_counter = 2

    while True:
        last_turn = state.turns[-1]
        jd_answered: list[str] = []
        if last_turn.stage == "project_deep_dive" and cover_r1 and not _is_jd_covered(state, "R1"):
            jd_answered.append("R1")
        if last_turn.stage == "technical" and cover_r2 and not _is_jd_covered(state, "R2"):
            jd_answered.append("R2")

        assessment = PreliminaryAssessment(
            topic_status=topic_statuses,
            jd_requirements_answered=jd_answered,
            proposed_action="next_main",
            probe_type=None,
        )
        state = record_answer(
            state,
            plan,
            turn_id=last_turn.turn_id,
            answer_raw="Ứng viên trả lời đầy đủ nội dung kỹ thuật của câu hỏi.",
            assessment=assessment,
            now=_step_clock(step),
        )
        step += 1

        decision = decide_next(state, plan, assessment, now=_step_clock(step), limits=limits)
        step += 1
        assert not isinstance(decision, EndDecision), f"Phiên kết thúc sớm trước {target_stage}"

        chosen_topic = (
            decision.topic_id
            if isinstance(decision, ProbeDecision)
            else _first_topic_for_stage(
                plan,
                decision.stage if isinstance(decision, NextMainDecision) else decision.to_stage,
            )
        )
        state = apply_decision(
            state,
            plan,
            decision,
            turn_id=f"turn_{turn_counter}",
            question=f"Câu hỏi phỏng vấn giả lập số {turn_counter}.",
            now=_step_clock(step),
            topic_id=chosen_topic,
        )
        turn_counter += 1
        step += 1

        if isinstance(decision, StageChangeDecision) and decision.to_stage == target_stage:
            return state, step


def _is_jd_covered(state: IsolatedInterviewSessionState, req_id: str) -> bool:
    """Kiểm tra nhanh một mã JD đã được phủ trong state chưa."""
    for entry in state.jd_coverage:
        if entry.jd_requirement_id == req_id:
            return entry.covered
    return False


# --- 1. Hằng số & lỗi nghiệp vụ ---


def test_constants_stage_order_and_hr_stages() -> None:
    """STAGE_ORDER giữ đúng 6 giai đoạn và HR_STAGES gồm intro_project và scenario."""
    assert get_args(Stage) == STAGE_ORDER
    assert STAGE_ORDER == (
        "intro_project",
        "project_deep_dive",
        "skills",
        "technical",
        "jd_gap",
        "scenario",
    )
    assert frozenset({"intro_project", "scenario"}) == HR_STAGES


def test_interview_flow_error_metadata() -> None:
    """InterviewFlowError kế thừa SessionConflictError với mã lỗi và HTTP 409."""
    assert issubclass(InterviewFlowError, SessionConflictError)
    err = InterviewFlowError("Thao tác sai thứ tự.")
    assert err.code == "interview_flow_error"
    assert err.http_status == 409


# --- 2. Hàm truy vấn thuần ---


@pytest.mark.parametrize(
    ("stage", "technical_language", "hr_language", "expected"),
    [
        (
            stage,
            tech_lang,
            hr_lang,
            hr_lang if stage in ("intro_project", "scenario") else tech_lang,
        )
        for tech_lang in ("vi", "en")
        for hr_lang in ("vi", "en")
        for stage in STAGE_ORDER
    ],
)
def test_language_for_stage(
    stage: Stage,
    technical_language: Language,
    hr_language: Language,
    expected: Language,
) -> None:
    """intro_project và scenario theo hr_language; các giai đoạn 2-5 theo technical_language."""
    assert language_for_stage(stage, technical_language, hr_language) == expected


def test_state_plan_hr_language_mismatch_raises_interview_flow_error() -> None:
    """Lệch hr_language giữa state và plan báo InterviewFlowError ở mọi hàm flow."""
    plan_en = _make_plan(technical_language="vi", hr_language="en")
    plan_vi = _make_plan(technical_language="vi", hr_language="vi")
    limits = _make_limits()
    raw = IsolatedInterviewSessionState.from_plan("sess_hr_mismatch", plan_en)

    with pytest.raises(InterviewFlowError):
        start_interview(raw, plan_vi, now=NOW0)

    started, first_dec = start_interview(raw, plan_en, now=NOW0)
    with pytest.raises(InterviewFlowError):
        apply_decision(
            started,
            plan_vi,
            first_dec,
            turn_id="turn_1",
            question="Please introduce yourself.",
            now=_step_clock(1),
            topic_id="T0",
        )

    asked = apply_decision(
        started,
        plan_en,
        first_dec,
        turn_id="turn_1",
        question="Please introduce yourself.",
        now=_step_clock(1),
        topic_id="T0",
    )
    assess = PreliminaryAssessment(topic_status="solid", proposed_action="next_main")
    with pytest.raises(InterviewFlowError):
        record_answer(
            asked,
            plan_vi,
            turn_id="turn_1",
            answer_raw="I built a RAG chatbot.",
            assessment=assess,
            now=_step_clock(2),
        )

    answered = record_answer(
        asked,
        plan_en,
        turn_id="turn_1",
        answer_raw="I built a RAG chatbot.",
        assessment=assess,
        now=_step_clock(2),
    )
    with pytest.raises(InterviewFlowError):
        decide_next(answered, plan_vi, assess, now=_step_clock(3), limits=limits)


def test_flow_decisions_use_hr_language_for_intro_and_scenario_and_tech_for_middle() -> None:
    """Quyết định flow chọn hr_language cho intro/scenario và technical_language cho 2-5."""
    plan = _make_plan(technical_language="en", hr_language="vi")
    limits = _make_limits()
    raw = IsolatedInterviewSessionState.from_plan("sess_2lang", plan)

    started, d_intro = start_interview(raw, plan, now=NOW0)
    assert d_intro.stage == "intro_project"
    assert d_intro.language == "vi"

    state = apply_decision(
        started,
        plan,
        d_intro,
        turn_id="turn_1",
        question="Hãy giới thiệu bản thân và dự án của bạn.",
        now=_step_clock(1),
        topic_id="T0",
    )
    assess_end = PreliminaryAssessment(topic_status="solid", proposed_action="end_stage")
    state = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw="Em làm chatbot RAG.",
        assessment=assess_end,
        now=_step_clock(2),
    )
    d_proj = decide_next(state, plan, assess_end, now=_step_clock(3), limits=limits)
    assert isinstance(d_proj, StageChangeDecision)
    assert d_proj.to_stage == "project_deep_dive"
    assert d_proj.language == "en"

    state = apply_decision(
        state,
        plan,
        d_proj,
        turn_id="turn_2",
        question="How did you split train and test data?",
        now=_step_clock(4),
        topic_id="T1",
    )
    assess_probe = PreliminaryAssessment(
        topic_status="weak",
        proposed_action="probe",
        probe_type="fundamental_drill_down",
    )
    state_p = record_answer(
        state,
        plan,
        turn_id="turn_2",
        answer_raw="I scaled before splitting.",
        assessment=assess_probe,
        now=_step_clock(5),
    )
    d_proj_probe = decide_next(state_p, plan, assess_probe, now=_step_clock(6), limits=limits)
    assert isinstance(d_proj_probe, ProbeDecision)
    assert d_proj_probe.stage == "project_deep_dive"
    assert d_proj_probe.language == "en"

    state_tech, step = _advance_to_stage(plan, "technical", limits, cover_r1=True)
    assess_tech_done = PreliminaryAssessment(
        topic_status="solid",
        jd_requirements_answered=["R2"],
        proposed_action="end_stage",
    )
    state_tech = record_answer(
        state_tech,
        plan,
        turn_id=state_tech.turns[-1].turn_id,
        answer_raw="I evaluated Recall@K and faithfulness.",
        assessment=assess_tech_done,
        now=_step_clock(step),
    )
    d_scen = decide_next(
        state_tech, plan, assess_tech_done, now=_step_clock(step + 1), limits=limits
    )
    assert isinstance(d_scen, StageChangeDecision)
    assert d_scen.to_stage == "scenario"
    assert d_scen.language == "vi"

    state_scen = apply_decision(
        state_tech,
        plan,
        d_scen,
        turn_id="turn_scen",
        question="Khi dữ liệu lệch phân phối trên production, bạn làm gì?",
        now=_step_clock(step + 2),
    )
    state_scen = record_answer(
        state_scen,
        plan,
        turn_id="turn_scen",
        answer_raw="Em sẽ theo dõi log.",
        assessment=assess_probe,
        now=_step_clock(step + 3),
    )
    d_scen_probe = decide_next(
        state_scen, plan, assess_probe, now=_step_clock(step + 4), limits=limits
    )
    assert isinstance(d_scen_probe, ProbeDecision)
    assert d_scen_probe.stage == "scenario"
    assert d_scen_probe.language == "vi"


def test_next_stage_sequence() -> None:
    """next_stage duyệt đúng thứ tự 6 bước và trả None tại scenario."""
    assert next_stage("intro_project") == "project_deep_dive"
    assert next_stage("project_deep_dive") == "skills"
    assert next_stage("skills") == "technical"
    assert next_stage("technical") == "jd_gap"
    assert next_stage("jd_gap") == "scenario"
    assert next_stage("scenario") is None


def test_main_questions_in_stage_ignores_probes_and_other_stages() -> None:
    """main_questions_in_stage chỉ đếm lượt main của đúng giai đoạn, bỏ qua probe."""
    plan = _make_plan()
    limits = _make_limits()
    state, _, step = _start_and_ask_first(plan, topic_id="T0")

    for idx in range(2):
        probe_assess = PreliminaryAssessment(
            topic_status="unclear",
            proposed_action="probe",
            probe_type="fundamental_drill_down",
        )
        state = record_answer(
            state,
            plan,
            turn_id=state.turns[-1].turn_id,
            answer_raw="Ứng viên trình bày thêm chi tiết.",
            assessment=probe_assess,
            now=_step_clock(step),
        )
        step += 1
        decision = decide_next(state, plan, probe_assess, now=_step_clock(step), limits=limits)
        step += 1
        assert isinstance(decision, ProbeDecision)
        state = apply_decision(
            state,
            plan,
            decision,
            turn_id=f"turn_p{idx + 1}",
            question="Câu hỏi xoáy thêm về dự án.",
            now=_step_clock(step),
        )
        step += 1

    next_assess = PreliminaryAssessment(topic_status="unclear", proposed_action="next_main")
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Ứng viên trả lời xong lượt hỏi xoáy thứ hai.",
        assessment=next_assess,
        now=_step_clock(step),
    )
    step += 1
    change_dec = decide_next(state, plan, next_assess, now=_step_clock(step), limits=limits)
    step += 1
    assert isinstance(change_dec, StageChangeDecision)
    state = apply_decision(
        state,
        plan,
        change_dec,
        turn_id="turn_main_2",
        question="How did you split train and test sets?",
        now=_step_clock(step),
        topic_id="T1",
    )

    assert main_questions_in_stage(state, "intro_project") == 1
    assert main_questions_in_stage(state, "project_deep_dive") == 1
    assert main_questions_in_stage(state, "technical") == 0


def test_uncovered_jd_requirement_ids_tracks_coverage_in_order() -> None:
    """uncovered_jd_requirement_ids giữ thứ tự plan và cập nhật khi từng yêu cầu được phủ."""
    plan = _make_plan()
    state, _, step = _start_and_ask_first(plan)
    assert uncovered_jd_requirement_ids(state) == ["R1", "R2"]

    state = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw="Ứng viên giải thích đúng cách chia tập train/test.",
        assessment=PreliminaryAssessment(
            topic_status="solid",
            jd_requirements_answered=["R1"],
            proposed_action="next_main",
        ),
        now=_step_clock(step),
    )
    assert uncovered_jd_requirement_ids(state) == ["R2"]


def test_unclear_topic_ids_filters_by_stage_and_preserves_plan_order() -> None:
    """unclear_topic_ids lọc đúng theo stage và giữ nguyên thứ tự chủ đề trong plan."""
    plan = _make_plan()
    state, _, step = _start_and_ask_first(plan, topic_id="T0")

    assert unclear_topic_ids(state, plan) == ["T0", "T1", "T2", "T3"]
    assert unclear_topic_ids(state, plan, stage="intro_project") == ["T0"]
    assert unclear_topic_ids(state, plan, stage="project_deep_dive") == ["T1"]
    assert unclear_topic_ids(state, plan, stage="technical") == ["T2"]
    assert unclear_topic_ids(state, plan, stage="skills") == ["T3"]
    assert unclear_topic_ids(state, plan, stage="scenario") == []

    answered = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw="Giới thiệu dự án rõ ràng.",
        assessment=PreliminaryAssessment(topic_status="solid", proposed_action="next_main"),
        now=_step_clock(step),
    )
    assert unclear_topic_ids(answered, plan) == ["T1", "T2", "T3"]
    assert unclear_topic_ids(answered, plan, stage="intro_project") == []


def test_scored_unclear_topic_ids_excludes_unscored_and_keeps_unasked() -> None:
    """scored_unclear_topic_ids bỏ chủ đề ở UNSCORED_STAGES và giữ chủ đề chưa từng hỏi."""
    plan = _make_plan()
    state = IsolatedInterviewSessionState.from_plan("sess_01", plan)

    assert scored_unclear_topic_ids(state, plan) == ["T1", "T2", "T3"]

    # Đánh dấu T0 vẫn unclear, T1 thành weak ở lượt hỏi tại project_deep_dive
    limits = _make_limits()
    state, step = _advance_to_stage(plan, "project_deep_dive", limits, topic_statuses="unclear")
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Ứng viên trả lời chưa vững về chia tập.",
        assessment=PreliminaryAssessment(topic_status="weak", proposed_action="next_main"),
        now=_step_clock(step),
    )
    assert scored_unclear_topic_ids(state, plan) == ["T2", "T3"]


def test_has_enough_signal_conditions() -> None:
    """has_enough_signal chỉ True khi scenario đã trả lời, phủ hết JD, hết chủ đề unclear."""
    plan = _make_plan()
    limits = _make_limits()

    # Đang ở technical dù đã phủ đủ vẫn False vì chưa tới scenario
    tech_state, _ = _advance_to_stage(
        plan, "technical", limits, cover_r1=True, topic_statuses="solid"
    )
    assert not has_enough_signal(tech_state, plan)

    # Tới scenario nhưng câu chính ở scenario chưa có câu trả lời -> False
    scenario_pending, step = _advance_to_stage(
        plan,
        "scenario",
        limits,
        cover_r1=True,
        cover_r2=True,
        topic_statuses="solid",
    )
    assert not has_enough_signal(scenario_pending, plan)

    # Trả lời câu chính ở scenario khi mọi JD phủ và T1..T3 đã solid (T0 vẫn unclear) -> True
    scenario_done = record_answer(
        scenario_pending,
        plan,
        turn_id=scenario_pending.turns[-1].turn_id,
        answer_raw="Ứng viên đề xuất theo dõi drift và tái huấn luyện định kỳ.",
        assessment=PreliminaryAssessment(topic_status="solid", proposed_action="end_stage"),
        now=_step_clock(step),
    )
    assert has_enough_signal(scenario_done, plan)


# --- 3. FlowLimits ---


def test_flow_limits_from_settings_custom() -> None:
    """FlowLimits.from_settings đọc đúng cấu hình tùy chỉnh từ đối tượng Settings."""
    settings = Settings(
        _env_file=None,
        max_main_questions=8,
        interview_time_limit_minutes=20,
        max_probes_per_question=1,
        stage_budget_technical=4,
    )
    limits = FlowLimits.from_settings(settings)

    assert limits.max_main_questions == 8
    assert limits.time_limit == timedelta(minutes=20)
    assert limits.max_probes_per_main == 1
    assert limits.stage_main_budgets == {
        "intro_project": 1,
        "project_deep_dive": 2,
        "skills": 2,
        "technical": 4,
        "jd_gap": 2,
        "scenario": 1,
    }


def test_flow_limits_from_settings_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """FlowLimits.from_settings() không đối số dùng giá trị mặc định của Settings."""
    for env_key in (
        "MAX_MAIN_QUESTIONS",
        "INTERVIEW_TIME_LIMIT_MINUTES",
        "MAX_PROBES_PER_QUESTION",
        "STAGE_BUDGET_INTRO_PROJECT",
        "STAGE_BUDGET_PROJECT_DEEP_DIVE",
        "STAGE_BUDGET_SKILLS",
        "STAGE_BUDGET_TECHNICAL",
        "STAGE_BUDGET_JD_GAP",
        "STAGE_BUDGET_SCENARIO",
    ):
        monkeypatch.delenv(env_key, raising=False)

    get_settings.cache_clear()
    try:
        limits = FlowLimits.from_settings()
    finally:
        get_settings.cache_clear()

    assert limits.max_main_questions == 10
    assert limits.time_limit == timedelta(minutes=30)
    assert limits.max_probes_per_main == 2
    assert limits.stage_main_budgets == {
        "intro_project": 1,
        "project_deep_dive": 2,
        "skills": 2,
        "technical": 3,
        "jd_gap": 2,
        "scenario": 1,
    }


def test_flow_limits_rejects_invalid_values_and_is_frozen() -> None:
    """FlowLimits từ chối max_probes>2, time_limit<=0, thiếu/0 ngân sách giai đoạn và trường lạ."""
    valid = _make_limits()
    with pytest.raises(ValidationError):
        valid.max_main_questions = 5  # type: ignore[misc]

    bad_budgets_missing = {
        "intro_project": 1,
        "project_deep_dive": 2,
        "skills": 2,
        "technical": 3,
        "jd_gap": 2,
    }
    bad_budgets_zero = {
        "intro_project": 1,
        "project_deep_dive": 2,
        "skills": 0,
        "technical": 3,
        "jd_gap": 2,
        "scenario": 1,
    }

    for bad in (
        {"max_probes_per_main": 3},
        {"max_main_questions": 0},
        {"time_limit": timedelta(0)},
        {"time_limit": timedelta(seconds=-1)},
        {"stage_main_budgets": bad_budgets_missing},
        {"stage_main_budgets": bad_budgets_zero},
        {"extra_key": "x"},
    ):
        with pytest.raises(ValidationError):
            _make_limits(**bad)


# --- 4. PreliminaryAssessment ---


def test_preliminary_assessment_valid_and_frozen() -> None:
    """PreliminaryAssessment hợp lệ khi probe có probe_type và hành động khác có None."""
    probe_assess = PreliminaryAssessment(
        topic_status="weak",
        jd_requirements_answered=["R1"],
        proposed_action="probe",
        probe_type="counter_example",
    )
    assert probe_assess.probe_type == "counter_example"
    with pytest.raises(ValidationError):
        probe_assess.topic_status = "solid"  # type: ignore[misc]

    next_assess = PreliminaryAssessment(
        topic_status="solid",
        jd_requirements_answered=[],
        proposed_action="next_main",
        probe_type=None,
    )
    assert next_assess.proposed_action == "next_main"

    end_assess = PreliminaryAssessment(
        topic_status="solid",
        proposed_action="end_stage",
    )
    assert end_assess.probe_type is None


@pytest.mark.parametrize(
    "payload",
    [
        {"topic_status": "unclear", "proposed_action": "probe", "probe_type": None},
        {
            "topic_status": "solid",
            "proposed_action": "next_main",
            "probe_type": "ablation_probe",
        },
        {
            "topic_status": "solid",
            "proposed_action": "end_stage",
            "probe_type": "constraint_change",
        },
        {
            "topic_status": "solid",
            "jd_requirements_answered": ["R1", "R1"],
            "proposed_action": "next_main",
        },
        {
            "topic_status": "solid",
            "jd_requirements_answered": ["X1"],
            "proposed_action": "next_main",
        },
        {
            "topic_status": "solid",
            "proposed_action": "next_main",
            "extra_field": 123,
        },
    ],
)
def test_preliminary_assessment_rejects_invalid_combinations(payload: dict[str, object]) -> None:
    """PreliminaryAssessment chặn thiếu/dư probe_type, mã JD trùng hoặc sai định dạng."""
    with pytest.raises(ValidationError):
        PreliminaryAssessment.model_validate(payload)


# --- 5. start_interview ---


def test_start_interview_sets_started_at_returns_intro_seed_and_is_pure() -> None:
    """start_interview đặt started_at, trả NextMainDecision ở intro_project và giữ nguyên input."""
    plan = _make_plan(technical_language="vi")
    initial = IsolatedInterviewSessionState.from_plan("sess_01", plan)
    snapshot = initial.model_dump()

    started, decision = start_interview(initial, plan, now=NOW0)

    assert initial.model_dump() == snapshot
    assert started.started_at == NOW0
    assert started.current_stage == "intro_project"
    assert isinstance(decision, NextMainDecision)
    assert decision.stage == "intro_project"
    assert decision.main_question_index == 1
    assert decision.language == "en"
    assert decision.seed_question == plan.stage_plan.goal_for("intro_project").seed_question
    assert decision.open_topic_ids == ["T0"]
    assert decision.target_jd_requirement_ids == []


def test_start_interview_rejects_second_call_existing_turns_and_naive_now() -> None:
    """start_interview báo InterviewFlowError khi gọi lại, đã có lượt hoặc now thiếu múi giờ."""
    plan = _make_plan()
    initial = IsolatedInterviewSessionState.from_plan("sess_01", plan)

    naive_now = datetime(2026, 11, 27, 9, 0)
    with pytest.raises(InterviewFlowError):
        start_interview(initial, plan, now=naive_now)

    started, _ = start_interview(initial, plan, now=NOW0)
    with pytest.raises(InterviewFlowError):
        start_interview(started, plan, now=_step_clock(1))

    # Trường hợp bất thường: started_at=None nhưng đã có lượt trong turns
    state_with_turn = IsolatedInterviewSessionState.model_validate(
        {
            **initial.model_dump(),
            "turns": [
                {
                    "turn_id": "turn_1",
                    "stage": "intro_project",
                    "topic_id": "T0",
                    "kind": "main",
                    "main_question_index": 1,
                    "probe_type": None,
                    "question": "Please introduce yourself.",
                    "asked_at": NOW0,
                }
            ],
        }
    )
    with pytest.raises(InterviewFlowError):
        start_interview(state_with_turn, plan, now=_step_clock(1))


# --- 6. record_answer ---


def test_record_answer_updates_turn_jd_coverage_topic_and_is_pure() -> None:
    """record_answer ghi nhận câu trả lời, phủ JD, cập nhật chủ đề và không sửa state gốc."""
    plan = _make_plan()
    state, _, step = _start_and_ask_first(plan, topic_id="T0")
    snapshot = state.model_dump()
    answer_time = _step_clock(step)

    updated = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw="Ứng viên trình bày tổng quan dự án và cách tránh rò rỉ dữ liệu.",
        assessment=PreliminaryAssessment(
            topic_status="solid",
            jd_requirements_answered=["R1"],
            proposed_action="next_main",
        ),
        now=answer_time,
    )

    assert state.model_dump() == snapshot
    assert updated.current_stage == state.current_stage
    assert len(updated.turns) == 1
    assert updated.turns[0].answer_raw == (
        "Ứng viên trình bày tổng quan dự án và cách tránh rò rỉ dữ liệu."
    )
    assert updated.turns[0].answered_at == answer_time
    assert updated.turns[0].jd_requirement_ids_answered == ["R1"]
    assert updated.jd_coverage[0].answered_turn_ids == ["turn_1"]
    assert updated.jd_coverage[1].answered_turn_ids == []
    topic_map = {tp.topic_id: tp.status for tp in updated.topic_progress}
    assert topic_map["T0"] == "solid"
    assert topic_map["T1"] == "unclear"


def test_record_answer_probe_turn_can_cover_jd() -> None:
    """Lượt hỏi vặn (probe) vẫn có thể phủ yêu cầu JD theo Blueprint 5.3 lớp 2."""
    plan = _make_plan()
    limits = _make_limits()
    state, _, step = _start_and_ask_first(plan, topic_id="T0")

    first_assess = PreliminaryAssessment(
        topic_status="weak",
        jd_requirements_answered=[],
        proposed_action="probe",
        probe_type="fundamental_drill_down",
    )
    state = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw="Ứng viên trả lời sơ lược về dự án.",
        assessment=first_assess,
        now=_step_clock(step),
    )
    step += 1
    probe_dec = decide_next(state, plan, first_assess, now=_step_clock(step), limits=limits)
    step += 1
    assert isinstance(probe_dec, ProbeDecision)

    state = apply_decision(
        state,
        plan,
        probe_dec,
        turn_id="turn_probe_1",
        question="Could you clarify how you prevented leakage when splitting data?",
        now=_step_clock(step),
    )
    step += 1

    updated = record_answer(
        state,
        plan,
        turn_id="turn_probe_1",
        answer_raw="Em tách train/test trước rồi mới fit bộ chuẩn hóa trên train.",
        assessment=PreliminaryAssessment(
            topic_status="solid",
            jd_requirements_answered=["R1"],
            proposed_action="next_main",
        ),
        now=_step_clock(step),
    )
    assert updated.turns[-1].kind == "probe"
    assert updated.turns[-1].jd_requirement_ids_answered == ["R1"]
    assert updated.jd_coverage[0].answered_turn_ids == ["turn_probe_1"]


def test_record_answer_ignores_unknown_jd_id_and_logs_without_leaking_content(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Mã JD không có trong plan bị bỏ qua, log WARNING chỉ ghi session_id và số đếm."""
    plan = _make_plan()
    state, _, step = _start_and_ask_first(plan, session_id="sess_log_check", topic_id="T0")
    secret_marker = "NOI_DUNG_CAU_TRA_LOI_KHONG_DUOC_LOG"

    with caplog.at_level("WARNING"):
        updated = record_answer(
            state,
            plan,
            turn_id="turn_1",
            answer_raw=f"Câu trả lời giả {secret_marker}",
            assessment=PreliminaryAssessment(
                topic_status="solid",
                jd_requirements_answered=["R1", "R9"],
                proposed_action="next_main",
            ),
            now=_step_clock(step),
        )

    assert updated.turns[0].jd_requirement_ids_answered == ["R1"]
    assert updated.jd_coverage[0].answered_turn_ids == ["turn_1"]
    warning_text = "\n".join(
        rec.getMessage() for rec in caplog.records if rec.levelname == "WARNING"
    )
    assert "sess_log_check" in warning_text
    assert "1" in warning_text
    assert secret_marker not in warning_text
    assert "R9" not in warning_text


@pytest.mark.parametrize("blank_answer", ["", "   \t\n  "])
def test_record_answer_blank_answer_does_not_cover_jd(blank_answer: str) -> None:
    """Câu trả lời rỗng hoặc toàn khoảng trắng không được đánh dấu phủ yêu cầu JD."""
    plan = _make_plan()
    state, _, step = _start_and_ask_first(plan, topic_id="T0")

    updated = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw=blank_answer,
        assessment=PreliminaryAssessment(
            topic_status="unclear",
            jd_requirements_answered=["R1"],
            proposed_action="next_main",
        ),
        now=_step_clock(step),
    )
    assert updated.turns[0].jd_requirement_ids_answered == []
    assert uncovered_jd_requirement_ids(updated) == ["R1", "R2"]


def test_record_answer_without_assessment_jd_ids_leaves_jd_uncovered() -> None:
    """Hỏi chủ đề gắn với R1 nhưng assessment không báo đã trả lời thì R1 vẫn chưa phủ."""
    plan = _make_plan()
    limits = _make_limits()
    state, step = _advance_to_stage(plan, "project_deep_dive", limits)

    updated = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Em chỉ mới mô tả kiến trúc tổng quát mà chưa nói tới bước chia tập.",
        assessment=PreliminaryAssessment(
            topic_status="unclear",
            jd_requirements_answered=[],
            proposed_action="probe",
            probe_type="fundamental_drill_down",
        ),
        now=_step_clock(step),
    )
    assert uncovered_jd_requirement_ids(updated) == ["R1", "R2"]


def test_record_answer_none_topic_id_does_not_change_topic_progress() -> None:
    """Lượt có topic_id=None không làm thay đổi trạng thái của bất kỳ chủ đề nào."""
    plan = _make_plan()
    state, _, step = _start_and_ask_first(plan, topic_id=None)

    updated = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw="Ứng viên trình bày ngắn gọn.",
        assessment=PreliminaryAssessment(
            topic_status="solid",
            jd_requirements_answered=[],
            proposed_action="next_main",
        ),
        now=_step_clock(step),
    )
    assert all(tp.status == "unclear" for tp in updated.topic_progress)


def test_record_answer_allowed_after_time_limit() -> None:
    """Khi đã quá trần 30 phút, record_answer vẫn ghi nhận câu trả lời bình thường."""
    plan = _make_plan()
    state, _, _ = _start_and_ask_first(plan, topic_id="T0")
    late_now = NOW0 + timedelta(minutes=35)

    updated = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw="Câu trả lời gửi sau mốc 30 phút vẫn được lưu.",
        assessment=PreliminaryAssessment(topic_status="solid", proposed_action="next_main"),
        now=late_now,
    )
    assert updated.turns[0].answered_at == late_now


def test_record_answer_rejects_invalid_calls() -> None:
    """record_answer lỗi khi sai turn_id, không có lượt chờ, now<asked_at hoặc naive."""
    plan = _make_plan()
    raw = IsolatedInterviewSessionState.from_plan("sess_01", plan)
    started, _ = start_interview(raw, plan, now=NOW0)
    assess = PreliminaryAssessment(topic_status="solid", proposed_action="next_main")

    # Chưa có lượt hỏi nào đang chờ
    with pytest.raises(InterviewFlowError):
        record_answer(
            started,
            plan,
            turn_id="turn_1",
            answer_raw="Trả lời khi chưa có câu hỏi.",
            assessment=assess,
            now=_step_clock(1),
        )

    asked, _, step = _start_and_ask_first(plan, topic_id="T0")

    # Sai turn_id
    with pytest.raises(InterviewFlowError):
        record_answer(
            asked,
            plan,
            turn_id="turn_khac",
            answer_raw="Trả lời sai turn_id.",
            assessment=assess,
            now=_step_clock(step),
        )

    # now sớm hơn asked_at
    with pytest.raises(InterviewFlowError):
        record_answer(
            asked,
            plan,
            turn_id="turn_1",
            answer_raw="Trả lời trước thời điểm hỏi.",
            assessment=assess,
            now=NOW0,  # asked_at là _step_clock(1) = NOW0 + 10s
        )

    # now thiếu múi giờ
    with pytest.raises(InterviewFlowError):
        record_answer(
            asked,
            plan,
            turn_id="turn_1",
            answer_raw="Trả lời với datetime naive.",
            assessment=assess,
            now=datetime(2026, 11, 27, 9, 5),
        )

    # Đã trả lời rồi gọi record_answer lần nữa khi chưa hỏi tiếp
    answered = record_answer(
        asked,
        plan,
        turn_id="turn_1",
        answer_raw="Câu trả lời hợp lệ.",
        assessment=assess,
        now=_step_clock(step),
    )
    with pytest.raises(InterviewFlowError):
        record_answer(
            answered,
            plan,
            turn_id="turn_1",
            answer_raw="Trả lời trùng lượt.",
            assessment=assess,
            now=_step_clock(step + 1),
        )


# --- 7. decide_next – trần thời gian và trần tổng ---


def test_decide_next_time_limit_exact_boundary_and_before() -> None:
    """Đúng biên +30 phút kết thúc với time_limit; +29m59s chưa kết thúc vì thời gian."""
    plan = _make_plan()
    limits = _make_limits()
    state, _, step = _start_and_ask_first(plan, topic_id="T0")
    assess = PreliminaryAssessment(topic_status="solid", proposed_action="next_main")

    state = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw="Giới thiệu xong.",
        assessment=assess,
        now=_step_clock(step),
    )

    before_limit = decide_next(
        state,
        plan,
        assess,
        now=NOW0 + timedelta(minutes=29, seconds=59),
        limits=limits,
    )
    assert isinstance(before_limit, StageChangeDecision)

    at_limit = decide_next(
        state,
        plan,
        assess,
        now=NOW0 + timedelta(minutes=30),
        limits=limits,
    )
    assert at_limit == EndDecision(reason="time_limit")


def test_decide_next_time_limit_interrupts_active_probing() -> None:
    """Hết giờ chặn cứng ngay cả khi đang hỏi vặn và còn lượt probe."""
    plan = _make_plan()
    limits = _make_limits()
    state, _, step = _start_and_ask_first(plan, topic_id="T0")
    probe_assess = PreliminaryAssessment(
        topic_status="weak",
        proposed_action="probe",
        probe_type="fundamental_drill_down",
    )
    state = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw="Trả lời chưa rõ.",
        assessment=probe_assess,
        now=_step_clock(step),
    )
    step += 1
    probe_dec = decide_next(state, plan, probe_assess, now=_step_clock(step), limits=limits)
    step += 1
    assert isinstance(probe_dec, ProbeDecision)

    state = apply_decision(
        state,
        plan,
        probe_dec,
        turn_id="turn_p1",
        question="Could you elaborate on your dataset split?",
        now=_step_clock(step),
    )
    step += 1
    state = record_answer(
        state,
        plan,
        turn_id="turn_p1",
        answer_raw="Em vẫn chưa chắc phần tách dữ liệu.",
        assessment=probe_assess,
        now=_step_clock(step),
    )

    assert state.probes_on_current_main == 1
    decision = decide_next(
        state,
        plan,
        probe_assess,
        now=NOW0 + timedelta(minutes=30),
        limits=limits,
    )
    assert decision == EndDecision(reason="time_limit")


def test_decide_next_main_question_limit_allows_probes_on_last_main_then_ends() -> None:
    """Đủ 10 câu chính vẫn hỏi vặn câu cuối tối đa 2 lượt rồi mới main_question_limit."""
    plan = _make_plan()
    limits = _make_limits(
        stage_main_budgets={
            "intro_project": 1,
            "project_deep_dive": 2,
            "skills": 2,
            "technical": 5,
            "jd_gap": 2,
            "scenario": 1,
        }
    )
    state, step = _advance_to_stage(plan, "technical", limits)
    # Đã hỏi 1 (intro) + 2 (deep_dive) + 2 (skills) + 1 (câu đầu technical) = 6 câu chính
    # Hỏi thêm 4 câu chính ở technical để chạm đúng 10 câu chính
    turn_idx = len(state.turns) + 1
    while state.main_questions_asked < 10:
        assess = PreliminaryAssessment(topic_status="unclear", proposed_action="next_main")
        state = record_answer(
            state,
            plan,
            turn_id=state.turns[-1].turn_id,
            answer_raw="Ứng viên trả lời câu kỹ thuật.",
            assessment=assess,
            now=_step_clock(step),
        )
        step += 1
        dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
        step += 1
        assert isinstance(dec, NextMainDecision)
        state = apply_decision(
            state,
            plan,
            dec,
            turn_id=f"turn_{turn_idx}",
            question="Câu hỏi kỹ thuật tiếp theo.",
            now=_step_clock(step),
            topic_id="T2",
        )
        turn_idx += 1
        step += 1

    assert state.main_questions_asked == 10

    probe_assess = PreliminaryAssessment(
        topic_status="weak",
        proposed_action="probe",
        probe_type="counter_example",
    )
    # Câu 10 trả lời xong, 0 probe -> được phép probe lần 1
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Câu trả lời thứ 10 còn mơ hồ.",
        assessment=probe_assess,
        now=_step_clock(step),
    )
    step += 1
    dec_probe_1 = decide_next(state, plan, probe_assess, now=_step_clock(step), limits=limits)
    step += 1
    assert isinstance(dec_probe_1, ProbeDecision)
    assert dec_probe_1.main_question_index == 10

    state = apply_decision(
        state,
        plan,
        dec_probe_1,
        turn_id=f"turn_{turn_idx}",
        question="Nếu gặp nhiễu đồng nghĩa thì RAG xử lý sao?",
        now=_step_clock(step),
    )
    turn_idx += 1
    step += 1
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Em dùng thêm BM25.",
        assessment=probe_assess,
        now=_step_clock(step),
    )
    step += 1
    # 1 probe -> được phép probe lần 2
    dec_probe_2 = decide_next(state, plan, probe_assess, now=_step_clock(step), limits=limits)
    step += 1
    assert isinstance(dec_probe_2, ProbeDecision)
    assert dec_probe_2.main_question_index == 10

    state = apply_decision(
        state,
        plan,
        dec_probe_2,
        turn_id=f"turn_{turn_idx}",
        question="Chuẩn hóa điểm số giữa dense và sparse bằng cách nào?",
        now=_step_clock(step),
    )
    step += 1
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Em dùng Reciprocal Rank Fusion.",
        assessment=probe_assess,
        now=_step_clock(step),
    )
    step += 1
    # Đã đủ 2 probe ở câu 10 -> kết thúc main_question_limit
    dec_end = decide_next(state, plan, probe_assess, now=_step_clock(step), limits=limits)
    assert dec_end == EndDecision(reason="main_question_limit")


@pytest.mark.parametrize("action", ["next_main", "end_stage"])
def test_decide_next_main_question_limit_ends_on_next_main_or_end_stage(
    action: str,
) -> None:
    """Đủ 10 câu chính và đề xuất next_main hoặc end_stage thì kết thúc main_question_limit."""
    plan = _make_plan()
    limits = _make_limits(
        stage_main_budgets={
            "intro_project": 1,
            "project_deep_dive": 2,
            "skills": 2,
            "technical": 5,
            "jd_gap": 2,
            "scenario": 1,
        }
    )
    state, step = _advance_to_stage(plan, "technical", limits)
    turn_idx = len(state.turns) + 1
    while state.main_questions_asked < 10:
        assess = PreliminaryAssessment(topic_status="unclear", proposed_action="next_main")
        state = record_answer(
            state,
            plan,
            turn_id=state.turns[-1].turn_id,
            answer_raw="Câu trả lời kỹ thuật.",
            assessment=assess,
            now=_step_clock(step),
        )
        step += 1
        dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
        step += 1
        assert isinstance(dec, NextMainDecision)
        state = apply_decision(
            state,
            plan,
            dec,
            turn_id=f"turn_{turn_idx}",
            question="Câu hỏi kỹ thuật tiếp theo.",
            now=_step_clock(step),
            topic_id="T2",
        )
        turn_idx += 1
        step += 1

    final_assess = PreliminaryAssessment(
        topic_status="solid",
        proposed_action=action,  # type: ignore[arg-type]
    )
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Trả lời câu 10.",
        assessment=final_assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(state, plan, final_assess, now=_step_clock(step), limits=limits)
    assert dec == EndDecision(reason="main_question_limit")


def test_decide_next_main_question_limit_with_zero_max_probes() -> None:
    """max_probes_per_main=0 và đủ 10 câu chính: đề xuất probe vẫn main_question_limit."""
    plan = _make_plan()
    limits = _make_limits(
        max_probes_per_main=0,
        stage_main_budgets={
            "intro_project": 1,
            "project_deep_dive": 2,
            "skills": 2,
            "technical": 5,
            "jd_gap": 2,
            "scenario": 1,
        },
    )
    state, step = _advance_to_stage(plan, "technical", limits)
    turn_idx = len(state.turns) + 1
    while state.main_questions_asked < 10:
        assess = PreliminaryAssessment(topic_status="unclear", proposed_action="next_main")
        state = record_answer(
            state,
            plan,
            turn_id=state.turns[-1].turn_id,
            answer_raw="Trả lời kỹ thuật.",
            assessment=assess,
            now=_step_clock(step),
        )
        step += 1
        dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
        step += 1
        assert isinstance(dec, NextMainDecision)
        state = apply_decision(
            state,
            plan,
            dec,
            turn_id=f"turn_{turn_idx}",
            question="Câu hỏi kỹ thuật tiếp theo.",
            now=_step_clock(step),
            topic_id="T2",
        )
        turn_idx += 1
        step += 1

    probe_assess = PreliminaryAssessment(
        topic_status="weak",
        proposed_action="probe",
        probe_type="ablation_probe",
    )
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Trả lời câu 10.",
        assessment=probe_assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(state, plan, probe_assess, now=_step_clock(step), limits=limits)
    assert dec == EndDecision(reason="main_question_limit")


def test_decide_next_nine_main_questions_does_not_hit_limit() -> None:
    """9 câu chính chưa chạm trần 10 nên không kết thúc vì main_question_limit."""
    plan = _make_plan()
    limits = _make_limits(
        stage_main_budgets={
            "intro_project": 1,
            "project_deep_dive": 2,
            "skills": 2,
            "technical": 5,
            "jd_gap": 2,
            "scenario": 1,
        }
    )
    state, step = _advance_to_stage(plan, "technical", limits)
    turn_idx = len(state.turns) + 1
    while state.main_questions_asked < 9:
        assess = PreliminaryAssessment(topic_status="unclear", proposed_action="next_main")
        state = record_answer(
            state,
            plan,
            turn_id=state.turns[-1].turn_id,
            answer_raw="Trả lời kỹ thuật.",
            assessment=assess,
            now=_step_clock(step),
        )
        step += 1
        dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
        step += 1
        assert isinstance(dec, NextMainDecision)
        state = apply_decision(
            state,
            plan,
            dec,
            turn_id=f"turn_{turn_idx}",
            question="Câu hỏi kỹ thuật tiếp theo.",
            now=_step_clock(step),
            topic_id="T2",
        )
        turn_idx += 1
        step += 1

    assess = PreliminaryAssessment(topic_status="unclear", proposed_action="next_main")
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Trả lời câu 9.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
    assert isinstance(dec, NextMainDecision)
    assert dec.main_question_index == 10


def test_decide_next_time_limit_takes_precedence_over_main_question_limit() -> None:
    """Khi chạm cả trần thời gian lẫn trần số câu chính, lý do trả về phải là time_limit."""
    plan = _make_plan()
    limits = _make_limits(max_main_questions=1, time_limit=timedelta(minutes=30))
    state, _, step = _start_and_ask_first(plan, topic_id="T0")
    assess = PreliminaryAssessment(topic_status="solid", proposed_action="next_main")
    state = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw="Trả lời câu duy nhất.",
        assessment=assess,
        now=_step_clock(step),
    )

    dec = decide_next(
        state,
        plan,
        assess,
        now=NOW0 + timedelta(minutes=30),
        limits=limits,
    )
    assert dec == EndDecision(reason="time_limit")


# --- 8. decide_next – đủ tín hiệu ---


def test_decide_next_enough_signal_overrides_probe_and_ignores_unscored_topic() -> None:
    """Đủ tín hiệu ở scenario kết thúc ngay cả khi LLM đề xuất probe và T0 vẫn unclear."""
    plan = _make_plan()
    limits = _make_limits()
    state, step = _advance_to_stage(
        plan,
        "scenario",
        limits,
        cover_r1=True,
        cover_r2=True,
        topic_statuses="solid",
    )
    # Bảo đảm T0 vẫn ở trạng thái unclear vì _advance_to_stage đặt mọi topic qua lượt là solid;
    # riêng câu chính ở intro_project có T0 -> dùng helper nhỏ giữ T0 unclear
    raw = IsolatedInterviewSessionState.from_plan("sess_sig", plan)
    s_started, dec0 = start_interview(raw, plan, now=NOW0)
    s_cur = apply_decision(
        s_started,
        plan,
        dec0,
        turn_id="t1",
        question=dec0.seed_question or "Intro?",
        now=_step_clock(1),
        topic_id="T0",
    )
    step = 2
    t_idx = 2
    while True:
        last = s_cur.turns[-1]
        status: TopicStatus = "unclear" if last.topic_id == "T0" else "solid"
        jd_ids: list[str] = []
        if last.stage == "project_deep_dive" and not _is_jd_covered(s_cur, "R1"):
            jd_ids.append("R1")
        if last.stage == "technical" and not _is_jd_covered(s_cur, "R2"):
            jd_ids.append("R2")
        assess = PreliminaryAssessment(
            topic_status=status,
            jd_requirements_answered=jd_ids,
            proposed_action="next_main",
        )
        s_cur = record_answer(
            s_cur,
            plan,
            turn_id=last.turn_id,
            answer_raw="Trả lời rõ ràng.",
            assessment=assess,
            now=_step_clock(step),
        )
        step += 1
        d = decide_next(s_cur, plan, assess, now=_step_clock(step), limits=limits)
        step += 1
        if isinstance(d, StageChangeDecision) and d.to_stage == "scenario":
            s_cur = apply_decision(
                s_cur,
                plan,
                d,
                turn_id=f"t{t_idx}",
                question=d.seed_question or "Scenario?",
                now=_step_clock(step),
            )
            step += 1
            break
        assert not isinstance(d, EndDecision)
        next_topic = _first_topic_for_stage(
            plan, d.stage if isinstance(d, NextMainDecision) else d.to_stage
        )
        s_cur = apply_decision(
            s_cur,
            plan,
            d,
            turn_id=f"t{t_idx}",
            question=f"Question {t_idx}",
            now=_step_clock(step),
            topic_id=next_topic,
        )
        t_idx += 1
        step += 1

    probe_assess = PreliminaryAssessment(
        topic_status="solid",
        proposed_action="probe",
        probe_type="practical_scenario_check",
    )
    s_cur = record_answer(
        s_cur,
        plan,
        turn_id=s_cur.turns[-1].turn_id,
        answer_raw="Phân tích phương án giám sát và xử lý drift đầy đủ.",
        assessment=probe_assess,
        now=_step_clock(step),
    )
    step += 1

    assert dict((tp.topic_id, tp.status) for tp in s_cur.topic_progress)["T0"] == "unclear"
    decision = decide_next(s_cur, plan, probe_assess, now=_step_clock(step), limits=limits)
    assert decision == EndDecision(reason="enough_signal")


def test_decide_next_unasked_scored_topic_prevents_enough_signal() -> None:
    """Chủ đề chấm điểm chưa từng hỏi (T3 vẫn unclear) ngăn enough_signal -> ra all_stages_done."""
    plan = _make_plan()
    limits = _make_limits()
    raw = IsolatedInterviewSessionState.from_plan("sess_unasked", plan)
    s_cur, dec0 = start_interview(raw, plan, now=NOW0)
    s_cur = apply_decision(
        s_cur,
        plan,
        dec0,
        turn_id="t1",
        question=dec0.seed_question or "Intro?",
        now=_step_clock(1),
        topic_id="T0",
    )
    step = 2
    t_idx = 2

    while True:
        last = s_cur.turns[-1]
        jd_ids: list[str] = []
        if last.stage == "project_deep_dive" and not _is_jd_covered(s_cur, "R1"):
            jd_ids.append("R1")
        if last.stage == "technical" and not _is_jd_covered(s_cur, "R2"):
            jd_ids.append("R2")
        assess = PreliminaryAssessment(
            topic_status="solid",
            jd_requirements_answered=jd_ids,
            proposed_action="next_main",
        )
        s_cur = record_answer(
            s_cur,
            plan,
            turn_id=last.turn_id,
            answer_raw="Trả lời.",
            assessment=assess,
            now=_step_clock(step),
        )
        step += 1
        d = decide_next(s_cur, plan, assess, now=_step_clock(step), limits=limits)
        step += 1
        if isinstance(d, EndDecision):
            final_decision = d
            break
        target_stage = d.stage if isinstance(d, NextMainDecision) else d.to_stage
        # Ở skills cố ý không gắn topic_id="T3" để T3 chưa từng được hỏi
        chosen_topic = (
            None if target_stage == "skills" else _first_topic_for_stage(plan, target_stage)
        )
        s_cur = apply_decision(
            s_cur,
            plan,
            d,
            turn_id=f"t{t_idx}",
            question=f"Question {t_idx}",
            now=_step_clock(step),
            topic_id=chosen_topic,
        )
        t_idx += 1
        step += 1

    assert final_decision == EndDecision(reason="all_stages_done")


def test_decide_next_does_not_end_early_before_scenario() -> None:
    """Ở technical dù đã phủ hết JD và T1..T3 solid vẫn không kết thúc sớm mà chuyển tiếp."""
    plan = _make_plan()
    limits = _make_limits()
    state, step = _advance_to_stage(
        plan, "technical", limits, cover_r1=True, topic_statuses="solid"
    )
    assess = PreliminaryAssessment(
        topic_status="solid",
        jd_requirements_answered=["R2"],
        proposed_action="end_stage",
    )
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Trả lời hoàn chỉnh về RAG.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1

    decision = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
    assert isinstance(decision, StageChangeDecision)
    assert decision.to_stage == "scenario"
    assert decision.skipped_stages == ["jd_gap"]


# --- 9. decide_next – hỏi vặn ---


def test_decide_next_probe_up_to_two_then_advances() -> None:
    """Cho phép tối đa 2 lượt hỏi vặn rồi tự chuyển sang next_main/change_stage, không ra lượt 3."""
    plan = _make_plan()
    limits = _make_limits()
    state, step = _advance_to_stage(plan, "technical", limits)

    for expected_probe_num in range(1, 3):
        assess = PreliminaryAssessment(
            topic_status="weak",
            proposed_action="probe",
            probe_type="constraint_change",
        )
        state = record_answer(
            state,
            plan,
            turn_id=state.turns[-1].turn_id,
            answer_raw=f"Câu trả lời cần hỏi thêm lần {expected_probe_num}.",
            assessment=assess,
            now=_step_clock(step),
        )
        step += 1
        dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
        step += 1
        assert isinstance(dec, ProbeDecision)
        assert dec.stage == "technical"
        assert dec.topic_id == "T2"
        assert dec.main_question_index == state.main_questions_asked
        assert dec.probe_type == "constraint_change"
        assert dec.language == "vi"

        state = apply_decision(
            state,
            plan,
            dec,
            turn_id=f"turn_p{expected_probe_num}",
            question="Câu hỏi xoáy theo ngữ cảnh mới.",
            now=_step_clock(step),
        )
        step += 1

    # Đã có 2 probe -> dù LLM tiếp tục đòi probe vẫn chuyển sang câu chính kế tiếp trong technical
    third_assess = PreliminaryAssessment(
        topic_status="weak",
        proposed_action="probe",
        probe_type="counter_example",
    )
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Ứng viên trả lời lượt hỏi vặn thứ 2.",
        assessment=third_assess,
        now=_step_clock(step),
    )
    step += 1
    after_two = decide_next(state, plan, third_assess, now=_step_clock(step), limits=limits)
    assert isinstance(after_two, NextMainDecision)
    assert after_two.stage == "technical"


def test_decide_next_zero_max_probes_never_probes() -> None:
    """Khi limits.max_probes_per_main == 0, đề xuất probe không bao giờ tạo ProbeDecision."""
    plan = _make_plan()
    limits = _make_limits(max_probes_per_main=0)
    state, step = _advance_to_stage(plan, "technical", limits)
    assess = PreliminaryAssessment(
        topic_status="weak",
        proposed_action="probe",
        probe_type="fundamental_drill_down",
    )
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Trả lời sơ sài.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
    assert isinstance(dec, NextMainDecision)


def test_decide_next_probe_language_follows_switch_in_project_deep_dive() -> None:
    """ProbeDecision ở project_deep_dive theo công tắc: 'vi' thì language='vi'."""
    plan = _make_plan(technical_language="vi")
    limits = _make_limits()
    state, step = _advance_to_stage(plan, "project_deep_dive", limits)

    probe_assess = PreliminaryAssessment(
        topic_status="weak",
        proposed_action="probe",
        probe_type="ablation_probe",
    )
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="I removed the normalization layer.",
        assessment=probe_assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(state, plan, probe_assess, now=_step_clock(step), limits=limits)
    assert isinstance(dec, ProbeDecision)
    assert dec.stage == "project_deep_dive"
    assert dec.language == "vi"


# --- 10. decide_next – ngân sách giai đoạn ---


def test_decide_next_intro_project_budget_transitions_on_next_main_but_allows_probe() -> None:
    """intro_project (ngân sách 1) cho phép probe câu seed nhưng next_main là chuyển sang bước 2."""
    plan = _make_plan(technical_language="vi")
    limits = _make_limits()
    state, _, step = _start_and_ask_first(plan, topic_id="T0")

    probe_assess = PreliminaryAssessment(
        topic_status="unclear",
        proposed_action="probe",
        probe_type="fundamental_drill_down",
    )
    state_for_probe = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw="Giới thiệu hơi ngắn.",
        assessment=probe_assess,
        now=_step_clock(step),
    )
    probe_dec = decide_next(
        state_for_probe, plan, probe_assess, now=_step_clock(step + 1), limits=limits
    )
    assert isinstance(probe_dec, ProbeDecision)

    next_assess = PreliminaryAssessment(topic_status="solid", proposed_action="next_main")
    state_for_next = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw="Giới thiệu đầy đủ.",
        assessment=next_assess,
        now=_step_clock(step),
    )
    change_dec = decide_next(
        state_for_next, plan, next_assess, now=_step_clock(step + 1), limits=limits
    )
    assert isinstance(change_dec, StageChangeDecision)
    assert change_dec.from_stage == "intro_project"
    assert change_dec.to_stage == "project_deep_dive"
    assert change_dec.language == "vi"
    assert change_dec.skipped_stages == []


def test_decide_next_technical_budget_three_and_probe_on_third_main() -> None:
    """technical (ngân sách 3): câu 2 còn NextMain, câu 3 vẫn probe 2 lượt rồi chuyển."""
    plan = _make_plan()
    limits = _make_limits()
    state, step = _advance_to_stage(plan, "technical", limits, cover_r1=True)

    # Câu chính 1 -> next_main sang câu 2
    assess_next = PreliminaryAssessment(
        topic_status="unclear", jd_requirements_answered=["R2"], proposed_action="next_main"
    )
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Trả lời câu 1.",
        assessment=assess_next,
        now=_step_clock(step),
    )
    step += 1
    d2 = decide_next(state, plan, assess_next, now=_step_clock(step), limits=limits)
    step += 1
    assert isinstance(d2, NextMainDecision)
    assert d2.stage == "technical"
    state = apply_decision(
        state,
        plan,
        d2,
        turn_id="turn_tech_2",
        question="Câu kỹ thuật 2.",
        now=_step_clock(step),
        topic_id="T2",
    )
    step += 1

    # Câu chính 2 -> next_main sang câu 3
    assess_next2 = PreliminaryAssessment(topic_status="unclear", proposed_action="next_main")
    state = record_answer(
        state,
        plan,
        turn_id="turn_tech_2",
        answer_raw="Trả lời câu 2.",
        assessment=assess_next2,
        now=_step_clock(step),
    )
    step += 1
    d3 = decide_next(state, plan, assess_next2, now=_step_clock(step), limits=limits)
    step += 1
    assert isinstance(d3, NextMainDecision)
    assert d3.stage == "technical"
    state = apply_decision(
        state,
        plan,
        d3,
        turn_id="turn_tech_3",
        question="Câu kỹ thuật 3.",
        now=_step_clock(step),
        topic_id="T2",
    )
    step += 1

    # Câu chính 3 (đã hết ngân sách 3 của technical):
    # - Nếu next_main -> rời technical
    state_end_tech = record_answer(
        state,
        plan,
        turn_id="turn_tech_3",
        answer_raw="Trả lời câu 3.",
        assessment=assess_next2,
        now=_step_clock(step),
    )
    d_leave = decide_next(
        state_end_tech, plan, assess_next2, now=_step_clock(step + 1), limits=limits
    )
    assert isinstance(d_leave, StageChangeDecision)
    assert d_leave.from_stage == "technical"

    # - Nếu probe -> vẫn probe được 2 lượt rồi mới rời technical
    probe_assess = PreliminaryAssessment(
        topic_status="weak", proposed_action="probe", probe_type="counter_example"
    )
    state_p = record_answer(
        state,
        plan,
        turn_id="turn_tech_3",
        answer_raw="Trả lời câu 3 cần xoáy.",
        assessment=probe_assess,
        now=_step_clock(step),
    )
    step += 1
    for p_idx in range(1, 3):
        dp = decide_next(state_p, plan, probe_assess, now=_step_clock(step), limits=limits)
        step += 1
        assert isinstance(dp, ProbeDecision)
        state_p = apply_decision(
            state_p,
            plan,
            dp,
            turn_id=f"turn_t3_p{p_idx}",
            question="Hỏi xoáy.",
            now=_step_clock(step),
        )
        step += 1
        state_p = record_answer(
            state_p,
            plan,
            turn_id=f"turn_t3_p{p_idx}",
            answer_raw="Trả lời xoáy.",
            assessment=probe_assess,
            now=_step_clock(step),
        )
        step += 1

    d_leave_after_probes = decide_next(
        state_p, plan, probe_assess, now=_step_clock(step), limits=limits
    )
    assert isinstance(d_leave_after_probes, StageChangeDecision)
    assert d_leave_after_probes.from_stage == "technical"
    assert d_leave_after_probes.to_stage == "scenario"


def test_decide_next_custom_stage_budget_skills_one() -> None:
    """Đổi stage_main_budgets['skills']=1 khiến rời skills ngay sau câu chính đầu tiên."""
    plan = _make_plan()
    limits = _make_limits(
        stage_main_budgets={
            "intro_project": 1,
            "project_deep_dive": 2,
            "skills": 1,
            "technical": 3,
            "jd_gap": 2,
            "scenario": 1,
        }
    )
    state, step = _advance_to_stage(plan, "skills", limits)
    assess = PreliminaryAssessment(topic_status="solid", proposed_action="next_main")
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Em dùng gradient clipping và logging norm.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
    assert isinstance(dec, StageChangeDecision)
    assert dec.from_stage == "skills"
    assert dec.to_stage == "technical"


def test_decide_next_llm_end_stage_before_budget_accepted() -> None:
    """LLM đề xuất end_stage trước khi hết ngân sách vẫn chuyển sang giai đoạn tiếp theo."""
    plan = _make_plan()
    limits = _make_limits()
    state, step = _advance_to_stage(plan, "technical", limits, cover_r1=True)

    assess = PreliminaryAssessment(
        topic_status="solid",
        jd_requirements_answered=["R2"],
        proposed_action="end_stage",
    )
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Trả lời dứt điểm câu đầu của technical.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
    assert isinstance(dec, StageChangeDecision)
    assert dec.from_stage == "technical"
    assert dec.to_stage == "scenario"


def test_decide_next_scenario_budget_ends_with_all_stages_done() -> None:
    """scenario (ngân sách 1), chưa đủ tín hiệu, đề xuất next_main -> all_stages_done."""
    plan = _make_plan()
    limits = _make_limits()
    state, step = _advance_to_stage(plan, "scenario", limits, cover_r1=True, cover_r2=True)

    assess = PreliminaryAssessment(topic_status="weak", proposed_action="next_main")
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Em chưa rõ cách xử lý khi nhãn bị nhiễu nặng.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
    assert dec == EndDecision(reason="all_stages_done")


# --- 11. decide_next – bước 5 (jd_gap) & chừa câu Tình huống ---


def test_decide_next_skips_jd_gap_when_all_jd_covered() -> None:
    """Rời technical khi mọi JD đã phủ -> bỏ qua jd_gap, sang thẳng scenario."""
    plan = _make_plan()
    limits = _make_limits()
    state, step = _advance_to_stage(plan, "technical", limits, cover_r1=True)

    assess = PreliminaryAssessment(
        topic_status="solid",
        jd_requirements_answered=["R2"],
        proposed_action="end_stage",
    )
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Trả lời xong R2.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
    assert isinstance(dec, StageChangeDecision)
    assert dec.from_stage == "technical"
    assert dec.to_stage == "scenario"
    assert dec.skipped_stages == ["jd_gap"]
    assert dec.seed_question == plan.stage_plan.goal_for("scenario").seed_question
    assert dec.target_jd_requirement_ids == []


def test_decide_next_enters_jd_gap_when_jd_uncovered() -> None:
    """Rời technical khi còn R2 chưa phủ (và còn chỗ chừa scenario) -> vào jd_gap."""
    plan = _make_plan()
    limits = _make_limits()
    state, step = _advance_to_stage(plan, "technical", limits, cover_r1=True)

    assess = PreliminaryAssessment(topic_status="unclear", proposed_action="end_stage")
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Chưa chạm tới yêu cầu R2.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
    assert isinstance(dec, StageChangeDecision)
    assert dec.from_stage == "technical"
    assert dec.to_stage == "jd_gap"
    assert dec.skipped_stages == []
    assert dec.target_jd_requirement_ids == ["R2"]


def test_decide_next_leaves_jd_gap_immediately_when_last_jd_covered() -> None:
    """Đang ở jd_gap, câu trả lời vừa phủ hết mục còn thiếu -> chuyển sang scenario ngay."""
    plan = _make_plan()
    limits = _make_limits()
    state, step = _advance_to_stage(plan, "jd_gap", limits, cover_r1=True, cover_r2=False)

    assess = PreliminaryAssessment(
        topic_status="solid",
        jd_requirements_answered=["R2"],
        proposed_action="next_main",
    )
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Ứng viên trả lời đầy đủ yêu cầu R2.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
    assert isinstance(dec, StageChangeDecision)
    assert dec.from_stage == "jd_gap"
    assert dec.to_stage == "scenario"
    assert dec.skipped_stages == []


def test_decide_next_jd_gap_second_question_and_budget_cap_when_room_available() -> None:
    """Khi còn đủ ngân sách tổng, jd_gap hỏi tối đa 2 câu rồi tự sang scenario dù còn R2."""
    plan = _make_plan()
    # Chỉ dùng 4 câu chính trước jd_gap nên còn rộng chỗ so với trần 10
    limits = _make_limits(
        stage_main_budgets={
            "intro_project": 1,
            "project_deep_dive": 1,
            "skills": 1,
            "technical": 1,
            "jd_gap": 2,
            "scenario": 1,
        }
    )
    state, step = _advance_to_stage(plan, "jd_gap", limits, cover_r1=True, cover_r2=False)

    assess = PreliminaryAssessment(topic_status="unclear", proposed_action="next_main")
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Chưa phủ được R2 ở câu bổ sung 1.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1
    d_second = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
    step += 1
    assert isinstance(d_second, NextMainDecision)
    assert d_second.stage == "jd_gap"
    assert d_second.target_jd_requirement_ids == ["R2"]

    state = apply_decision(
        state,
        plan,
        d_second,
        turn_id="turn_jd_gap_2",
        question="Câu hỏi bổ sung thứ 2 cho R2.",
        now=_step_clock(step),
    )
    step += 1
    state = record_answer(
        state,
        plan,
        turn_id="turn_jd_gap_2",
        answer_raw="Vẫn chưa phủ R2 ở câu bổ sung 2.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1
    d_leave = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
    assert isinstance(d_leave, StageChangeDecision)
    assert d_leave.from_stage == "jd_gap"
    assert d_leave.to_stage == "scenario"


def test_decide_next_jd_gap_accepts_early_end_stage() -> None:
    """LLM đề xuất end_stage ở jd_gap khi vẫn còn R2 chưa phủ -> vẫn chuyển sang scenario."""
    plan = _make_plan()
    limits = _make_limits()
    state, step = _advance_to_stage(plan, "jd_gap", limits, cover_r1=True, cover_r2=False)

    assess = PreliminaryAssessment(topic_status="unclear", proposed_action="end_stage")
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Ứng viên không nắm phần này.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
    assert isinstance(dec, StageChangeDecision)
    assert dec.from_stage == "jd_gap"
    assert dec.to_stage == "scenario"
    assert dec.skipped_stages == []


def test_decide_next_jd_gap_capped_to_one_question_to_reserve_scenario() -> None:
    """Bổ sung trưởng nhóm: đã hỏi 8 câu chính trước jd_gap thì jd_gap chỉ được tối đa 1 câu."""
    plan = _make_plan()
    limits = _make_limits()  # 1+2+2+3 = 8 câu trước jd_gap, max_main_questions = 10
    state, step = _advance_to_stage(plan, "jd_gap", limits, cover_r1=True, cover_r2=False)

    # Câu đầu ở jd_gap là câu chính thứ 9 (còn chừa đúng 1 câu cho scenario)
    assert state.main_questions_asked == 9
    assess = PreliminaryAssessment(topic_status="unclear", proposed_action="next_main")
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Chưa phủ R2.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
    assert isinstance(dec, StageChangeDecision)
    assert dec.from_stage == "jd_gap"
    assert dec.to_stage == "scenario"
    assert dec.skipped_stages == []


def test_decide_next_jd_gap_skipped_when_nine_main_questions_already_asked() -> None:
    """Bổ sung trưởng nhóm: đã hỏi 9 câu chính khi rời technical thì bỏ qua jd_gap sang scenario."""
    plan = _make_plan()
    limits = _make_limits(
        stage_main_budgets={
            "intro_project": 1,
            "project_deep_dive": 2,
            "skills": 2,
            "technical": 4,
            "jd_gap": 2,
            "scenario": 1,
        }
    )
    state, step = _advance_to_stage(plan, "technical", limits, cover_r1=True, cover_r2=False)
    # 6 câu đã hỏi; hỏi thêm 3 câu ở technical để thành 9 câu chính
    turn_idx = len(state.turns) + 1
    while state.main_questions_asked < 9:
        assess = PreliminaryAssessment(topic_status="unclear", proposed_action="next_main")
        state = record_answer(
            state,
            plan,
            turn_id=state.turns[-1].turn_id,
            answer_raw="Trả lời technical.",
            assessment=assess,
            now=_step_clock(step),
        )
        step += 1
        d = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
        step += 1
        assert isinstance(d, NextMainDecision)
        state = apply_decision(
            state,
            plan,
            d,
            turn_id=f"turn_{turn_idx}",
            question="Câu hỏi technical.",
            now=_step_clock(step),
            topic_id="T2",
        )
        turn_idx += 1
        step += 1

    assert state.main_questions_asked == 9
    leave_assess = PreliminaryAssessment(topic_status="unclear", proposed_action="next_main")
    state = record_answer(
        state,
        plan,
        turn_id=state.turns[-1].turn_id,
        answer_raw="Trả lời câu 9, vẫn chưa phủ R2.",
        assessment=leave_assess,
        now=_step_clock(step),
    )
    step += 1

    dec = decide_next(state, plan, leave_assess, now=_step_clock(step), limits=limits)
    assert isinstance(dec, StageChangeDecision)
    assert dec.from_stage == "technical"
    assert dec.to_stage == "scenario"
    assert dec.skipped_stages == ["jd_gap"]


# --- 12. decide_next – lỗi gọi sai ---


def test_decide_next_rejects_unanswered_turn_unstarted_naive_now_and_plan_mismatch() -> None:
    """decide_next báo InterviewFlowError khi chưa start, còn lượt chờ, now naive hoặc lệch plan."""
    plan = _make_plan()
    limits = _make_limits()
    assess = PreliminaryAssessment(topic_status="solid", proposed_action="next_main")

    # Chưa start_interview
    unstarted = IsolatedInterviewSessionState.from_plan("sess_01", plan)
    with pytest.raises(InterviewFlowError):
        decide_next(unstarted, plan, assess, now=NOW0, limits=limits)

    # Còn lượt chờ chưa trả lời
    asked, _, step = _start_and_ask_first(plan, topic_id="T0")
    with pytest.raises(InterviewFlowError):
        decide_next(asked, plan, assess, now=_step_clock(step), limits=limits)

    answered = record_answer(
        asked,
        plan,
        turn_id="turn_1",
        answer_raw="Đã trả lời.",
        assessment=assess,
        now=_step_clock(step),
    )

    # now thiếu múi giờ
    with pytest.raises(InterviewFlowError):
        decide_next(answered, plan, assess, now=datetime(2026, 11, 27, 9, 5), limits=limits)

    # Plan có thêm chủ đề T9 mà state không có
    plan_extra_topic = _make_plan(
        extra_topics=[
            TopicPublic(
                topic_id="T9",
                name="Chủ đề bổ sung không khớp state",
                stage="technical",
                jd_requirement_ids=[],
            )
        ]
    )
    with pytest.raises(InterviewFlowError):
        decide_next(answered, plan_extra_topic, assess, now=_step_clock(step + 1), limits=limits)

    # Plan khác technical_language với state
    plan_other_lang = _make_plan(technical_language="en")
    with pytest.raises(InterviewFlowError):
        decide_next(answered, plan_other_lang, assess, now=_step_clock(step + 1), limits=limits)


# --- 13. apply_decision ---


def test_apply_decision_probe_next_main_stage_change_and_purity() -> None:
    """apply_decision xử lý đúng Probe/NextMain/StageChange, kiểm topic_id và giữ bất biến input."""
    plan = _make_plan()
    limits = _make_limits()

    # ProbeDecision: topic_id=None hoặc trùng decision hợp lệ; khác decision -> lỗi
    state, _, step = _start_and_ask_first(plan, topic_id="T0")
    p_assess = PreliminaryAssessment(
        topic_status="weak", proposed_action="probe", probe_type="fundamental_drill_down"
    )
    state = record_answer(
        state,
        plan,
        turn_id="turn_1",
        answer_raw="Trả lời ngắn.",
        assessment=p_assess,
        now=_step_clock(step),
    )
    step += 1
    probe_dec = decide_next(state, plan, p_assess, now=_step_clock(step), limits=limits)
    step += 1
    assert isinstance(probe_dec, ProbeDecision)

    with pytest.raises(InterviewFlowError):
        apply_decision(
            state,
            plan,
            probe_dec,
            turn_id="turn_bad_topic",
            question="Câu hỏi xoáy.",
            now=_step_clock(step),
            topic_id="T1",
        )

    snap_before_probe = state.model_dump()
    after_probe = apply_decision(
        state,
        plan,
        probe_dec,
        turn_id="turn_p1",
        question="Could you share more details on your model?",
        now=_step_clock(step),
        topic_id=None,
    )
    assert state.model_dump() == snap_before_probe
    assert after_probe.turns[-1].kind == "probe"
    assert after_probe.turns[-1].stage == "intro_project"
    assert after_probe.turns[-1].topic_id == "T0"
    assert after_probe.turns[-1].probe_type == "fundamental_drill_down"

    # StageChangeDecision: cập nhật current_stage và thêm lượt main ở giai đoạn mới
    state_tech, step_tech = _advance_to_stage(plan, "technical", limits)
    next_assess = PreliminaryAssessment(topic_status="unclear", proposed_action="next_main")
    state_tech = record_answer(
        state_tech,
        plan,
        turn_id=state_tech.turns[-1].turn_id,
        answer_raw="Trả lời câu đầu technical.",
        assessment=next_assess,
        now=_step_clock(step_tech),
    )
    step_tech += 1
    next_dec = decide_next(state_tech, plan, next_assess, now=_step_clock(step_tech), limits=limits)
    step_tech += 1
    assert isinstance(next_dec, NextMainDecision)

    # NextMainDecision: topic_id sai giai đoạn hoặc không có trong plan -> InterviewFlowError
    with pytest.raises(InterviewFlowError):
        apply_decision(
            state_tech,
            plan,
            next_dec,
            turn_id="turn_wrong_stage_topic",
            question="Câu hỏi kỹ thuật.",
            now=_step_clock(step_tech),
            topic_id="T1",  # T1 thuộc project_deep_dive, không phải technical
        )
    with pytest.raises(InterviewFlowError):
        apply_decision(
            state_tech,
            plan,
            next_dec,
            turn_id="turn_unknown_topic",
            question="Câu hỏi kỹ thuật.",
            now=_step_clock(step_tech),
            topic_id="T99",
        )

    snap_before_main = state_tech.model_dump()
    after_none_topic = apply_decision(
        state_tech,
        plan,
        next_dec,
        turn_id="turn_main_none",
        question="Câu hỏi kỹ thuật tự do không gắn chủ đề.",
        now=_step_clock(step_tech),
        topic_id=None,
    )
    assert state_tech.model_dump() == snap_before_main
    assert after_none_topic.turns[-1].kind == "main"
    assert after_none_topic.turns[-1].main_question_index == next_dec.main_question_index
    assert after_none_topic.turns[-1].topic_id is None


def test_apply_decision_rejects_end_pending_stale_and_unstarted() -> None:
    """apply_decision chặn EndDecision, state chưa start, còn lượt chờ, decision cũ và now naive."""
    plan = _make_plan()
    unstarted = IsolatedInterviewSessionState.from_plan("sess_01", plan)
    stale_next = NextMainDecision(
        stage="intro_project",
        main_question_index=1,
        language="en",
        open_topic_ids=["T0"],
        target_jd_requirement_ids=[],
        seed_question="Intro?",
    )

    with pytest.raises(InterviewFlowError):
        apply_decision(
            unstarted,
            plan,
            stale_next,
            turn_id="turn_1",
            question="Intro?",
            now=NOW0,
        )

    asked, first_dec, step = _start_and_ask_first(plan, topic_id="T0")

    # EndDecision bị từ chối lúc chạy
    with pytest.raises(InterviewFlowError):
        apply_decision(
            asked,
            plan,
            EndDecision(reason="all_stages_done"),  # type: ignore[arg-type]
            turn_id="turn_2",
            question="Không hợp lệ.",
            now=_step_clock(step),
        )

    # Còn lượt chờ chưa trả lời
    with pytest.raises(InterviewFlowError):
        apply_decision(
            asked,
            plan,
            NextMainDecision(
                stage="intro_project",
                main_question_index=2,
                language="en",
                open_topic_ids=["T0"],
                target_jd_requirement_ids=[],
            ),
            turn_id="turn_2",
            question="Câu 2 khi câu 1 chưa trả lời.",
            now=_step_clock(step),
        )

    answered = record_answer(
        asked,
        plan,
        turn_id="turn_1",
        answer_raw="Đã trả lời.",
        assessment=PreliminaryAssessment(topic_status="solid", proposed_action="next_main"),
        now=_step_clock(step),
    )
    step += 1

    # Áp dụng lại decision cũ (chỉ số 1 thay vì 2) -> lỗi
    with pytest.raises(InterviewFlowError):
        apply_decision(
            answered,
            plan,
            first_dec,
            turn_id="turn_2",
            question="Decision cũ lệch chỉ số.",
            now=_step_clock(step),
        )

    # Decision lệch stage so với state.current_stage
    with pytest.raises(InterviewFlowError):
        apply_decision(
            answered,
            plan,
            NextMainDecision(
                stage="technical",
                main_question_index=2,
                language="vi",
                open_topic_ids=["T2"],
                target_jd_requirement_ids=[],
            ),
            turn_id="turn_2",
            question="Decision lệch stage.",
            now=_step_clock(step),
        )

    # now thiếu múi giờ
    with pytest.raises(InterviewFlowError):
        apply_decision(
            answered,
            plan,
            StageChangeDecision(
                from_stage="intro_project",
                to_stage="project_deep_dive",
                skipped_stages=[],
                main_question_index=2,
                language="en",
                seed_question=None,
                open_topic_ids=["T1"],
                target_jd_requirement_ids=[],
            ),
            turn_id="turn_2",
            question="Now naive.",
            now=datetime(2026, 11, 27, 9, 5),
        )


@pytest.mark.parametrize(
    "bad_question",
    ["", "MARKER_NO_LEAK_" + ("q" * 1000)],
)
def test_apply_decision_rejects_invalid_question_without_leaking_validation_error(
    bad_question: str,
) -> None:
    """question rỗng hoặc >1000 ký tự phải raise InterviewFlowError và bọc from None."""
    plan = _make_plan()
    raw = IsolatedInterviewSessionState.from_plan("sess_01", plan)
    started, first_dec = start_interview(raw, plan, now=NOW0)

    with pytest.raises(InterviewFlowError) as exc_info:
        apply_decision(
            started,
            plan,
            first_dec,
            turn_id="turn_1",
            question=bad_question,
            now=_step_clock(1),
            topic_id="T0",
        )

    err = exc_info.value
    assert err.__cause__ is None
    assert err.__context__ is None or err.__suppress_context__ is True
    formatted = "".join(traceback.format_exception(err))
    assert "ValidationError" not in formatted
    assert "MARKER_NO_LEAK_" not in formatted
    assert "MARKER_NO_LEAK_" not in str(err)


def test_apply_decision_rejects_duplicate_turn_id_without_leaking_validation_error() -> None:
    """turn_id trùng lượt cũ phải raise InterviewFlowError và bọc ValidationError bằng from None."""
    plan = _make_plan()
    limits = _make_limits()
    asked, _, step = _start_and_ask_first(plan, topic_id="T0")
    assess = PreliminaryAssessment(topic_status="solid", proposed_action="next_main")
    answered = record_answer(
        asked,
        plan,
        turn_id="turn_1",
        answer_raw="Trả lời câu 1.",
        assessment=assess,
        now=_step_clock(step),
    )
    step += 1
    dec = decide_next(answered, plan, assess, now=_step_clock(step), limits=limits)
    assert isinstance(dec, StageChangeDecision)

    with pytest.raises(InterviewFlowError) as exc_info:
        apply_decision(
            answered,
            plan,
            dec,
            turn_id="turn_1",
            question="How did you split the dataset?",
            now=_step_clock(step + 1),
            topic_id="T1",
        )

    err = exc_info.value
    assert err.__cause__ is None
    assert err.__context__ is None or err.__suppress_context__ is True
    assert "ValidationError" not in "".join(traceback.format_exception(err))


# --- 14. Kịch bản đầu-cuối ---


def _run_e2e_session(
    plan: PublicInterviewPlan,
    limits: FlowLimits,
    *,
    proposed_action: str,
    topic_status: TopicStatus,
    cover_r1: bool,
    cover_r2: bool,
    probe_type: ProbeType = "fundamental_drill_down",
) -> tuple[IsolatedInterviewSessionState, EndDecision]:
    """Chạy trọn một phiên giả lập từ from_plan tới EndDecision và kiểm round-trip JSON."""
    raw = IsolatedInterviewSessionState.from_plan("sess_e2e", plan)
    state, first_dec = start_interview(raw, plan, now=NOW0)
    state = IsolatedInterviewSessionState.model_validate_json(state.model_dump_json())

    state = apply_decision(
        state,
        plan,
        first_dec,
        turn_id="turn_1",
        question=first_dec.seed_question or "Please introduce yourself.",
        now=_step_clock(1),
        topic_id="T0",
    )
    state = IsolatedInterviewSessionState.model_validate_json(state.model_dump_json())

    step = 2
    turn_counter = 2
    while True:
        last = state.turns[-1]
        jd_ids: list[str] = []
        if cover_r1 and last.stage == "project_deep_dive" and not _is_jd_covered(state, "R1"):
            jd_ids.append("R1")
        if cover_r2 and last.stage == "technical" and not _is_jd_covered(state, "R2"):
            jd_ids.append("R2")

        assess = PreliminaryAssessment(
            topic_status=topic_status,
            jd_requirements_answered=jd_ids,
            proposed_action=proposed_action,  # type: ignore[arg-type]
            probe_type=probe_type if proposed_action == "probe" else None,
        )
        state = record_answer(
            state,
            plan,
            turn_id=last.turn_id,
            answer_raw="Ứng viên trả lời đầy đủ thông tin trong phạm vi mô phỏng.",
            assessment=assess,
            now=_step_clock(step),
        )
        state = IsolatedInterviewSessionState.model_validate_json(state.model_dump_json())
        step += 1

        decision = decide_next(state, plan, assess, now=_step_clock(step), limits=limits)
        step += 1
        if isinstance(decision, EndDecision):
            return state, decision

        target_stage = (
            decision.stage
            if isinstance(decision, (ProbeDecision, NextMainDecision))
            else decision.to_stage
        )
        topic_id = (
            decision.topic_id
            if isinstance(decision, ProbeDecision)
            else _first_topic_for_stage(plan, target_stage)
        )
        state = apply_decision(
            state,
            plan,
            decision,
            turn_id=f"turn_{turn_counter}",
            question=f"Câu hỏi mô phỏng bước {turn_counter}.",
            now=_step_clock(step),
            topic_id=topic_id,
        )
        state = IsolatedInterviewSessionState.model_validate_json(state.model_dump_json())
        turn_counter += 1
        step += 1


def test_e2e_always_next_main_jd_covered_unclear_ends_all_stages_done() -> None:
    """Kịch bản 1: luôn next_main, phủ JD trước bước 5 -> 9 câu, bỏ jd_gap, all_stages_done."""
    plan = _make_plan()
    limits = _make_limits()
    final_state, end_decision = _run_e2e_session(
        plan,
        limits,
        proposed_action="next_main",
        topic_status="unclear",
        cover_r1=True,
        cover_r2=True,
    )

    assert end_decision == EndDecision(reason="all_stages_done")
    assert final_state.main_questions_asked == 9
    for stage_name, expected_count in {
        "intro_project": 1,
        "project_deep_dive": 2,
        "skills": 2,
        "technical": 3,
        "jd_gap": 0,
        "scenario": 1,
    }.items():
        assert main_questions_in_stage(final_state, stage_name) == expected_count  # type: ignore[arg-type]

    transcript = Transcript(
        session_id=final_state.session_id,
        technical_language=final_state.technical_language,
        turns=final_state.turns,
    )
    assert len(transcript.turns) == 9


def test_e2e_always_next_main_jd_covered_solid_ends_enough_signal() -> None:
    """Kịch bản 2: luôn next_main, phủ đủ JD và các chủ đề solid -> kết thúc bằng enough_signal."""
    plan = _make_plan()
    limits = _make_limits()
    final_state, end_decision = _run_e2e_session(
        plan,
        limits,
        proposed_action="next_main",
        topic_status="solid",
        cover_r1=True,
        cover_r2=True,
    )

    assert end_decision == EndDecision(reason="enough_signal")
    assert final_state.main_questions_asked == 9
    assert main_questions_in_stage(final_state, "scenario") == 1


def test_e2e_always_probe_jd_covered_caps_two_probes_per_main() -> None:
    """Kịch bản 3: luôn probe -> 9 câu chính, 18 lượt hỏi vặn (2/câu), kết thúc all_stages_done."""
    plan = _make_plan()
    limits = _make_limits()
    final_state, end_decision = _run_e2e_session(
        plan,
        limits,
        proposed_action="probe",
        topic_status="unclear",
        cover_r1=True,
        cover_r2=True,
    )

    assert end_decision == EndDecision(reason="all_stages_done")
    assert final_state.main_questions_asked == 9
    probe_turns = [turn for turn in final_state.turns if turn.kind == "probe"]
    assert len(probe_turns) == 18
    assert main_questions_in_stage(final_state, "jd_gap") == 0

    transcript = Transcript(
        session_id=final_state.session_id,
        technical_language=final_state.technical_language,
        turns=final_state.turns,
    )
    assert len(transcript.turns) == 27


def test_e2e_uncovered_jd_reserves_scenario_with_default_budgets() -> None:
    """Kịch bản 4: R2 không phủ, ngân sách mặc định -> jd_gap=1, scenario=1."""
    plan = _make_plan()
    limits = _make_limits()
    final_state, end_decision = _run_e2e_session(
        plan,
        limits,
        proposed_action="next_main",
        topic_status="unclear",
        cover_r1=True,
        cover_r2=False,
    )

    assert end_decision == EndDecision(reason="main_question_limit")
    assert final_state.main_questions_asked == 10
    assert main_questions_in_stage(final_state, "jd_gap") == 1
    assert main_questions_in_stage(final_state, "scenario") == 1

    transcript = Transcript(
        session_id=final_state.session_id,
        technical_language=final_state.technical_language,
        turns=final_state.turns,
    )
    assert len(transcript.turns) == 10


def test_e2e_uncovered_jd_skips_jd_gap_when_nine_mains_used() -> None:
    """Kịch bản 5: 9 câu trước bước 5 -> bỏ qua jd_gap, vẫn có 1 câu scenario."""
    plan = _make_plan()
    limits = _make_limits(
        stage_main_budgets={
            "intro_project": 1,
            "project_deep_dive": 2,
            "skills": 2,
            "technical": 4,
            "jd_gap": 2,
            "scenario": 1,
        }
    )
    final_state, end_decision = _run_e2e_session(
        plan,
        limits,
        proposed_action="next_main",
        topic_status="unclear",
        cover_r1=True,
        cover_r2=False,
    )

    assert end_decision == EndDecision(reason="main_question_limit")
    assert final_state.main_questions_asked == 10
    assert main_questions_in_stage(final_state, "jd_gap") == 0
    assert main_questions_in_stage(final_state, "scenario") == 1


# --- 15. Ranh giới cô lập rubric và đồng hồ ---


def test_interview_flow_ast_no_forbidden_imports_or_clock_calls() -> None:
    """AST src/interview_flow.py không import vùng cấm và không tự đọc đồng hồ hệ thống."""
    flow_path = PROJECT_ROOT / "src" / "interview_flow.py"
    source = flow_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(flow_path))

    banned_prefixes = (
        "src.schemas.sealed",
        "src.agent1_evaluator",
        "src.worker",
        "src.adapters",
        "src.ports",
    )

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(banned_prefixes), alias.name
                assert "retriever" not in alias.name, alias.name
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not mod.startswith(banned_prefixes), mod
            assert "retriever" not in mod, mod
            if mod == "src.schemas":
                assert all(alias.name != "sealed" for alias in node.names)
            if mod == "time":
                assert all(alias.name != "time" for alias in node.names)
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                assert func.attr not in {"now", "utcnow", "today"}, func.attr
                if isinstance(func.value, ast.Name) and func.value.id == "time":
                    assert func.attr != "time"
            elif isinstance(func, ast.Name):
                assert func.id not in {"utcnow"}, func.id


@pytest.mark.parametrize(
    "model_cls",
    [
        ProbeDecision,
        NextMainDecision,
        StageChangeDecision,
        EndDecision,
        PreliminaryAssessment,
    ],
)
def test_flow_models_json_schema_exclude_rubric_fields_and_enforce_strict_config(
    model_cls: type[BaseModel],
) -> None:
    """Các model decision và assessment dùng extra='forbid', frozen=True và sạch trường rubric."""
    assert model_cls.model_config.get("extra") == "forbid"
    assert model_cls.model_config.get("frozen") is True
    assert set(model_cls.model_fields.keys()).isdisjoint(_RUBRIC_FORBIDDEN_FIELDS)

    schema_text = json.dumps(model_cls.model_json_schema(), ensure_ascii=False)
    for keyword in _RUBRIC_FORBIDDEN_FIELDS:
        assert keyword not in schema_text
