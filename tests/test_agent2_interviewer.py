"""Unit tests cho bộ điều phối lượt phỏng vấn Agent 2 (`src.agent2_interviewer.interviewer`)."""

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from src.adapters.fake_llm import FakeLLM, FakeLLMCall
from src.agent2_interviewer.interviewer import (
    Interviewer,
    InterviewStep,
    _seed_is_usable,
    pick_next_topic,
)
from src.agent2_interviewer.schemas import ForcedQuestion, InterviewerDecision
from src.core.config import Settings
from src.core.errors import (
    ExternalProviderError,
    InputValidationError,
    InterviewFlowError,
    LLMOutputError,
)
from src.interview_flow import (
    HR_STAGES,
    EndReason,
    FlowLimits,
    ProposedAction,
    language_for_stage,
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
)

NOW0 = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)
_EVIDENCE_R1 = "EVIDENCE_GUARD_R1_SECRET_MARKER"
_EVIDENCE_R2 = "EVIDENCE_GUARD_R2_SECRET_MARKER"
_T3_FORCED_Q = "Với chatbot RAG của bạn, bạn biết bước truy xuất đang tốt hay tệ bằng cách nào?"


def _make_limits(
    *,
    max_main_questions: int = 10,
    time_limit_minutes: int = 30,
    max_probes_per_main: int = 2,
    budgets: dict[str, int] | None = None,
) -> FlowLimits:
    """Tạo FlowLimits tùy chỉnh cho các kịch bản kiểm thử điều phối."""
    default_budgets = {
        "intro_project": 1,
        "project_deep_dive": 2,
        "skills": 2,
        "technical": 3,
        "jd_gap": 2,
        "scenario": 1,
    }
    if budgets is not None:
        default_budgets.update(budgets)
    return FlowLimits(
        max_main_questions=max_main_questions,
        time_limit=timedelta(minutes=time_limit_minutes),
        max_probes_per_main=max_probes_per_main,
        stage_main_budgets=default_budgets,  # type: ignore[arg-type]
    )


def _make_plan(
    *,
    technical_language: Language = "vi",
    hr_language: Language = "en",
    t4_seed: str | None = None,
    t1_seed: str | None = None,
) -> PublicInterviewPlan:
    """Tạo PublicInterviewPlan giả khớp bộ chủ đề T1..T5 và 2 yêu cầu JD R1, R2.

    Mặc định T1 (project_deep_dive) không có seed nên câu đầu của giai đoạn này do LLM viết
    (lời gọi ForcedQuestion).
    """
    return PublicInterviewPlan(
        technical_language=technical_language,
        hr_language=hr_language,
        jd_requirements=[
            JdRequirement(
                id="R1",
                summary="Phòng tránh rò rỉ dữ liệu khi tiền xử lý.",
                evidence=_EVIDENCE_R1,
                topic="ML_Fundamentals",
                difficulty_tier="fundamental",
                importance="must",
            ),
            JdRequirement(
                id="R2",
                summary="Đánh giá hệ thống RAG bằng chỉ số truy hồi và độ trung thực.",
                evidence=_EVIDENCE_R2,
                topic="GenAI_RAG_Agents",
                difficulty_tier="advanced",
                importance="must",
            ),
        ],
        stage_plan=StagePlan(
            goals=[
                StageGoal(
                    stage="intro_project",
                    objective="Giới thiệu bản thân và dự án AI chính bằng tiếng Anh.",
                    seed_question="Could you introduce yourself and explain your main AI project?",
                ),
                StageGoal(
                    stage="project_deep_dive",
                    objective="Đào sâu quyết định kỹ thuật và dữ liệu trong dự án.",
                ),
                StageGoal(
                    stage="skills",
                    objective="Kiểm tra các kỹ năng ứng viên tự khai báo.",
                    seed_question="Bạn sử dụng PyTorch như thế nào trong quá trình huấn luyện?",
                ),
                StageGoal(
                    stage="technical",
                    objective="Kiểm tra kiến thức nền tảng ML/DL và GenAI.",
                ),
                StageGoal(
                    stage="jd_gap",
                    objective="Kiểm tra các yêu cầu JD còn thiếu.",
                ),
                StageGoal(
                    stage="scenario",
                    objective="Kiểm tra tư duy xử lý tình huống thực tế.",
                    seed_question="Khi mô hình suy giảm chất lượng trên production, bạn làm gì?",
                ),
            ],
            projects=["Chatbot hỏi đáp tài liệu nội bộ bằng RAG."],
            skills=["PyTorch", "RAG"],
        ),
        topics=[
            TopicPublic(
                topic_id="T1",
                name="Chia tập dữ liệu trong dự án",
                stage="project_deep_dive",
                jd_requirement_ids=["R1"],
                seed_question=t1_seed,
                probe_hints=["Hỏi thêm thời điểm chuẩn hóa đặc trưng."],
            ),
            TopicPublic(
                topic_id="T2",
                name="Huấn luyện mô hình với PyTorch",
                stage="skills",
                jd_requirement_ids=[],
                seed_question="Bạn xử lý mất cân bằng dữ liệu khi huấn luyện PyTorch thế nào?",
                probe_hints=["Kiểm tra lựa chọn hàm loss."],
            ),
            TopicPublic(
                topic_id="T3",
                name="Đánh giá hệ thống truy xuất RAG",
                stage="technical",
                jd_requirement_ids=["R2"],
                seed_question=(
                    "Bạn đo chất lượng bước truy xuất và sinh câu trả lời trong RAG ra sao?"
                ),
                probe_hints=["Hỏi cách tách đánh giá retriever và generator."],
            ),
            TopicPublic(
                topic_id="T4",
                name="Kiểm soát overfitting ở mô hình học sâu",
                stage="technical",
                jd_requirement_ids=[],
                seed_question=t4_seed,
                probe_hints=["Đào sâu tác động của dropout và weight decay."],
            ),
            TopicPublic(
                topic_id="T5",
                name="Xử lý suy giảm mô hình sau triển khai",
                stage="scenario",
                jd_requirement_ids=[],
                seed_question=None,
                probe_hints=["Hỏi cách phát hiện drift và kế hoạch rollback."],
            ),
        ],
        glossary=["PyTorch", "RAG"],
    )


def _turn_id_gen() -> Callable[[], str]:
    """Tạo bộ sinh turn_id tất định dạng turn_001, turn_002..."""
    counter = 0

    def _next() -> str:
        nonlocal counter
        counter += 1
        return f"turn_{counter:03d}"

    return _next


def _decision(
    *,
    action: ProposedAction = "next_main",
    question: str = "Câu hỏi tiếp theo từ LLM?",
    topic_status: TopicStatus = "solid",
    jd_ids: list[str] | None = None,
    probe_type: ProbeType | None = None,
    assessment: str = "Ứng viên trả lời đúng trọng tâm.",
) -> InterviewerDecision:
    """Tạo InterviewerDecision giả gọn cho các kịch bản FakeLLM."""
    return InterviewerDecision(
        answer_assessment=assessment,
        topic_status=topic_status,
        jd_requirements_answered=jd_ids or [],
        action=action,
        probe_type=probe_type,
        question=question,
    )


def _last_context(call: FakeLLMCall) -> str:
    """Khối bối cảnh ở message cuối (phần sau câu trả lời của ứng viên)."""
    return call.messages[-1].content.split("</candidate_answer>", maxsplit=1)[1]


def _advance_to_technical_t3(
    plan: PublicInterviewPlan,
    limits: FlowLimits,
    *,
    cover_r1: bool = False,
) -> tuple[Interviewer, FakeLLM, InterviewStep, datetime]:
    """Đi qua intro -> project_deep_dive -> skills -> tới câu đầu T3 của technical."""
    decisions = [
        _decision(action="end_stage", question=""),
        _decision(action="end_stage", jd_ids=["R1"] if cover_r1 else [], question=""),
        _decision(action="end_stage", question=""),
    ]
    # Mỗi lần chuyển giai đoạn đều gọi LLM lần 2 để viết câu nối mạch.
    forced = [
        ForcedQuestion(question="How did you split data and avoid leakage in your project?"),
        ForcedQuestion(question="Bạn xử lý lệch lớp trong chatbot đó bằng PyTorch ra sao?"),
        ForcedQuestion(question=_T3_FORCED_Q),
    ]
    fake = FakeLLM(structured_responses={InterviewerDecision: decisions, ForcedQuestion: forced})
    interviewer = Interviewer(
        fake,
        limits=limits,
        settings=Settings(_env_file=None),
        new_turn_id=_turn_id_gen(),
    )
    init_state = IsolatedInterviewSessionState.from_plan("sess_adv_01", plan)
    step = interviewer.start(init_state, plan, now=NOW0)
    t = NOW0
    for answer in (
        "Hi, I built a RAG chatbot for internal docs.",
        "I split data before scaling features.",
        "I used weighted cross-entropy loss in PyTorch.",
    ):
        t = t + timedelta(seconds=20)
        assert step.question_turn is not None
        step = asyncio.run(
            interviewer.respond(
                step.state,
                plan,
                turn_id=step.question_turn.turn_id,
                answer=answer,
                now=t,
            )
        )
    return interviewer, fake, step, t


def test_start_opens_intro_without_calling_llm() -> None:
    """Ca 16: start không gọi LLM, mở lượt 1 main ở intro_project dùng seed tiếng Anh."""
    plan = _make_plan()
    limits = _make_limits()
    fake = FakeLLM()
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    initial = IsolatedInterviewSessionState.from_plan("sess_16", plan)

    step = interviewer.start(initial, plan, now=NOW0)

    assert fake.calls == []
    assert step.llm_calls == 0
    assert step.forced is False
    assert step.end_reason is None
    assert step.language == "en"
    assert step.question_turn is not None
    assert step.question_turn.kind == "main"
    assert step.question_turn.stage == "intro_project"
    assert step.question_turn.question == plan.stage_plan.goal_for("intro_project").seed_question
    assert step.state.started_at == NOW0
    assert len(step.state.turns) == 1


def test_start_twice_raises_interview_flow_error() -> None:
    """Ca 17: gọi start lần hai trên state đã bắt đầu báo InterviewFlowError."""
    plan = _make_plan()
    interviewer = Interviewer(FakeLLM(), limits=_make_limits(), new_turn_id=_turn_id_gen())
    initial = IsolatedInterviewSessionState.from_plan("sess_17", plan)

    first = interviewer.start(initial, plan, now=NOW0)
    with pytest.raises(InterviewFlowError):
        interviewer.start(first.state, plan, now=NOW0 + timedelta(seconds=5))


def test_respond_next_main_uses_llm_question_and_preselected_topic() -> None:
    """Ca 18: lượt thường LLM chọn next_main khi còn ngân sách dùng câu của LLM và chủ đề gợi ý."""
    plan = _make_plan()
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits)
    assert step_t3.question_turn is not None
    assert step_t3.question_turn.topic_id == "T3"

    expected_topic = pick_next_topic(step_t3.state, plan, "technical")
    assert expected_topic is not None
    assert expected_topic.topic_id == "T4"

    llm_q = "Bạn giải thích cơ chế chống overfitting bằng dropout được không?"
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [_decision(action="next_main", question=llm_q, jd_ids=["R2"])]
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    step = asyncio.run(
        interviewer.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em đánh giá Recall@K cho retriever và faithfulness cho generator.",
            now=t + timedelta(seconds=20),
        )
    )

    assert len(fake.calls) == 1
    assert fake.calls[0].role == "interviewer"
    assert step.llm_calls == 1
    assert step.forced is False
    assert step.question_turn is not None
    assert step.question_turn.kind == "main"
    assert step.question_turn.question == llm_q
    assert step.question_turn.topic_id == expected_topic.topic_id


def test_respond_probe_creates_probe_turn_on_same_topic_and_index() -> None:
    """Ca 19: LLM đề xuất probe hợp lệ tạo lượt probe giữ nguyên topic_id và main_question_index."""
    plan = _make_plan()
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits)
    assert step_t3.question_turn is not None
    main_idx = step_t3.question_turn.main_question_index

    probe_q = "Nếu tài liệu đúng đứng thứ 10 nhưng câu trả lời vẫn sai thì chỉ số nào phản ánh?"
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(
                    action="probe",
                    probe_type="counter_example",
                    topic_status="weak",
                    question=probe_q,
                )
            ]
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    step = asyncio.run(
        interviewer.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em chỉ đo độ chính xác câu trả lời cuối.",
            now=t + timedelta(seconds=20),
        )
    )

    assert step.llm_calls == 1
    assert step.forced is False
    assert step.question_turn is not None
    assert step.question_turn.kind == "probe"
    assert step.question_turn.probe_type == "counter_example"
    assert step.question_turn.topic_id == "T3"
    assert step.question_turn.main_question_index == main_idx
    assert step.question_turn.question == probe_q


def test_third_probe_forced_to_next_main_passes_topic_seed_as_reference() -> None:
    """Ca 20a: đòi probe lần 3 bị ép sang next_main, seed của chủ đề kế vào prompt lời gọi 2."""
    t4_seed = "Bạn kiểm soát overfitting trong mạng nơ-ron sâu bằng cách nào?"
    plan = _make_plan(t4_seed=t4_seed)
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits)

    probe_decisions = [
        _decision(
            action="probe",
            probe_type="fundamental_drill_down",
            topic_status="weak",
            question="Câu hỏi vặn 1?",
        ),
        _decision(
            action="probe",
            probe_type="counter_example",
            topic_status="weak",
            question="Câu hỏi vặn 2?",
        ),
    ]
    setup_fake = FakeLLM(structured_responses={InterviewerDecision: probe_decisions})
    setup_iv = Interviewer(setup_fake, limits=limits, new_turn_id=_turn_id_gen())
    step = step_t3
    for idx in range(2):
        t = t + timedelta(seconds=15)
        assert step.question_turn is not None
        step = asyncio.run(
            setup_iv.respond(
                step.state,
                plan,
                turn_id=step.question_turn.turn_id,
                answer=f"Trả lời thăm dò lượt {idx + 1}.",
                now=t,
            )
        )

    probe3_q = "Câu hỏi vặn lần 3 không được phép dùng?"
    forced_q = "Khi huấn luyện mô hình đó, dấu hiệu nào cho bạn biết nó đang học vẹt?"
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(
                    action="probe",
                    probe_type="ablation_probe",
                    topic_status="weak",
                    question=probe3_q,
                )
            ],
            ForcedQuestion: [ForcedQuestion(question=forced_q)],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    assert step.question_turn is not None
    forced_step = asyncio.run(
        interviewer.respond(
            step.state,
            plan,
            turn_id=step.question_turn.turn_id,
            answer="Trả lời sau 2 lượt hỏi vặn.",
            now=t + timedelta(seconds=15),
        )
    )

    assert forced_step.llm_calls == 2
    assert fake.calls[1].output_type is ForcedQuestion
    assert t4_seed in _last_context(fake.calls[1])
    assert forced_step.forced is True
    assert forced_step.question_turn is not None
    assert forced_step.question_turn.kind == "main"
    assert forced_step.question_turn.topic_id == "T4"
    assert forced_step.question_turn.question == forced_q


def test_third_probe_forced_to_next_main_calls_forced_llm_when_no_seed() -> None:
    """Ca 20b: đòi probe lần 3 bị ép sang next_main không có seed -> gọi LLM lần 2."""
    plan = _make_plan(t4_seed=None)
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits)

    setup_fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(
                    action="probe",
                    probe_type="fundamental_drill_down",
                    topic_status="weak",
                    question="Hỏi vặn 1?",
                ),
                _decision(
                    action="probe",
                    probe_type="counter_example",
                    topic_status="weak",
                    question="Hỏi vặn 2?",
                ),
            ]
        }
    )
    setup_iv = Interviewer(setup_fake, limits=limits, new_turn_id=_turn_id_gen())
    step = step_t3
    for idx in range(2):
        t = t + timedelta(seconds=15)
        assert step.question_turn is not None
        step = asyncio.run(
            setup_iv.respond(
                step.state,
                plan,
                turn_id=step.question_turn.turn_id,
                answer=f"Trả lời thăm dò {idx + 1}.",
                now=t,
            )
        )

    probe3_q = "Câu hỏi vặn lần 3 bị chặn?"
    forced_q = "Hãy giải thích cách bạn giảm overfitting cho mô hình học sâu?"
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(
                    action="probe",
                    probe_type="ablation_probe",
                    topic_status="weak",
                    question=probe3_q,
                )
            ],
            ForcedQuestion: [ForcedQuestion(question=forced_q)],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    assert step.question_turn is not None
    forced_step = asyncio.run(
        interviewer.respond(
            step.state,
            plan,
            turn_id=step.question_turn.turn_id,
            answer="Em vẫn chưa rõ phần này.",
            now=t + timedelta(seconds=15),
        )
    )

    assert forced_step.llm_calls == 2
    assert len(fake.calls) == 2
    assert fake.calls[1].output_type is ForcedQuestion
    assert forced_step.forced is True
    assert forced_step.question_turn is not None
    assert forced_step.question_turn.kind == "main"
    assert forced_step.question_turn.topic_id == "T4"
    assert forced_step.question_turn.question == forced_q
    assert forced_step.question_turn.question != probe3_q


def test_end_stage_skills_to_technical_passes_t3_seed_as_reference() -> None:
    """Ca 21: rời skills sang technical gọi LLM lần 2, seed của T3 chỉ là hướng hỏi tham khảo."""
    plan = _make_plan()
    limits = _make_limits()
    _, fake, step_t3, _ = _advance_to_technical_t3(plan, limits)

    # Lời gọi cuối cùng trong _advance_to_technical_t3 chính là chuyển từ skills -> technical.
    assert len(fake.calls) == 6  # 3 InterviewerDecision + 3 ForcedQuestion
    assert step_t3.llm_calls == 2
    assert step_t3.forced is True
    assert step_t3.language == "vi"
    assert step_t3.question_turn is not None
    assert step_t3.question_turn.stage == "technical"
    assert step_t3.question_turn.topic_id == "T3"
    t3_seed = next(topic.seed_question for topic in plan.topics if topic.topic_id == "T3")
    assert t3_seed is not None
    assert t3_seed in _last_context(fake.calls[-1])
    assert step_t3.question_turn.question == _T3_FORCED_Q


def test_stage_change_to_project_deep_dive_passes_vi_seed_as_reference() -> None:
    """Ca 22: sang project_deep_dive gọi LLM lần 2, prompt có seed T1 và câu trả lời vừa rồi."""
    t1_seed = "Trong dự án chính, bạn đã chia tập dữ liệu và xử lý rò rỉ như thế nào?"
    plan = _make_plan(t1_seed=t1_seed)
    limits = _make_limits()
    forced_q = "Với chatbot RAG bạn vừa kể, bạn tách dữ liệu đánh giá ra như thế nào?"
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [_decision(action="end_stage", question="")],
            ForcedQuestion: [ForcedQuestion(question=forced_q)],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    init_state = IsolatedInterviewSessionState.from_plan("sess_22", plan)
    s0 = interviewer.start(init_state, plan, now=NOW0)
    assert s0.question_turn is not None

    s1 = asyncio.run(
        interviewer.respond(
            s0.state,
            plan,
            turn_id=s0.question_turn.turn_id,
            answer="Hi, I am a final year student building a RAG chatbot.",
            now=NOW0 + timedelta(seconds=20),
        )
    )

    assert s1.llm_calls == 2
    assert len(fake.calls) == 2
    assert t1_seed in _last_context(fake.calls[1])
    assert "building a RAG chatbot" in fake.calls[1].messages[-1].content
    assert s1.forced is True
    assert s1.language == "vi"
    assert s1.question_turn is not None
    assert s1.question_turn.stage == "project_deep_dive"
    assert s1.question_turn.topic_id == "T1"
    assert s1.question_turn.question == forced_q


def test_stage_change_to_project_deep_dive_without_seed_calls_forced_llm() -> None:
    """Ca 22b: T1 không có seed thì gọi LLM lần 2 viết câu theo công tắc ngôn ngữ (tiếng Việt)."""
    plan = _make_plan()
    limits = _make_limits()
    vi_forced = "Trong dự án chính, bạn chia tập dữ liệu thế nào để tránh rò rỉ?"
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [_decision(action="end_stage", question="")],
            ForcedQuestion: [ForcedQuestion(question=vi_forced)],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    init_state = IsolatedInterviewSessionState.from_plan("sess_22b", plan)
    s0 = interviewer.start(init_state, plan, now=NOW0)
    assert s0.question_turn is not None

    s1 = asyncio.run(
        interviewer.respond(
            s0.state,
            plan,
            turn_id=s0.question_turn.turn_id,
            answer="Hi, I am a final year student building a RAG chatbot.",
            now=NOW0 + timedelta(seconds=20),
        )
    )

    assert s1.llm_calls == 2
    assert len(fake.calls) == 2
    assert fake.calls[1].output_type is ForcedQuestion
    assert s1.forced is True
    assert s1.language == "vi"
    assert s1.question_turn is not None
    assert s1.question_turn.stage == "project_deep_dive"
    assert s1.question_turn.topic_id == "T1"
    assert s1.question_turn.question == vi_forced


def test_stage_change_to_scenario_passes_stage_seed_and_attaches_t5_topic_id() -> None:
    """Ca 23: T5 không có seed nên hướng hỏi lấy từ StageGoal scenario, vẫn gắn topic_id='T5'."""
    plan = _make_plan()
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits, cover_r1=True)
    assert step_t3.question_turn is not None

    forced_q = "Say your RAG chatbot gets worse a month after launch, what do you check first?"
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [_decision(action="end_stage", jd_ids=["R2"], question="")],
            ForcedQuestion: [ForcedQuestion(question=forced_q)],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    step_scen = asyncio.run(
        interviewer.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em đánh giá Recall@K và faithfulness cho pipeline RAG.",
            now=t + timedelta(seconds=20),
        )
    )

    assert step_scen.llm_calls == 2
    assert step_scen.forced is True
    assert step_scen.question_turn is not None
    assert step_scen.question_turn.stage == "scenario"
    assert step_scen.question_turn.topic_id == "T5"
    stage_seed = plan.stage_plan.goal_for("scenario").seed_question
    assert stage_seed is not None
    assert stage_seed in _last_context(fake.calls[1])
    assert step_scen.question_turn.question == forced_q


def test_skips_jd_gap_when_all_jd_requirements_covered() -> None:
    """Ca 24: bỏ qua jd_gap khi cả R1 và R2 đều đã phủ trước lúc rời technical."""
    plan = _make_plan()
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits, cover_r1=True)
    assert step_t3.question_turn is not None

    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [_decision(action="end_stage", jd_ids=["R2"], question="")],
            ForcedQuestion: [ForcedQuestion(question="What would you check first in production?")],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    step_next = asyncio.run(
        interviewer.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em đánh giá RAG bằng Recall@K và kiểm tra groundedness.",
            now=t + timedelta(seconds=20),
        )
    )

    assert step_next.state.current_stage == "scenario"
    assert step_next.question_turn is not None
    assert step_next.question_turn.stage == "scenario"


def test_jd_gap_without_topic_or_seed_calls_forced_llm_with_uncovered_jd_ids() -> None:
    """Ca 25: vào jd_gap không có chủ đề/seed phải gọi LLM lần 2 và đưa id JD thiếu vào prompt."""
    plan = _make_plan()
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits, cover_r1=True)
    assert step_t3.question_turn is not None

    gap_q = "Bạn đo lường và cải thiện chất lượng truy xuất của hệ thống RAG như thế nào?"
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [_decision(action="end_stage", jd_ids=[], question="")],
            ForcedQuestion: [ForcedQuestion(question=gap_q)],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    step_gap = asyncio.run(
        interviewer.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em chưa từng đo riêng từng phần của RAG.",
            now=t + timedelta(seconds=20),
        )
    )

    assert step_gap.llm_calls == 2
    assert len(fake.calls) == 2
    assert step_gap.forced is True
    assert step_gap.question_turn is not None
    assert step_gap.question_turn.stage == "jd_gap"
    assert step_gap.question_turn.topic_id is None
    assert step_gap.question_turn.question == gap_q
    assert "R2" in fake.calls[1].messages[-1].content


def test_time_limit_ends_interview_and_still_records_answer() -> None:
    """Ca 26: chạm trần thời gian kết thúc với time_limit nhưng vẫn ghi nhận câu trả lời cuối."""
    plan = _make_plan()
    limits = _make_limits(time_limit_minutes=30)
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [_decision(action="next_main", question="Câu hỏi không dùng?")]
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    init_state = IsolatedInterviewSessionState.from_plan("sess_26", plan)
    s0 = interviewer.start(init_state, plan, now=NOW0)
    assert s0.question_turn is not None

    final_answer = "Đây là câu trả lời ngay mốc hết giờ."
    end_step = asyncio.run(
        interviewer.respond(
            s0.state,
            plan,
            turn_id=s0.question_turn.turn_id,
            answer=final_answer,
            now=NOW0 + limits.time_limit,
        )
    )

    assert end_step.llm_calls == 1
    assert end_step.forced is False
    assert end_step.end_reason == "time_limit"
    assert end_step.question_turn is None
    assert end_step.language is None
    assert end_step.state.turns[-1].answer_raw == final_answer


def test_scenario_end_reasons_enough_signal_and_all_stages_done() -> None:
    """Ca 27: scenario đủ tín hiệu -> enough_signal; còn thiếu -> all_stages_done."""
    plan = _make_plan()
    limits = _make_limits()

    # Nhánh 1: qua hết T1–T4 để không còn chủ đề chấm điểm 'unclear' và phủ hết R1, R2.
    decisions_enough = [
        _decision(action="end_stage", question=""),  # intro -> project_deep_dive (T1)
        _decision(action="end_stage", jd_ids=["R1"], question=""),  # T1 -> skills (T2)
        _decision(action="end_stage", question=""),  # T2 -> technical (T3)
        _decision(
            action="next_main",
            jd_ids=["R2"],
            question="Bạn kiểm soát overfitting như thế nào?",
        ),  # T3 -> T4
        _decision(action="end_stage", question=""),  # T4 -> scenario (T5)
        _decision(action="end_stage", topic_status="solid", question=""),  # T5 -> enough_signal
    ]
    fake1 = FakeLLM(
        structured_responses={
            InterviewerDecision: decisions_enough,
            ForcedQuestion: [
                ForcedQuestion(question=f"Câu nối mạch khi chuyển giai đoạn {idx}?")
                for idx in range(1, 5)
            ],
        }
    )
    iv1 = Interviewer(fake1, limits=limits, new_turn_id=_turn_id_gen())
    step1 = iv1.start(IsolatedInterviewSessionState.from_plan("sess_27a", plan), plan, now=NOW0)
    t = NOW0
    for ans in (
        "Hi, I built a RAG app.",
        "I fitted scaler on train only.",
        "I handled class imbalance in PyTorch.",
        "I measured Recall@K and faithfulness.",
        "I used dropout and early stopping.",
        "I monitored drift and rolled back safely.",
    ):
        t = t + timedelta(seconds=20)
        assert step1.question_turn is not None
        step1 = asyncio.run(
            iv1.respond(step1.state, plan, turn_id=step1.question_turn.turn_id, answer=ans, now=t)
        )
    assert step1.end_reason == "enough_signal"
    assert step1.question_turn is None

    # Nhánh 2: bỏ qua T4 nên T4 vẫn unclear khi kết thúc scenario -> all_stages_done.
    _, _, step_t3, t2 = _advance_to_technical_t3(plan, limits, cover_r1=True)
    fake2 = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(action="end_stage", jd_ids=["R2"], question=""),
                _decision(action="end_stage", topic_status="solid", question=""),
            ],
            ForcedQuestion: [ForcedQuestion(question="What would you check first?")],
        }
    )
    iv2 = Interviewer(fake2, limits=limits, new_turn_id=_turn_id_gen())
    assert step_t3.question_turn is not None
    step_scen = asyncio.run(
        iv2.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em đánh giá RAG bằng Recall@K.",
            now=t2 + timedelta(seconds=20),
        )
    )
    assert step_scen.question_turn is not None
    end_all = asyncio.run(
        iv2.respond(
            step_scen.state,
            plan,
            turn_id=step_scen.question_turn.turn_id,
            answer="Em kiểm tra log và rollback phiên bản trước.",
            now=t2 + timedelta(seconds=40),
        )
    )
    assert end_all.end_reason == "all_stages_done"
    assert end_all.question_turn is None


def test_jd_coverage_filters_unknown_ids_and_blank_answer_covers_nothing() -> None:
    """Ca 28: lọc id JD ngoài kế hoạch; trả lời toàn khoảng trắng vẫn gọi LLM nhưng không phủ gì."""
    plan = _make_plan()
    limits = _make_limits()
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(action="end_stage", jd_ids=["R1", "R99"], question=""),
                _decision(action="next_main", jd_ids=["R2"], question="Follow up?"),
            ],
            ForcedQuestion: [
                ForcedQuestion(question="How did you design data splitting in your project?"),
            ],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    s0 = interviewer.start(IsolatedInterviewSessionState.from_plan("sess_28", plan), plan, now=NOW0)
    assert s0.question_turn is not None
    t1_id = s0.question_turn.turn_id

    s1 = asyncio.run(
        interviewer.respond(
            s0.state,
            plan,
            turn_id=t1_id,
            answer="Tôi đã tách train/test trước khi xử lý đặc trưng.",
            now=NOW0 + timedelta(seconds=15),
        )
    )
    cov_by_id = {e.jd_requirement_id: e.answered_turn_ids for e in s1.state.jd_coverage}
    assert cov_by_id == {"R1": [t1_id], "R2": []}

    assert s1.question_turn is not None
    s2 = asyncio.run(
        interviewer.respond(
            s1.state,
            plan,
            turn_id=s1.question_turn.turn_id,
            answer="   \t\n  ",
            now=NOW0 + timedelta(seconds=30),
        )
    )
    assert len(fake.calls) == 3  # 2 lời gọi decision + 1 forced question ở lượt 1
    cov_after_blank = {e.jd_requirement_id: e.answered_turn_ids for e in s2.state.jd_coverage}
    assert cov_after_blank == {"R1": [t1_id], "R2": []}


def test_retry_on_decision_violations_and_fail_when_retries_zero() -> None:
    """Ca 29: tự thử lại khi vi phạm ngữ nghĩa (kèm JSON cũ và lỗi); hết lượt thì raise."""
    plan = _make_plan()
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits)
    assert step_t3.question_turn is not None

    bad_decision = _decision(action="next_main", question="")
    good_q = "Bạn phân tích trade-off giữa bias và variance như thế nào?"
    good_decision = _decision(action="next_main", question=good_q)

    fake_retry = FakeLLM(structured_responses={InterviewerDecision: [bad_decision, good_decision]})
    iv_retry = Interviewer(
        fake_retry,
        limits=limits,
        settings=Settings(_env_file=None, interviewer_semantic_retries=1),
        new_turn_id=_turn_id_gen(),
    )
    step = asyncio.run(
        iv_retry.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em dùng Recall@K.",
            now=t + timedelta(seconds=20),
        )
    )

    assert step.llm_calls == 2
    assert len(fake_retry.calls) == 2
    assert step.question_turn is not None
    assert step.question_turn.question == good_q

    first_msgs = fake_retry.calls[0].messages
    second_msgs = fake_retry.calls[1].messages
    assert len(second_msgs) == len(first_msgs) + 2
    assert second_msgs[: len(first_msgs)] == first_msgs
    assert second_msgs[-2].role == "assistant"
    assert json.loads(second_msgs[-2].content)["action"] == "next_main"
    assert second_msgs[-1].role == "user"
    assert len(second_msgs[-1].content.strip()) > 0

    fake_no_retry = FakeLLM(structured_responses={InterviewerDecision: [bad_decision]})
    iv_no_retry = Interviewer(
        fake_no_retry,
        limits=limits,
        settings=Settings(_env_file=None, interviewer_semantic_retries=0),
        new_turn_id=_turn_id_gen(),
    )
    with pytest.raises(LLMOutputError):
        asyncio.run(
            iv_no_retry.respond(
                step_t3.state,
                plan,
                turn_id=step_t3.question_turn.turn_id,
                answer="Em dùng Recall@K.",
                now=t + timedelta(seconds=20),
            )
        )
    assert len(fake_no_retry.calls) == 1


def test_retry_exhausted_for_forced_question_raises_llm_output_error() -> None:
    """Ca 30: ForcedQuestion rỗng 2 lần liên tiếp (retries=1) raise LLMOutputError và giữ state."""
    plan = _make_plan()
    limits = _make_limits()
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [_decision(action="end_stage", question="")],
            ForcedQuestion: [ForcedQuestion(question=""), ForcedQuestion(question="   ")],
        }
    )
    interviewer = Interviewer(
        fake,
        limits=limits,
        settings=Settings(_env_file=None, interviewer_semantic_retries=1),
        new_turn_id=_turn_id_gen(),
    )
    s0 = interviewer.start(IsolatedInterviewSessionState.from_plan("sess_30", plan), plan, now=NOW0)
    snapshot = s0.state.model_dump()
    assert s0.question_turn is not None

    with pytest.raises(LLMOutputError):
        asyncio.run(
            interviewer.respond(
                s0.state,
                plan,
                turn_id=s0.question_turn.turn_id,
                answer="Hi, I built an ML pipeline.",
                now=NOW0 + timedelta(seconds=15),
            )
        )

    assert len(fake.calls) == 3
    assert s0.state.model_dump() == snapshot


def test_external_provider_error_propagates_and_keeps_state_unchanged() -> None:
    """Ca 31: lỗi nhà cung cấp LLM đi thẳng ra ngoài và không làm thay đổi state đầu vào."""
    plan = _make_plan()
    limits = _make_limits()
    fake = FakeLLM(
        structured_responses={InterviewerDecision: [ExternalProviderError("Provider timeout")]}
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    s0 = interviewer.start(IsolatedInterviewSessionState.from_plan("sess_31", plan), plan, now=NOW0)
    snapshot = s0.state.model_dump()
    assert s0.question_turn is not None

    with pytest.raises(ExternalProviderError, match="Provider timeout"):
        asyncio.run(
            interviewer.respond(
                s0.state,
                plan,
                turn_id=s0.question_turn.turn_id,
                answer="My project uses PyTorch.",
                now=NOW0 + timedelta(seconds=15),
            )
        )

    assert s0.state.model_dump() == snapshot


def test_early_validation_fails_without_calling_llm() -> None:
    """Ca 32: mọi kiểm tra sớm thất bại trước khi gọi LLM (fake.calls luôn rỗng)."""
    plan = _make_plan()
    limits = _make_limits()
    fake = FakeLLM()
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())

    unstarted = IsolatedInterviewSessionState.from_plan("sess_32", plan)
    with pytest.raises(InterviewFlowError):
        asyncio.run(
            interviewer.respond(
                unstarted,
                plan,
                turn_id="turn_001",
                answer="Chưa bắt đầu.",
                now=NOW0,
            )
        )

    started = interviewer.start(unstarted, plan, now=NOW0)
    assert started.question_turn is not None

    with pytest.raises(InterviewFlowError):
        asyncio.run(
            interviewer.respond(
                started.state,
                plan,
                turn_id="wrong_turn_id",
                answer="Sai turn_id.",
                now=NOW0 + timedelta(seconds=10),
            )
        )

    with pytest.raises(InterviewFlowError):
        asyncio.run(
            interviewer.respond(
                started.state,
                plan,
                turn_id=started.question_turn.turn_id,
                answer="Mốc thời gian naive.",
                now=datetime(2026, 11, 28, 9, 1),
            )
        )

    with pytest.raises(InputValidationError):
        asyncio.run(
            interviewer.respond(
                started.state,
                plan,
                turn_id=started.question_turn.turn_id,
                answer="x" * 4001,
                now=NOW0 + timedelta(seconds=10),
            )
        )

    assert fake.calls == []

    # Sau khi phiên đã kết thúc (không còn lượt chờ), gọi tiếp phải báo InterviewFlowError mà không
    # gọi LLM.
    fake_end = FakeLLM(
        structured_responses={
            InterviewerDecision: [_decision(action="next_main", question="Bỏ qua")]
        }
    )
    iv_end = Interviewer(fake_end, limits=limits, new_turn_id=_turn_id_gen())
    ended = asyncio.run(
        iv_end.respond(
            started.state,
            plan,
            turn_id=started.question_turn.turn_id,
            answer="Câu trả lời cuối.",
            now=NOW0 + limits.time_limit,
        )
    )
    assert ended.end_reason == "time_limit"
    calls_before = len(fake_end.calls)

    with pytest.raises(InterviewFlowError):
        asyncio.run(
            iv_end.respond(
                ended.state,
                plan,
                turn_id=started.question_turn.turn_id,
                answer="Gửi thêm sau khi kết thúc.",
                now=NOW0 + limits.time_limit + timedelta(seconds=5),
            )
        )
    assert len(fake_end.calls) == calls_before


def test_respond_with_now_earlier_than_asked_at_fails_without_calling_llm() -> None:
    """`now` sớm hơn `asked_at` của lượt chờ báo InterviewFlowError và không gọi LLM."""
    plan = _make_plan()
    limits = _make_limits()
    fake = FakeLLM()
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    started = interviewer.start(
        IsolatedInterviewSessionState.from_plan("sess_early_now", plan),
        plan,
        now=NOW0,
    )
    assert started.question_turn is not None
    snapshot = started.state.model_dump()

    with pytest.raises(InterviewFlowError):
        asyncio.run(
            interviewer.respond(
                started.state,
                plan,
                turn_id=started.question_turn.turn_id,
                answer="Trả lời sớm hơn thời điểm hỏi.",
                now=NOW0 - timedelta(seconds=5),
            )
        )

    assert fake.calls == []
    assert started.state.model_dump() == snapshot


def test_respond_with_state_plan_mismatch_fails_without_calling_llm() -> None:
    """State lệch kế hoạch báo InterviewFlowError sớm và không gọi LLM."""
    plan = _make_plan()
    limits = _make_limits()
    fake = FakeLLM()
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    started = interviewer.start(
        IsolatedInterviewSessionState.from_plan("sess_plan_mismatch", plan),
        plan,
        now=NOW0,
    )
    assert started.question_turn is not None
    mismatched_plan = plan.model_copy(update={"technical_language": "en"})

    with pytest.raises(InterviewFlowError):
        asyncio.run(
            interviewer.respond(
                started.state,
                mismatched_plan,
                turn_id=started.question_turn.turn_id,
                answer="Trả lời với plan lệch.",
                now=NOW0 + timedelta(seconds=10),
            )
        )

    assert fake.calls == []


def test_respond_logs_metadata_only_no_answer_or_question_content(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ca 33: log INFO chỉ chứa metadata (gồm session_id), tuyệt đối không chứa câu hỏi/trả lời."""
    plan = _make_plan()
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits)
    assert step_t3.question_turn is not None

    sentinel_answer = "SENTINEL_ANSWER_42"
    sentinel_question = "SENTINEL_Q_42"
    sentinel_assessment = "SENTINEL_ASSESSMENT_42"
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(
                    action="next_main",
                    question=f"Câu hỏi chứa {sentinel_question}?",
                    assessment=f"Nhận xét chứa {sentinel_assessment}.",
                )
            ]
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())

    with caplog.at_level(logging.DEBUG):
        asyncio.run(
            interviewer.respond(
                step_t3.state,
                plan,
                turn_id=step_t3.question_turn.turn_id,
                answer=f"Trả lời chứa {sentinel_answer}.",
                now=t + timedelta(seconds=20),
            )
        )

    record_dump_parts = [caplog.text]
    for record in caplog.records:
        record_dump_parts.append(record.getMessage())
        record_dump_parts.extend(str(val) for val in record.__dict__.values())
    log_dump = "\n".join(record_dump_parts)

    for sentinel in (sentinel_answer, sentinel_question, sentinel_assessment):
        assert sentinel not in log_dump

    info_records = [r for r in caplog.records if r.levelno == logging.INFO]
    assert info_records
    assert any(
        r.__dict__.get("session_id") == step_t3.state.session_id
        or step_t3.state.session_id in r.getMessage()
        for r in info_records
    )


def test_prompts_sent_to_llm_exclude_jd_evidence_and_rubric_terms() -> None:
    """Ca 34: mọi prompt gửi FakeLLM (cả lời gọi 1 và 2) không chứa evidence JD hay tên rubric."""
    plan = _make_plan()
    limits = _make_limits()
    _, fake, _, _ = _advance_to_technical_t3(plan, limits)

    forbidden_rubric_terms = (
        "must_have_keys",
        "common_misconceptions_traps",
        "core_technical_truth",
        "red_flags",
        "rubric",
    )
    assert len(fake.calls) >= 2
    for call in fake.calls:
        blob = "\n".join([call.system, *(msg.content for msg in call.messages)])
        assert _EVIDENCE_R1 not in blob
        assert _EVIDENCE_R2 not in blob
        lowered = blob.casefold()
        for term in forbidden_rubric_terms:
            assert term not in lowered


def test_full_interview_simulation_all_six_stages() -> None:
    """Ca 35: mô phỏng trọn phiên qua đủ 6 giai đoạn (probe, ép lượt, jd_gap, scenario)."""
    plan = _make_plan()
    limits = _make_limits()
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                # 1. intro_project -> project_deep_dive (chuyển giai đoạn luôn gọi LLM lần 2)
                _decision(action="end_stage", question=""),
                # 2. project_deep_dive (T1): hỏi xoáy lần 1
                _decision(
                    action="probe",
                    probe_type="fundamental_drill_down",
                    topic_status="weak",
                    jd_ids=["R1"],
                    question="Why must feature scaling happen after train-test split?",
                ),
                # 3. probe 1 -> đòi probe lần 2
                _decision(
                    action="probe",
                    probe_type="counter_example",
                    topic_status="weak",
                    question="What happens if you fit StandardScaler before splitting?",
                ),
                # 4. probe 2 -> đòi probe lần 3 (bị ép sang next_main trong project_deep_dive ->
                # LLM lần 2)
                _decision(
                    action="probe",
                    probe_type="ablation_probe",
                    topic_status="solid",
                    question="Câu probe lần 3 bị ép bỏ?",
                ),
                # 5. câu chính 2 của project_deep_dive -> chuyển sang skills (LLM lần 2)
                _decision(action="end_stage", question=""),
                # 6. skills (T2) -> chuyển sang technical (LLM lần 2)
                _decision(action="end_stage", question=""),
                # 7. technical (T3) -> câu chính tiếp T4
                _decision(
                    action="next_main",
                    question="Bạn phân biệt dropout khi train và inference như thế nào?",
                ),
                # 8. technical (T4) -> sang jd_gap vì R2 chưa phủ (LLM lần 2)
                _decision(action="end_stage", question=""),
                # 9. jd_gap (phủ R2) -> sang scenario (LLM lần 2)
                _decision(action="end_stage", jd_ids=["R2"], question=""),
                # 10. scenario (T5) -> đủ tín hiệu kết thúc
                _decision(action="end_stage", topic_status="solid", question=""),
            ],
            ForcedQuestion: [
                ForcedQuestion(question="How did you split data in your main project?"),
                ForcedQuestion(question="What trade-off did you face when choosing chunk size?"),
                ForcedQuestion(question="Bạn xử lý lệch lớp khi huấn luyện bằng PyTorch ra sao?"),
                ForcedQuestion(question="Bạn kiểm tra riêng bước truy xuất bằng cách nào?"),
                ForcedQuestion(question="Bạn đánh giá chất lượng hệ thống RAG bằng tiêu chí gì?"),
                ForcedQuestion(question="What would you do first if quality drops in production?"),
            ],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    init_state = IsolatedInterviewSessionState.from_plan("sess_full_35", plan)
    step = interviewer.start(init_state, plan, now=NOW0)
    visited_stages = [step.state.current_stage]
    saw_probe = False
    saw_forced = False

    answers = [
        "Hi, I built a RAG chatbot for technical documents.",
        "I split data before scaling features.",
        "To prevent test statistics leaking into training.",
        "Fitting scaler early leaks test mean and variance.",
        "I balanced latency and recall at chunk size 512.",
        "I use WeightedRandomSampler and Focal Loss in PyTorch.",
        "I evaluate retriever Recall@5 separately.",
        "Dropout scales activations during training and turns off in eval.",
        "I track Recall@K, MRR and faithfulness scores.",
        "I monitor drift metrics and trigger safe rollback.",
    ]
    t = NOW0
    for answer in answers:
        t = t + timedelta(seconds=30)
        assert step.question_turn is not None
        step = asyncio.run(
            interviewer.respond(
                step.state,
                plan,
                turn_id=step.question_turn.turn_id,
                answer=answer,
                now=t,
            )
        )
        # Validate lại mọi state trung gian theo schema thật.
        IsolatedInterviewSessionState.model_validate(step.state.model_dump())
        saw_forced = saw_forced or step.forced
        if step.question_turn is not None:
            visited_stages.append(step.question_turn.stage)
            if step.question_turn.kind == "probe":
                saw_probe = True

    assert step.end_reason == "enough_signal"
    assert set(visited_stages) == {
        "intro_project",
        "project_deep_dive",
        "skills",
        "technical",
        "jd_gap",
        "scenario",
    }
    assert saw_probe
    assert saw_forced
    assert step.state.main_questions_asked <= limits.max_main_questions

    probes_per_main: dict[int, int] = {}
    for turn in step.state.turns:
        expected_lang = plan.hr_language if turn.stage in HR_STAGES else plan.technical_language
        assert (
            language_for_stage(turn.stage, plan.technical_language, plan.hr_language)
            == expected_lang
        )
        if turn.kind == "probe":
            probes_per_main[turn.main_question_index] = (
                probes_per_main.get(turn.main_question_index, 0) + 1
            )
    assert all(count <= 2 for count in probes_per_main.values())


def test_pick_next_topic_order_exhausted_and_empty_stage() -> None:
    """Ca 36: pick_next_topic trả chủ đề đầu chưa có lượt main; hết hoặc stage rỗng trả None."""
    plan = _make_plan()
    limits = _make_limits()
    state0 = IsolatedInterviewSessionState.from_plan("sess_36", plan)

    assert pick_next_topic(state0, plan, "intro_project") is None
    assert pick_next_topic(state0, plan, "jd_gap") is None
    first_tech = pick_next_topic(state0, plan, "technical")
    assert first_tech is not None
    assert first_tech.topic_id == "T3"

    _, _, step_t3, t = _advance_to_technical_t3(plan, limits)
    second_tech = pick_next_topic(step_t3.state, plan, "technical")
    assert second_tech is not None
    assert second_tech.topic_id == "T4"

    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(action="next_main", question="Câu hỏi cho chủ đề T4?"),
            ]
        }
    )
    iv = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    assert step_t3.question_turn is not None
    step_t4 = asyncio.run(
        iv.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em đánh giá Recall@K.",
            now=t + timedelta(seconds=20),
        )
    )
    assert pick_next_topic(step_t4.state, plan, "technical") is None


def test_interview_step_invariants() -> None:
    """Ca 37: InterviewStep bắt buộc đúng một trong question_turn hoặc end_reason khác None."""
    plan = _make_plan()
    iv = Interviewer(FakeLLM(), limits=_make_limits(), new_turn_id=_turn_id_gen())
    started = iv.start(IsolatedInterviewSessionState.from_plan("sess_37", plan), plan, now=NOW0)
    assert started.question_turn is not None
    assert started.end_reason is None

    valid_end = InterviewStep(
        state=started.state,
        question_turn=None,
        language=None,
        end_reason=EndReason.__args__[0],  # type: ignore[attr-defined]
        forced=False,
        llm_calls=1,
    )
    assert valid_end.end_reason == "time_limit"

    with pytest.raises(ValueError):
        InterviewStep(
            state=started.state,
            question_turn=started.question_turn,
            language="en",
            end_reason="enough_signal",
            forced=False,
            llm_calls=1,
        )

    with pytest.raises(ValueError):
        InterviewStep(
            state=started.state,
            question_turn=None,
            language=None,
            end_reason=None,
            forced=False,
            llm_calls=0,
        )


def test_respond_next_main_uses_llm_question_even_when_next_topic_has_seed() -> None:
    """T1.1+6: next_main dùng câu LLM của lời gọi 1 dù chủ đề mới có seed (1 lời gọi, không rò)."""
    t4_seed = "Bạn kiểm soát overfitting trong mạng nơ-ron sâu bằng cách nào?"
    plan = _make_plan(t4_seed=t4_seed)
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits)
    assert step_t3.question_turn is not None

    llm_q = "Bạn đo faithfulness khá kỹ, vậy lúc huấn luyện bạn phát hiện overfit ra sao?"
    fake = FakeLLM(
        structured_responses={InterviewerDecision: [_decision(action="next_main", question=llm_q)]}
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    step = asyncio.run(
        interviewer.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em đánh giá Recall@K cho retriever và faithfulness cho generator.",
            now=t + timedelta(seconds=20),
        )
    )

    assert step.llm_calls == 1
    assert len(fake.calls) == 1
    assert all(call.output_type is not ForcedQuestion for call in fake.calls)
    assert step.forced is False
    assert t4_seed in _last_context(fake.calls[0])
    assert step.question_turn is not None
    assert step.question_turn.question == llm_q
    assert step.question_turn.topic_id == "T4"
    assert step.question_turn.kind == "main"
    assert step.question_turn.stage == "technical"

    state_json = step.state.model_dump_json()
    assert _EVIDENCE_R1 not in state_json
    assert _EVIDENCE_R2 not in state_json


def test_respond_next_main_keeps_llm_question_in_project_deep_dive() -> None:
    """T1.3: next_main trong project_deep_dive giữ câu LLM, seed T6 chỉ là hướng hỏi."""
    base = _make_plan()
    t6_seed = "Bạn tối ưu độ trễ suy luận cho mô hình trong dự án như thế nào?"
    extra_topic = TopicPublic(
        topic_id="T6",
        name="Tối ưu độ trễ suy luận trong dự án",
        stage="project_deep_dive",
        jd_requirement_ids=[],
        seed_question=t6_seed,
        probe_hints=["Hỏi cách đo và cải thiện p95 latency."],
    )
    plan = base.model_copy(update={"topics": [*base.topics, extra_topic]})
    limits = _make_limits()

    setup_fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [_decision(action="end_stage", question="")],
            ForcedQuestion: [
                ForcedQuestion(question="How did you split data and prevent leakage?")
            ],
        }
    )
    setup_iv = Interviewer(setup_fake, limits=limits, new_turn_id=_turn_id_gen())
    init_state = IsolatedInterviewSessionState.from_plan("sess_t1_lang", plan)
    s0 = setup_iv.start(init_state, plan, now=NOW0)
    assert s0.question_turn is not None
    s1 = asyncio.run(
        setup_iv.respond(
            s0.state,
            plan,
            turn_id=s0.question_turn.turn_id,
            answer="Hi, I built a RAG chatbot for internal documents.",
            now=NOW0 + timedelta(seconds=20),
        )
    )
    assert s1.question_turn is not None
    assert s1.question_turn.stage == "project_deep_dive"
    assert s1.question_turn.topic_id == "T1"

    llm_q = "Chatbot đó trả lời mất bao lâu và bạn đã làm gì để giảm?"
    fake = FakeLLM(
        structured_responses={InterviewerDecision: [_decision(action="next_main", question=llm_q)]}
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    s2 = asyncio.run(
        interviewer.respond(
            s1.state,
            plan,
            turn_id=s1.question_turn.turn_id,
            answer="I split train and test sets before fitting the scaler.",
            now=NOW0 + timedelta(seconds=40),
        )
    )

    assert s2.llm_calls == 1
    assert len(fake.calls) == 1
    assert s2.forced is False
    assert s2.language == "vi"
    assert t6_seed in _last_context(fake.calls[0])
    assert s2.question_turn is not None
    assert s2.question_turn.question == llm_q
    assert s2.question_turn.topic_id == "T6"
    assert s2.question_turn.stage == "project_deep_dive"
    assert s2.question_turn.kind == "main"


def test_respond_next_main_keeps_llm_question_when_stage_topics_exhausted() -> None:
    """T1.4: hết chủ đề trong stage nhưng còn ngân sách thì giữ câu LLM và topic_id=None."""
    t4_seed = "Bạn kiểm soát overfitting trong mạng nơ-ron sâu bằng cách nào?"
    plan = _make_plan(t4_seed=t4_seed)
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits)
    assert step_t3.question_turn is not None

    iv_t4 = Interviewer(
        FakeLLM(
            structured_responses={
                InterviewerDecision: [
                    _decision(action="next_main", question="Câu LLM cho chủ đề T4?")
                ]
            }
        ),
        limits=limits,
        new_turn_id=_turn_id_gen(),
    )
    step_t4 = asyncio.run(
        iv_t4.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em đánh giá Recall@K và faithfulness cho RAG.",
            now=t + timedelta(seconds=20),
        )
    )
    assert step_t4.question_turn is not None
    assert step_t4.question_turn.topic_id == "T4"

    llm_q = "Bạn so sánh tác động của L1 và L2 regularization như thế nào?"
    fake = FakeLLM(
        structured_responses={InterviewerDecision: [_decision(action="next_main", question=llm_q)]}
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    step_extra = asyncio.run(
        interviewer.respond(
            step_t4.state,
            plan,
            turn_id=step_t4.question_turn.turn_id,
            answer="Em dùng dropout, weight decay và early stopping.",
            now=t + timedelta(seconds=40),
        )
    )

    assert step_extra.llm_calls == 1
    assert step_extra.forced is False
    assert step_extra.question_turn is not None
    assert step_extra.question_turn.question == llm_q
    assert step_extra.question_turn.topic_id is None
    assert step_extra.question_turn.stage == "technical"
    assert step_extra.question_turn.kind == "main"


def test_respond_probe_ignores_next_topic_seed() -> None:
    """T1.5: hành động probe luôn giữ câu hỏi vặn của LLM và topic hiện tại dù T4 có seed."""
    t4_seed = "Bạn kiểm soát overfitting trong mạng nơ-ron sâu bằng cách nào?"
    plan = _make_plan(t4_seed=t4_seed)
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits)
    assert step_t3.question_turn is not None

    probe_q = "Nếu top-5 có tài liệu đúng nhưng câu trả lời vẫn bịa thì lỗi ở đâu?"
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(
                    action="probe",
                    probe_type="counter_example",
                    topic_status="weak",
                    question=probe_q,
                )
            ]
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    step = asyncio.run(
        interviewer.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em chỉ đo độ chính xác câu trả lời cuối.",
            now=t + timedelta(seconds=20),
        )
    )

    assert step.llm_calls == 1
    assert step.forced is False
    assert step.question_turn is not None
    assert step.question_turn.question == probe_q
    assert step.question_turn.question != t4_seed
    assert step.question_turn.kind == "probe"
    assert step.question_turn.topic_id == "T3"


def test_forced_next_main_whitespace_topic_seed_falls_back_to_forced_question() -> None:
    """B4: seed chủ đề toàn khoảng trắng ở nhánh bị ép không lỗi, rơi xuống ForcedQuestion."""
    plan = _make_plan(t4_seed="   \t\n     ")
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits)

    setup_fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(
                    action="probe",
                    probe_type="fundamental_drill_down",
                    topic_status="weak",
                    question="Hỏi vặn 1?",
                ),
                _decision(
                    action="probe",
                    probe_type="counter_example",
                    topic_status="weak",
                    question="Hỏi vặn 2?",
                ),
            ]
        }
    )
    setup_iv = Interviewer(setup_fake, limits=limits, new_turn_id=_turn_id_gen())
    step = step_t3
    for idx in range(2):
        t = t + timedelta(seconds=15)
        assert step.question_turn is not None
        step = asyncio.run(
            setup_iv.respond(
                step.state,
                plan,
                turn_id=step.question_turn.turn_id,
                answer=f"Trả lời thăm dò {idx + 1}.",
                now=t,
            )
        )

    forced_q = "Bạn kiểm soát overfitting trong mạng nơ-ron sâu bằng những kỹ thuật nào?"
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(
                    action="probe",
                    probe_type="ablation_probe",
                    topic_status="weak",
                    question="Câu hỏi vặn lần 3 bị chặn?",
                )
            ],
            ForcedQuestion: [ForcedQuestion(question=forced_q)],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    assert step.question_turn is not None
    forced_step = asyncio.run(
        interviewer.respond(
            step.state,
            plan,
            turn_id=step.question_turn.turn_id,
            answer="Em vẫn chưa rõ phần này.",
            now=t + timedelta(seconds=15),
        )
    )

    assert forced_step.llm_calls == 2
    assert len(fake.calls) == 2
    assert fake.calls[1].output_type is ForcedQuestion
    assert forced_step.forced is True
    assert forced_step.question_turn is not None
    assert forced_step.question_turn.kind == "main"
    assert forced_step.question_turn.topic_id == "T4"
    assert forced_step.question_turn.question == forced_q


def test_forced_stage_change_whitespace_stage_seed_falls_back_to_forced_question() -> None:
    """B4: seed giai đoạn toàn khoảng trắng khi chuyển giai đoạn rơi xuống ForcedQuestion."""
    base = _make_plan()
    goals = [
        StageGoal(
            stage=goal.stage,
            objective=goal.objective,
            seed_question=" " * 12 if goal.stage == "scenario" else goal.seed_question,
        )
        for goal in base.stage_plan.goals
    ]
    plan = base.model_copy(
        update={"stage_plan": base.stage_plan.model_copy(update={"goals": goals})}
    )
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits, cover_r1=True)
    assert step_t3.question_turn is not None

    forced_q = "Khi mô hình suy giảm chất lượng trên production, bạn xử lý từng bước thế nào?"
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [_decision(action="end_stage", jd_ids=["R2"], question="")],
            ForcedQuestion: [ForcedQuestion(question=forced_q)],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    step_scen = asyncio.run(
        interviewer.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em đánh giá Recall@K và faithfulness cho pipeline RAG.",
            now=t + timedelta(seconds=20),
        )
    )

    assert step_scen.llm_calls == 2
    assert len(fake.calls) == 2
    assert fake.calls[1].output_type is ForcedQuestion
    assert step_scen.forced is True
    assert step_scen.question_turn is not None
    assert step_scen.question_turn.stage == "scenario"
    assert step_scen.question_turn.topic_id == "T5"
    assert step_scen.question_turn.question == forced_q


@pytest.mark.parametrize(
    ("seed_stage", "target_stage", "technical_language", "hr_language", "expected"),
    [
        ("scenario", "scenario", "vi", "en", True),
        ("scenario", "scenario", "en", "vi", True),
        ("intro_project", "scenario", "vi", "en", True),
        ("technical", "scenario", "vi", "en", False),
        ("technical", "scenario", "en", "vi", False),
        ("technical", "scenario", "vi", "vi", True),
        ("technical", "project_deep_dive", "vi", "en", True),
        ("intro_project", "project_deep_dive", "vi", "en", False),
    ],
)
def test_seed_is_usable_matches_stage_languages(
    seed_stage: Stage,
    target_stage: Stage,
    technical_language: Language,
    hr_language: Language,
    expected: bool,
) -> None:
    """_seed_is_usable chỉ True khi ngôn ngữ giai đoạn của seed khớp giai đoạn đích."""
    assert _seed_is_usable(seed_stage, target_stage, technical_language, hr_language) is expected


def test_interviewer_languages_with_hr_vi_and_tech_en() -> None:
    """hr_language='vi', technical_language='en' trả đúng ngôn ngữ và không rò rubric."""
    plan = _make_plan(technical_language="en", hr_language="vi")
    limits = _make_limits()
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(action="end_stage", question=""),
                _decision(action="end_stage", jd_ids=["R1"], question=""),
                _decision(action="end_stage", question=""),
                _decision(action="end_stage", jd_ids=["R2"], question=""),
            ],
            ForcedQuestion: [
                ForcedQuestion(question="How did you split data to avoid leakage?"),
                ForcedQuestion(question="How do you debug a PyTorch training run?"),
                ForcedQuestion(question="How do you tell whether retrieval is working?"),
                ForcedQuestion(question="Nếu chatbot trả lời tệ dần, bạn kiểm tra gì trước?"),
            ],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    init_state = IsolatedInterviewSessionState.from_plan("sess_hr_vi_tech_en", plan)

    s_intro = interviewer.start(init_state, plan, now=NOW0)
    assert s_intro.language == "vi"
    assert s_intro.question_turn is not None
    assert s_intro.question_turn.stage == "intro_project"

    answers_and_expected = [
        ("Em đã xây dựng hệ thống chatbot RAG.", "project_deep_dive", "en"),
        ("I fit the scaler on train split only.", "skills", "en"),
        ("I use PyTorch profiler and gradient clipping.", "technical", "en"),
        ("I measure Recall@K and faithfulness.", "scenario", "vi"),
    ]
    step = s_intro
    t = NOW0
    for answer, expected_stage, expected_lang in answers_and_expected:
        t = t + timedelta(seconds=20)
        assert step.question_turn is not None
        step = asyncio.run(
            interviewer.respond(
                step.state,
                plan,
                turn_id=step.question_turn.turn_id,
                answer=answer,
                now=t,
            )
        )
        assert step.question_turn is not None
        assert step.question_turn.stage == expected_stage
        assert step.language == expected_lang

    forbidden_terms = (
        "must_have_keys",
        "common_misconceptions_traps",
        "core_technical_truth",
        "red_flags",
        "rubric",
    )
    for call in fake.calls:
        blob = "\n".join([call.system, *(msg.content for msg in call.messages)])
        assert _EVIDENCE_R1 not in blob
        assert _EVIDENCE_R2 not in blob
        lowered = blob.casefold()
        for term in forbidden_terms:
            assert term not in lowered


def test_stage_change_prefers_topic_seed_over_stage_seed_as_reference() -> None:
    """Chuyển sang skills: prompt lời gọi 2 lấy seed của T2 làm hướng hỏi, không lấy seed chung."""
    plan = _make_plan()
    _, fake, _, _ = _advance_to_technical_t3(plan, _make_limits())
    t2_seed = next(topic.seed_question for topic in plan.topics if topic.topic_id == "T2")
    stage_seed = plan.stage_plan.goal_for("skills").seed_question
    assert t2_seed is not None
    assert stage_seed is not None

    skills_call = [call for call in fake.calls if call.output_type is ForcedQuestion][1]
    context = _last_context(skills_call)
    assert "skills" in context
    assert t2_seed in context
    assert stage_seed not in context


def _plan_with_gap_topics(*gap_topics: TopicPublic) -> PublicInterviewPlan:
    """Kế hoạch mẫu thêm các chủ đề `jd_gap`."""
    base = _make_plan()
    return base.model_copy(update={"topics": [*base.topics, *gap_topics]})


def _gap_topic(topic_id: str, requirement_ids: list[str]) -> TopicPublic:
    """Chủ đề `jd_gap` phủ các yêu cầu JD cho trước."""
    return TopicPublic(
        topic_id=topic_id,
        name=f"Hỏi bù yêu cầu {topic_id}",
        stage="jd_gap",
        jd_requirement_ids=requirement_ids,
        seed_question=f"Câu gợi ý hỏi bù cho chủ đề {topic_id}?",
    )


def test_dont_know_moves_to_next_topic_then_skips_jd_gap() -> None:
    """Nói không biết về RAG: sang chủ đề khác, không probe, và jd_gap không hỏi lại RAG."""
    plan = _plan_with_gap_topics(_gap_topic("T6", ["R2"]))
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits, cover_r1=True)
    assert step_t3.question_turn is not None

    next_q = "Không sao, mình chuyển sang phần huấn luyện: bạn nhận ra mô hình overfit nhờ đâu?"
    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(action="next_main", topic_status="weak", jd_ids=["R2"], question=next_q),
                _decision(action="end_stage", question=""),
            ],
            ForcedQuestion: [ForcedQuestion(question="What would you check first?")],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    step_t4 = asyncio.run(
        interviewer.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em không biết phần RAG này.",
            now=t + timedelta(seconds=20),
        )
    )

    assert step_t4.llm_calls == 1
    assert step_t4.question_turn is not None
    assert step_t4.question_turn.kind == "main"
    assert step_t4.question_turn.topic_id == "T4"
    assert step_t4.question_turn.question == next_q
    status = {item.topic_id: item.status for item in step_t4.state.topic_progress}
    assert status["T3"] == "weak"
    assert all(entry.covered for entry in step_t4.state.jd_coverage)

    step_scen = asyncio.run(
        interviewer.respond(
            step_t4.state,
            plan,
            turn_id=step_t4.question_turn.turn_id,
            answer="Em nhìn loss trên tập validation.",
            now=t + timedelta(seconds=40),
        )
    )
    assert step_scen.question_turn is not None
    assert step_scen.question_turn.stage == "scenario"


def test_dont_know_end_stage_jd_gap_targets_only_unasked_requirement() -> None:
    """Không biết R2 rồi hết giai đoạn: jd_gap bỏ chủ đề của R2, chỉ hỏi bù R1."""
    plan = _plan_with_gap_topics(_gap_topic("T6", ["R2"]), _gap_topic("T7", ["R1"]))
    limits = _make_limits()
    _, _, step_t3, t = _advance_to_technical_t3(plan, limits)
    assert step_t3.question_turn is not None

    fake = FakeLLM(
        structured_responses={
            InterviewerDecision: [
                _decision(action="end_stage", topic_status="weak", jd_ids=["R2"], question="")
            ],
            ForcedQuestion: [ForcedQuestion(question="Không sao, bạn chuẩn hóa dữ liệu khi nào?")],
        }
    )
    interviewer = Interviewer(fake, limits=limits, new_turn_id=_turn_id_gen())
    step_gap = asyncio.run(
        interviewer.respond(
            step_t3.state,
            plan,
            turn_id=step_t3.question_turn.turn_id,
            answer="Em xin bỏ qua câu này.",
            now=t + timedelta(seconds=20),
        )
    )

    assert step_gap.llm_calls == 2
    assert step_gap.forced is True
    assert step_gap.question_turn is not None
    assert step_gap.question_turn.stage == "jd_gap"
    assert step_gap.question_turn.kind == "main"
    assert step_gap.question_turn.topic_id == "T7"
    context = _last_context(fake.calls[1])
    assert "R1" in context
    assert "R2" not in context
    assert "T6" not in context


def test_pick_next_topic_in_jd_gap_skips_only_fully_covered_topics() -> None:
    """jd_gap giữ chủ đề còn ít nhất một yêu cầu chưa phủ, hoặc chủ đề không gắn yêu cầu nào."""
    plan = _plan_with_gap_topics(_gap_topic("T6", ["R1"]), _gap_topic("T7", ["R1", "R2"]))
    _, _, step_t3, _ = _advance_to_technical_t3(plan, _make_limits(), cover_r1=True)
    picked = pick_next_topic(step_t3.state, plan, "jd_gap")
    assert picked is not None
    assert picked.topic_id == "T7"

    plan_free = _plan_with_gap_topics(_gap_topic("T6", ["R1"]), _gap_topic("T7", []))
    picked_free = pick_next_topic(step_t3.state, plan_free, "jd_gap")
    assert picked_free is not None
    assert picked_free.topic_id == "T7"
