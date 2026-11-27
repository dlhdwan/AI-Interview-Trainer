"""End-to-end tests cho `evaluate_session` (Pha 3 của Agent 1)."""

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta

import pytest

from src.adapters.fake_llm import FakeLLM
from src.agent1_evaluator.evaluation_schemas import (
    AssignmentOutput,
    EvaluationResult,
    FeedbackDraft,
    JudgeOutput,
    ProductThinkingAssessmentDraft,
    ProductThinkingDraft,
    StarRewriteDraft,
    StyleDraft,
)
from src.agent1_evaluator.evaluator import evaluate_session
from src.agent1_evaluator.scoring import aggregate_scores
from src.core.config import Settings
from src.schemas.public import (
    InterviewTurn,
    JdRequirement,
    PublicInterviewPlan,
    StageGoal,
    StagePlan,
    TopicPublic,
    Transcript,
)
from src.schemas.report import EvaluationReport
from src.schemas.sealed import (
    KeyVerdict,
    ProductThinkingRubric,
    RubricKey,
    RubricTrap,
    SealedRubric,
    TopicRubric,
    TrapVerdict,
    TurnAssignment,
    check_evaluation_consistency,
)

_BASE_TIME = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)


def _make_fix_plan() -> PublicInterviewPlan:
    """Tạo PublicInterviewPlan chuẩn FIX với R1..R3 và T1..T5."""
    return PublicInterviewPlan(
        technical_language="vi",
        jd_requirements=[
            JdRequirement(
                id="R1",
                summary="Fine-tune LLM bằng LoRA",
                evidence="Kinh nghiệm fine-tune LLM bằng LoRA.",
                topic="NLP_LLM",
                difficulty_tier="advanced",
                importance="must",
                evidenced_in_profile=True,
            ),
            JdRequirement(
                id="R2",
                summary="Triển khai mô hình bằng Docker",
                evidence="Biết đóng gói dịch vụ bằng Docker.",
                topic="Other",
                difficulty_tier="fundamental",
                importance="nice",
                evidenced_in_profile=False,
            ),
            JdRequirement(
                id="R3",
                summary="Đánh giá mô hình bằng F1-score",
                evidence="Đánh giá phân loại bằng F1-score.",
                topic="ML_Fundamentals",
                difficulty_tier="fundamental",
                importance="must",
                evidenced_in_profile=True,
            ),
        ],
        stage_plan=StagePlan(
            goals=[
                StageGoal(
                    stage="intro_project",
                    objective="Giới thiệu bản thân và dự án.",
                    seed_question="Could you introduce yourself and your main AI project?",
                ),
                StageGoal(stage="project_deep_dive", objective="Đào sâu kiến trúc dự án."),
                StageGoal(
                    stage="skills",
                    objective="Kiểm tra kỹ năng PyTorch.",
                    seed_question="Bạn kiểm soát gradient và bộ nhớ trong PyTorch ra sao?",
                ),
                StageGoal(stage="technical", objective="Kiểm tra kiến thức kỹ thuật."),
                StageGoal(stage="jd_gap", objective="Hỏi bổ sung yêu cầu JD còn thiếu."),
                StageGoal(
                    stage="scenario",
                    objective="Kiểm tra xử lý tình huống thực tế.",
                    seed_question="Khi chatbot trả lời sai cho người dùng, bạn xử lý thế nào?",
                ),
            ],
            projects=["Chatbot hỗ trợ khách hàng dùng LLM"],
            skills=["PyTorch"],
        ),
        topics=[
            TopicPublic(
                topic_id="T1",
                name="Kiến trúc chatbot hỗ trợ khách hàng",
                stage="project_deep_dive",
                difficulty_tier="fundamental",
                jd_requirement_ids=[],
                seed_question="Kiến trúc chatbot của bạn xử lý ngữ cảnh ra sao?",
            ),
            TopicPublic(
                topic_id="T2",
                name="Fine-tune bằng LoRA",
                stage="technical",
                difficulty_tier="advanced",
                jd_requirement_ids=["R1"],
                seed_question="Bạn áp dụng LoRA khi tinh chỉnh mô hình như thế nào?",
            ),
            TopicPublic(
                topic_id="T3",
                name="Kỹ năng PyTorch",
                stage="skills",
                difficulty_tier="fundamental",
                jd_requirement_ids=[],
                seed_question="Bạn debug lỗi tràn bộ nhớ khi dùng PyTorch thế nào?",
            ),
            TopicPublic(
                topic_id="T4",
                name="Xử lý mô hình trả lời sai",
                stage="scenario",
                difficulty_tier="fundamental",
                jd_requirement_ids=[],
                seed_question="Khi mô hình sinh câu trả lời sai trên production, bạn làm gì?",
            ),
            TopicPublic(
                topic_id="T5",
                name="Triển khai bằng Docker",
                stage="jd_gap",
                difficulty_tier="fundamental",
                jd_requirement_ids=["R2"],
                seed_question="Bạn tối ưu dung lượng image Docker cho dịch vụ ML ra sao?",
            ),
        ],
        glossary=["PyTorch", "LoRA", "Docker"],
    )


def _make_fix_rubric() -> SealedRubric:
    """Tạo SealedRubric chuẩn FIX khớp T1..T5."""
    return SealedRubric(
        session_id="sess_test_01",
        topic_rubrics=[
            TopicRubric(
                topic_id="T1",
                core_technical_truth="T1-TRUTH-SEALED luồng xử lý hội thoại và độ trễ.",
                common_misconceptions_traps=[],
                must_have_keys=[
                    RubricKey(key_id="K1", key="T1-KEY-1 tách truy vấn.", points=5.0),
                    RubricKey(key_id="K2", key="T1-KEY-2 kiểm soát độ trễ.", points=5.0),
                ],
                provenance="generated",
                source_question_id=None,
            ),
            TopicRubric(
                topic_id="T2",
                core_technical_truth="T2-TRUTH-SEALED LoRA huấn luyện hai ma trận hạng thấp.",
                common_misconceptions_traps=[
                    RubricTrap(
                        trap_id="M1",
                        trap="T2-TRAP-1 LoRA làm suy luận nhanh hơn.",
                        penalty=2.0,
                        critical=False,
                    ),
                    RubricTrap(
                        trap_id="M2",
                        trap="T2-TRAP-2 LoRA cập nhật toàn bộ trọng số gốc.",
                        penalty=3.0,
                        critical=True,
                    ),
                ],
                must_have_keys=[
                    RubricKey(key_id="K1", key="T2-KEY-1 dùng hai ma trận hạng thấp.", points=4.0),
                    RubricKey(key_id="K2", key="T2-KEY-2 đóng băng trọng số gốc.", points=3.0),
                    RubricKey(key_id="K3", key="T2-KEY-3 gộp trọng số giữ tốc độ.", points=3.0),
                ],
                provenance="generated",
                source_question_id=None,
            ),
            TopicRubric(
                topic_id="T3",
                core_technical_truth="T3-TRUTH-SEALED autograd dựng đồ thị động theo lượt.",
                common_misconceptions_traps=[],
                must_have_keys=[
                    RubricKey(key_id="K1", key="T3-KEY-1 đồ thị động PyTorch.", points=5.0),
                    RubricKey(key_id="K2", key="T3-KEY-2 gọi zero_grad đúng lúc.", points=5.0),
                ],
                provenance="reviewed",
                source_question_id="pytorch_autograd_01",
            ),
            TopicRubric(
                topic_id="T4",
                core_technical_truth="T4-TRUTH-SEALED phân tích lỗi và theo dõi chỉ số.",
                common_misconceptions_traps=[],
                must_have_keys=[
                    RubricKey(key_id="K1", key="T4-KEY-1 phân tích lỗi.", points=5.0),
                    RubricKey(key_id="K2", key="T4-KEY-2 đo lường chỉ số.", points=5.0),
                ],
                provenance="generated",
                source_question_id=None,
            ),
            TopicRubric(
                topic_id="T5",
                core_technical_truth="T5-TRUTH-SEALED tối ưu image Docker cho ML.",
                common_misconceptions_traps=[],
                must_have_keys=[
                    RubricKey(key_id="K1", key="T5-KEY-1 multi-stage build.", points=5.0),
                    RubricKey(key_id="K2", key="T5-KEY-2 cache layer phụ thuộc.", points=5.0),
                ],
                provenance="generated",
                source_question_id=None,
            ),
        ],
        product_thinking=ProductThinkingRubric(
            criteria=[
                "Cân nhắc người dùng cuối",
                "Đo lường thành công bằng metric cụ thể",
            ]
        ),
    )


def _make_fix_transcript() -> Transcript:
    """Tạo Transcript chuẩn FIX với t1..t7."""

    def _ts(minute: int) -> datetime:
        return _BASE_TIME + timedelta(minutes=minute)

    return Transcript(
        session_id="sess_test_01",
        technical_language="vi",
        turns=[
            InterviewTurn(
                turn_id="t1",
                stage="intro_project",
                topic_id=None,
                kind="main",
                main_question_index=1,
                question="Please introduce yourself and your AI project.",
                answer_raw="Hello, I built a customer support chatbot using retrieval models.",
                asked_at=_ts(0),
                answered_at=_ts(1),
            ),
            InterviewTurn(
                turn_id="t2",
                stage="project_deep_dive",
                topic_id="T1",
                kind="main",
                main_question_index=2,
                question="Mô tả thiết kế tổng thể của hệ thống hội thoại?",
                answer_raw=(
                    "Hệ thống tiếp nhận yêu cầu, tìm tài liệu liên quan rồi trả lời ngắn gọn."
                ),
                asked_at=_ts(2),
                answered_at=_ts(3),
            ),
            InterviewTurn(
                turn_id="t3",
                stage="technical",
                topic_id="T2",
                kind="main",
                main_question_index=3,
                question="Hãy trình bày cơ chế tinh chỉnh tham số hiệu quả trong mạng nơ-ron.",
                answer_raw=(
                    "Em dùng LoRA rank 8 để fine-tune, chỉ huấn luyện hai ma trận hạng thấp, "
                    "và LoRA làm mô hình suy luận nhanh hơn."
                ),
                asked_at=_ts(4),
                answered_at=_ts(5),
            ),
            InterviewTurn(
                turn_id="t4",
                stage="technical",
                topic_id="T2",
                kind="probe",
                main_question_index=3,
                probe_type="counter_example",
                question="Nếu gộp ma trận cập nhật vào trọng số gốc thì phép nhân có giảm không?",
                answer_raw=(
                    "À em nhầm, LoRA không làm suy luận nhanh hơn, "
                    "tốc độ suy luận gần như giữ nguyên sau khi gộp trọng số."
                ),
                asked_at=_ts(6),
                answered_at=_ts(7),
            ),
            InterviewTurn(
                turn_id="t5",
                stage="skills",
                topic_id="T3",
                kind="main",
                main_question_index=4,
                question="Bạn quản lý vòng lặp huấn luyện và lan truyền ngược ra sao?",
                answer_raw=(
                    "Em sử dụng PyTorch với đồ thị tính toán động và gọi zero_grad đúng lúc."
                ),
                asked_at=_ts(8),
                answered_at=_ts(9),
            ),
            InterviewTurn(
                turn_id="t6",
                stage="scenario",
                topic_id="T4",
                kind="main",
                main_question_index=5,
                question="Giả sử phản hồi tự động gây phàn nàn ngoài thực tế, bạn xử lý sao?",
                answer_raw=(
                    "Em kiểm tra dữ liệu đầu vào và đo tỉ lệ khách hàng hài lòng 92% "
                    "sau khi chỉnh sửa luồng sinh câu trả lời."
                ),
                asked_at=_ts(10),
                answered_at=_ts(11),
            ),
            InterviewTurn(
                turn_id="t7",
                stage="technical",
                topic_id="T2",
                kind="main",
                main_question_index=6,
                question="Khác biệt giữa cập nhật hạng thấp và tinh chỉnh toàn phần là gì?",
                answer_raw=None,
                asked_at=_ts(12),
                answered_at=None,
            ),
        ],
    )


def _make_e2e_llm() -> FakeLLM:
    """Tạo FakeLLM đủ kịch bản đầu cuối cho FIX (1 gán + 4 judge + 3 báo cáo)."""
    return FakeLLM(
        structured_responses={
            AssignmentOutput: [
                AssignmentOutput(
                    assignments=[
                        TurnAssignment(turn_id="t2", topic_ids=["T1"]),
                        TurnAssignment(turn_id="t3", topic_ids=["T2"]),
                        TurnAssignment(turn_id="t4", topic_ids=["T2"]),
                        TurnAssignment(turn_id="t5", topic_ids=["T3"]),
                        TurnAssignment(turn_id="t6", topic_ids=["T4"]),
                    ]
                )
            ],
            JudgeOutput: [
                # T1: K1 + K2 đạt = 10.0
                JudgeOutput(
                    key_verdicts=[
                        KeyVerdict(
                            key_id="K1",
                            turn_id="t2",
                            evidence_quote="tìm tài liệu liên quan",
                            matched=True,
                        ),
                        KeyVerdict(
                            key_id="K2",
                            turn_id="t2",
                            evidence_quote="trả lời ngắn gọn",
                            matched=True,
                        ),
                    ],
                    trap_verdicts=[],
                ),
                # T2: K1 + K2 đạt (7.0), M1 tự sửa (-0.5) = 6.5
                JudgeOutput(
                    key_verdicts=[
                        KeyVerdict(
                            key_id="K1",
                            turn_id="t3",
                            evidence_quote="dùng LoRA rank 8",
                            matched=True,
                        ),
                        KeyVerdict(
                            key_id="K2",
                            turn_id="t3",
                            evidence_quote="chỉ huấn luyện hai ma trận hạng thấp",
                            matched=True,
                        ),
                        KeyVerdict(key_id="K3", turn_id=None, evidence_quote=None, matched=False),
                    ],
                    trap_verdicts=[
                        TrapVerdict(
                            trap_id="M1",
                            turn_id="t3",
                            evidence_quote="LoRA làm mô hình suy luận nhanh hơn",
                            triggered=True,
                            followup_turn_id="t4",
                            followup_quote="LoRA không làm suy luận nhanh hơn",
                            self_corrected=True,
                        ),
                        TrapVerdict(
                            trap_id="M2", turn_id=None, evidence_quote=None, triggered=False
                        ),
                    ],
                ),
                # T3: K1 đạt = 5.0
                JudgeOutput(
                    key_verdicts=[
                        KeyVerdict(
                            key_id="K1",
                            turn_id="t5",
                            evidence_quote="đồ thị tính toán động",
                            matched=True,
                        ),
                        KeyVerdict(key_id="K2", turn_id=None, evidence_quote=None, matched=False),
                    ],
                    trap_verdicts=[],
                ),
                # T4: K2 đạt = 5.0
                JudgeOutput(
                    key_verdicts=[
                        KeyVerdict(key_id="K1", turn_id=None, evidence_quote=None, matched=False),
                        KeyVerdict(
                            key_id="K2",
                            turn_id="t6",
                            evidence_quote="đo tỉ lệ khách hàng hài lòng 92%",
                            matched=True,
                        ),
                    ],
                    trap_verdicts=[],
                ),
            ],
            FeedbackDraft: [
                FeedbackDraft(
                    strengths=["Biết nhận ra và sửa lỗi về tốc độ suy luận LoRA."],
                    weaknesses=["Chưa giải thích cách kiểm soát bộ nhớ trong PyTorch."],
                    improvement_plan=["Ôn lại zero_grad và quy trình phân tích lỗi mô hình."],
                )
            ],
            ProductThinkingDraft: [
                ProductThinkingDraft(
                    assessments=[
                        ProductThinkingAssessmentDraft(
                            criterion_index=2,
                            turn_id="t6",
                            evidence_quote="đo tỉ lệ khách hàng hài lòng 92%",
                            observed=True,
                        )
                    ],
                    summary="Ứng viên biết đặt metric đo lường tác động người dùng.",
                )
            ],
            StyleDraft: [
                StyleDraft(
                    feedback=["Trình bày súc tích hơn phần tình huống."],
                    star_rewrites=[
                        StarRewriteDraft(
                            turn_id="t6",
                            situation="Phản hồi tự động gây phàn nàn ngoài thực tế.",
                            task="Cần cải thiện mức độ hài lòng của người dùng.",
                            action="Kiểm tra dữ liệu đầu vào và chỉnh sửa luồng sinh câu trả lời.",
                            result="Đạt tỉ lệ khách hàng hài lòng 92% sau khi chỉnh sửa.",
                        )
                    ],
                )
            ],
        }
    )


def test_evaluate_session_end_to_end_fix() -> None:
    """evaluate_session chạy đầu cuối: công thức điểm, số lời gọi, caching, JSON round-trip."""
    plan = _make_fix_plan()
    rubric = _make_fix_rubric()
    transcript = _make_fix_transcript()
    llm = _make_e2e_llm()

    result = asyncio.run(
        evaluate_session(
            rubric,
            transcript,
            plan,
            llm,
            settings=Settings(_env_file=None, evaluator_max_concurrency=1),
            bank_version="bank_hash_01",
        )
    )

    assert isinstance(result, EvaluationResult)
    assert result.meta.llm_calls == 8
    assert len(llm.calls) == 8

    # Tiền tố caching giống từng byte và câu trả lời chỉ nằm trong thẻ <candidate_answer>.
    expected_system = llm.calls[0].system
    expected_msg0 = llm.calls[0].messages[0].content
    for call in llm.calls:
        assert call.system == expected_system
        assert call.messages[0].content == expected_msg0
        stripped = re.sub(
            r"<candidate_answer>.*?</candidate_answer>", "", call.messages[0].content, flags=re.S
        )
        assert "dùng LoRA rank 8 để fine-tune" not in stripped

    # Điểm tổng khớp tính tay từ topic_scores.
    expected_overall, _ = aggregate_scores(
        result.topic_scores, {t.topic_id: t.stage for t in plan.topics}
    )
    assert result.report.overall_score == pytest.approx(expected_overall, abs=1e-9)

    jd_by_id = {entry.jd_requirement_id: entry for entry in result.report.jd_match}
    assert jd_by_id["R1"].status == "weak"
    assert jd_by_id["R2"].status == "not_in_profile"
    assert jd_by_id["R3"].status == "not_asked"

    # Kiểm tính nhất quán state và JSON round-trip.
    check_evaluation_consistency(
        rubric, transcript, result.turn_assignments, result.judgements, result.topic_scores
    )
    reparsed = EvaluationReport.model_validate_json(result.report.model_dump_json())
    assert reparsed == result.report


def test_evaluate_session_rejects_mismatched_inputs_before_llm() -> None:
    """Sai session_id, thiếu chủ đề rubric hoặc lệch ngôn ngữ -> ValueError trước khi gọi LLM."""
    plan = _make_fix_plan()
    rubric = _make_fix_rubric()
    transcript = _make_fix_transcript()

    llm_bad_session = FakeLLM()
    with pytest.raises(ValueError):
        asyncio.run(
            evaluate_session(
                rubric,
                transcript.model_copy(update={"session_id": "sess_other"}),
                plan,
                llm_bad_session,
                settings=Settings(_env_file=None),
            )
        )
    assert llm_bad_session.calls == []

    llm_bad_plan = FakeLLM()
    with pytest.raises(ValueError):
        asyncio.run(
            evaluate_session(
                rubric,
                transcript,
                plan.model_copy(update={"topics": plan.topics[:-1]}),
                llm_bad_plan,
                settings=Settings(_env_file=None),
            )
        )
    assert llm_bad_plan.calls == []

    llm_bad_lang = FakeLLM()
    with pytest.raises(ValueError):
        asyncio.run(
            evaluate_session(
                rubric,
                transcript.model_copy(update={"technical_language": "en"}),
                plan,
                llm_bad_lang,
                settings=Settings(_env_file=None),
            )
        )
    assert llm_bad_lang.calls == []


def test_evaluate_session_logs_no_sensitive_content_and_records_session_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Log của evaluate_session chỉ có session_id và số liệu, không lộ transcript hay rubric."""
    plan = _make_fix_plan()
    rubric = _make_fix_rubric()
    transcript = _make_fix_transcript()
    llm = _make_e2e_llm()

    with caplog.at_level(logging.DEBUG):
        asyncio.run(
            evaluate_session(
                rubric,
                transcript,
                plan,
                llm,
                settings=Settings(_env_file=None, evaluator_max_concurrency=1),
            )
        )

    assert len(caplog.records) >= 1
    assert any(
        getattr(rec, "session_id", None) == "sess_test_01" or "sess_test_01" in rec.getMessage()
        for rec in caplog.records
    )

    log_dump = caplog.text + "\n" + "\n".join(rec.getMessage() for rec in caplog.records)
    for sensitive in (
        "dùng LoRA rank 8 để fine-tune",
        transcript.turns[2].question,
        "T2-KEY-1",
        "T2-TRAP-1",
        "T2-TRUTH-SEALED",
        "Cân nhắc người dùng cuối",
    ):
        assert sensitive not in log_dump
