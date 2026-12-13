"""Schema đầu ra LLM của Agent 2 và hàm hậu kiểm ngữ nghĩa.

Ràng buộc ở schema cố ý nhẹ (trần rộng hơn `MAX_QUESTION_CHARS`) để vi phạm đi đường thử lại có
thông báo rõ, không làm hỏng cả lời gọi. Hàm kiểm trả thông báo không chèn nội dung câu hỏi hay
câu trả lời (để an toàn khi đưa lại cho LLM hoặc ghi log).
"""

from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from src.interview_flow import PreliminaryAssessment, ProposedAction
from src.schemas.public import ProbeType, PublicInterviewPlan, TopicStatus

# Trần độ dài câu hỏi hiển thị (bằng trần `seed_question` của kế hoạch công khai).
MAX_QUESTION_CHARS: Final = 500


class InterviewerDecision(BaseModel):
    """Đầu ra của lời gọi LLM chính trong một lượt: đánh giá sơ bộ và đề xuất câu hỏi kế tiếp."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    answer_assessment: str = Field(
        min_length=1,
        max_length=1000,
        description="Nhận xét ngắn về câu trả lời vừa rồi, viết trước khi quyết định.",
    )
    topic_status: TopicStatus = Field(
        description="Đánh giá sơ bộ chủ đề: solid (vững), weak (yếu) hoặc unclear (chưa rõ)."
    )
    jd_requirements_answered: list[str] = Field(
        default_factory=list,
        max_length=30,
        description=(
            "Id yêu cầu JD mà câu trả lời thực sự đề cập (ví dụ R1), kể cả khi ứng viên nói rõ "
            "là không biết; không có thì để rỗng."
        ),
    )
    action: ProposedAction = Field(
        description="probe: hỏi vặn; next_main: câu chính mới; end_stage: kết thúc giai đoạn."
    )
    probe_type: ProbeType | None = Field(
        default=None,
        description="Đòn hỏi vặn; bắt buộc khi action là probe, ngược lại để null.",
    )
    question: str = Field(
        default="",
        max_length=2000,
        description="Đúng một câu hỏi ngắn; bắt buộc khi action là probe hoặc next_main.",
    )


class ForcedQuestion(BaseModel):
    """Đầu ra của lời gọi thứ hai: câu hỏi cho quyết định mà luật đã ép."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    question: str = Field(
        max_length=2000,
        description="Đúng một câu hỏi ngắn cho ứng viên, theo ngôn ngữ yêu cầu.",
    )


def question_violations(question: str) -> list[str]:
    """Vi phạm của một câu hỏi: rỗng (sau khi bỏ khoảng trắng) hoặc dài quá `MAX_QUESTION_CHARS`."""
    stripped = question.strip()
    if not stripped:
        return ["Trường question đang rỗng; cần đúng một câu hỏi."]
    if len(stripped) > MAX_QUESTION_CHARS:
        return [f"Trường question dài quá {MAX_QUESTION_CHARS} ký tự; hãy viết ngắn gọn hơn."]
    return []


def decision_violations(decision: InterviewerDecision) -> list[str]:
    """Vi phạm ngữ nghĩa của đề xuất; `end_stage` không kiểm câu hỏi."""
    violations: list[str] = []
    if decision.action == "probe" and decision.probe_type is None:
        violations.append("action là probe nhưng thiếu probe_type.")
    if decision.action in ("probe", "next_main"):
        violations.extend(question_violations(decision.question))
    return violations


def to_preliminary_assessment(
    decision: InterviewerDecision, plan: PublicInterviewPlan
) -> tuple[PreliminaryAssessment, int]:
    """Chuyển đề xuất thành đánh giá sơ bộ cho luật; lọc id JD lạ, bỏ trùng.

    Trả về `(đánh giá, số id bị bỏ)`. Chỉ gọi sau khi `decision_violations` rỗng.
    """
    known = {req.id for req in plan.jd_requirements}
    accepted: list[str] = []
    for requirement_id in decision.jd_requirements_answered:
        if requirement_id in known and requirement_id not in accepted:
            accepted.append(requirement_id)
    dropped = len(decision.jd_requirements_answered) - len(accepted)
    assessment = PreliminaryAssessment(
        topic_status=decision.topic_status,
        jd_requirements_answered=accepted,
        proposed_action=decision.action,
        probe_type=decision.probe_type if decision.action == "probe" else None,
    )
    return assessment, dropped
