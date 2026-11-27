"""Unit tests cho schema đầu ra LLM và hậu kiểm của Agent 2 (`src.agent2_interviewer.schemas`)."""

import pytest
from pydantic import ValidationError

from src.agent2_interviewer.schemas import (
    MAX_QUESTION_CHARS,
    ForcedQuestion,
    InterviewerDecision,
    decision_violations,
    question_violations,
    to_preliminary_assessment,
)
from src.interview_flow import PreliminaryAssessment
from src.schemas.public import (
    JdRequirement,
    PublicInterviewPlan,
    StageGoal,
    StagePlan,
    TopicPublic,
)


def _make_plan() -> PublicInterviewPlan:
    """Tạo PublicInterviewPlan giả tối giản với R1 và R2 để kiểm lọc yêu cầu JD."""
    return PublicInterviewPlan(
        technical_language="vi",
        jd_requirements=[
            JdRequirement(
                id="R1",
                summary="Hiểu rõ kiểm soát rò rỉ dữ liệu khi tiền xử lý.",
                evidence="Nắm chắc phân tách train/test sạch.",
                topic="ML_Fundamentals",
                difficulty_tier="fundamental",
                importance="must",
            ),
            JdRequirement(
                id="R2",
                summary="Thiết kế và đánh giá pipeline RAG.",
                evidence="Từng triển khai RAG với vector search.",
                topic="GenAI_RAG_Agents",
                difficulty_tier="advanced",
                importance="must",
            ),
        ],
        stage_plan=StagePlan(
            goals=[
                StageGoal(
                    stage="intro_project",
                    objective="Giới thiệu bản thân và dự án chính.",
                    seed_question="Could you introduce yourself and your main AI project?",
                ),
                StageGoal(stage="project_deep_dive", objective="Đào sâu thiết kế dự án."),
                StageGoal(
                    stage="skills",
                    objective="Kiểm tra kỹ năng khai báo.",
                    seed_question="Bạn xử lý mất cân bằng dữ liệu bằng PyTorch ra sao?",
                ),
                StageGoal(stage="technical", objective="Kiểm tra nền tảng kỹ thuật."),
                StageGoal(stage="jd_gap", objective="Kiểm tra các yêu cầu JD còn thiếu."),
                StageGoal(
                    stage="scenario",
                    objective="Đánh giá xử lý tình huống thực tế.",
                    seed_question="Khi mô hình bị suy giảm trên production, bạn làm gì?",
                ),
            ],
            projects=["Pipeline hỏi đáp tài liệu nội bộ bằng RAG."],
            skills=["PyTorch", "RAG"],
        ),
        topics=[
            TopicPublic(
                topic_id="T1",
                name="Chia tập dữ liệu trong dự án",
                stage="project_deep_dive",
                jd_requirement_ids=["R1"],
            )
        ],
        glossary=["PyTorch", "RAG"],
    )


def test_interviewer_decision_field_order_forbid_extra_and_frozen() -> None:
    """Thứ tự field khớp JSON schema mong muốn, cấm trường lạ và bất biến sau khi tạo."""
    assert MAX_QUESTION_CHARS == 500
    assert list(InterviewerDecision.model_fields.keys()) == [
        "answer_assessment",
        "topic_status",
        "jd_requirements_answered",
        "action",
        "probe_type",
        "question",
    ]

    valid = InterviewerDecision(
        answer_assessment="Ứng viên nêu được bước chia tập trước khi chuẩn hóa.",
        topic_status="solid",
        jd_requirements_answered=["R1"],
        action="next_main",
        question="q" * 600,
    )
    assert len(valid.question) == 600

    with pytest.raises(ValidationError):
        valid.question = "câu hỏi mới"  # type: ignore[misc]

    with pytest.raises(ValidationError):
        InterviewerDecision.model_validate(
            {
                "answer_assessment": "Nhận xét hợp lệ.",
                "topic_status": "solid",
                "action": "next_main",
                "question": "Câu hỏi hợp lệ?",
                "unexpected_extra": "không hợp lệ",
            }
        )

    with pytest.raises(ValidationError):
        InterviewerDecision(
            answer_assessment="",
            topic_status="unclear",
            action="next_main",
            question="Câu hỏi hợp lệ?",
        )

    with pytest.raises(ValidationError):
        InterviewerDecision(
            answer_assessment="Nhận xét hợp lệ.",
            topic_status="unclear",
            action="next_main",
            question="q" * 2001,
        )


def test_forced_question_forbid_extra_and_frozen() -> None:
    """ForcedQuestion cấm trường lạ, bất biến và giữ trần schema 2000 ký tự."""
    fq = ForcedQuestion(question="Bạn giải thích cơ chế attention được không?")
    assert fq.question.startswith("Bạn giải thích")

    with pytest.raises(ValidationError):
        fq.question = "đổi"  # type: ignore[misc]

    with pytest.raises(ValidationError):
        ForcedQuestion.model_validate({"question": "Hợp lệ?", "extra_key": 1})

    with pytest.raises(ValidationError):
        ForcedQuestion(question="x" * 2001)


def test_decision_violations_rules_and_no_content_echo() -> None:
    """Kiểm đủ luật probe_type, độ dài/rỗng câu hỏi và không chèn nội dung vào vi phạm."""
    missing_probe_type = InterviewerDecision(
        answer_assessment="Trả lời còn chung chung.",
        topic_status="weak",
        action="probe",
        probe_type=None,
        question="Bạn có thể đưa ra phản ví dụ cho trường hợp này không?",
    )
    assert len(decision_violations(missing_probe_type)) == 1

    valid_probe = InterviewerDecision(
        answer_assessment="Trả lời còn chung chung.",
        topic_status="weak",
        action="probe",
        probe_type="counter_example",
        question="Nếu dữ liệu mất cân bằng nặng thì F1 thay đổi thế nào?",
    )
    assert decision_violations(valid_probe) == []

    blank_question = InterviewerDecision(
        answer_assessment="Trả lời đúng ý chính.",
        topic_status="solid",
        action="next_main",
        question="   \t",
    )
    assert len(decision_violations(blank_question)) == 1

    sentinel_body = "SENTINEL_Q_BODY"
    too_long_text = sentinel_body + ("a" * (MAX_QUESTION_CHARS + 1 - len(sentinel_body)))
    too_long = InterviewerDecision(
        answer_assessment="Trả lời đúng ý chính.",
        topic_status="solid",
        action="next_main",
        question=too_long_text,
    )
    violations_long = decision_violations(too_long)
    assert len(violations_long) == 1
    assert sentinel_body not in "\n".join(violations_long)

    exact_limit = InterviewerDecision(
        answer_assessment="Trả lời đúng ý chính.",
        topic_status="solid",
        action="next_main",
        question="a" * MAX_QUESTION_CHARS,
    )
    assert decision_violations(exact_limit) == []

    end_stage_empty = InterviewerDecision(
        answer_assessment="Đã đủ tín hiệu cho giai đoạn.",
        topic_status="solid",
        action="end_stage",
        question="",
    )
    assert decision_violations(end_stage_empty) == []

    end_stage_long = InterviewerDecision(
        answer_assessment="Đã đủ tín hiệu cho giai đoạn.",
        topic_status="solid",
        action="end_stage",
        question="a" * 600,
    )
    assert decision_violations(end_stage_long) == []


def test_to_preliminary_assessment_filters_jd_ids_and_normalizes_probe_type() -> None:
    """Lọc id ngoài kế hoạch, bỏ trùng giữ thứ tự và xóa probe_type khi không hỏi xoáy."""
    plan = _make_plan()

    decision = InterviewerDecision(
        answer_assessment="Ứng viên nhắc tới đánh giá RAG nhưng còn nêu thêm ý ngoài JD.",
        topic_status="solid",
        jd_requirements_answered=["R2", "R9", "R2", "x"],
        action="next_main",
        probe_type="counter_example",
        question="Bạn chọn kích thước chunk dựa trên tiêu chí nào?",
    )
    assessment, dropped = to_preliminary_assessment(decision, plan)

    assert isinstance(assessment, PreliminaryAssessment)
    assert assessment.jd_requirements_answered == ["R2"]
    assert dropped == 3
    assert assessment.proposed_action == "next_main"
    assert assessment.probe_type is None
    assert assessment.topic_status == "solid"

    probe_decision = InterviewerDecision(
        answer_assessment="Cần kiểm tra tác động từng thành phần.",
        topic_status="weak",
        jd_requirements_answered=["R2", "R1", "R2"],
        action="probe",
        probe_type="ablation_probe",
        question="Nếu bỏ bước rerank thì chất lượng truy hồi đổi ra sao?",
    )
    probe_assessment, probe_dropped = to_preliminary_assessment(probe_decision, plan)
    assert probe_assessment.jd_requirements_answered == ["R2", "R1"]
    assert probe_dropped == 1
    assert probe_assessment.proposed_action == "probe"
    assert probe_assessment.probe_type == "ablation_probe"


def test_question_violations_rules_and_no_content_echo() -> None:
    """question_violations bắt chuỗi rỗng, toàn khoảng trắng, quá 500 ký tự, không lặp."""
    assert len(question_violations("")) == 1
    assert len(question_violations("   \n\t ")) == 1

    sentinel = "SENTINEL_FORCED_Q"
    over_limit = sentinel + ("q" * (MAX_QUESTION_CHARS + 1 - len(sentinel)))
    over_violations = question_violations(over_limit)
    assert len(over_violations) == 1
    assert sentinel not in "\n".join(over_violations)

    assert question_violations("q" * MAX_QUESTION_CHARS) == []
    assert question_violations("Bạn xử lý dữ liệu nhiễu như thế nào?") == []
