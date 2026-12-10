"""Dựng view công khai từ bản ghi phiên: chỉ lấy câu hỏi và vị trí, không bao giờ lấy kế hoạch."""

from src.api.schemas import QuestionView, SessionView
from src.core.config import Settings
from src.interview_flow import STAGE_ORDER, language_for_stage
from src.ports.session_store import SessionRecord
from src.schemas.public import InterviewTurn, IsolatedInterviewSessionState, Language, Stage


def stage_index(stage: Stage) -> int:
    """Số thứ tự giai đoạn tính từ 1."""
    return STAGE_ORDER.index(stage) + 1


def pending_turn(state: IsolatedInterviewSessionState | None) -> InterviewTurn | None:
    """Lượt đang chờ trả lời: lượt cuối khi chưa có `answer_raw`."""
    if state is None or not state.turns:
        return None
    last = state.turns[-1]
    return last if last.answer_raw is None else None


def question_view(
    turn: InterviewTurn, technical_language: Language, hr_language: Language
) -> QuestionView:
    """View câu hỏi của một lượt; ngôn ngữ theo luật của giai đoạn."""
    return QuestionView(
        turn_id=turn.turn_id,
        stage=turn.stage,
        stage_index=stage_index(turn.stage),
        kind=turn.kind,
        main_question_index=turn.main_question_index,
        question=turn.question,
        language=language_for_stage(turn.stage, technical_language, hr_language),
    )


def session_view(record: SessionRecord, settings: Settings) -> SessionView:
    """View trạng thái phiên cho giao diện."""
    state = record.state
    waiting = pending_turn(state) if record.status == "interviewing" else None
    return SessionView(
        session_id=record.session_id,
        status=record.status,
        technical_language=record.technical_language,
        hr_language=record.hr_language,
        stage=state.current_stage if state is not None else None,
        stage_index=stage_index(state.current_stage) if state is not None else None,
        main_questions_asked=state.main_questions_asked if state is not None else 0,
        max_main_questions=settings.max_main_questions,
        started_at=state.started_at if state is not None else None,
        time_limit_seconds=(
            None
            if settings.interview_time_limit_minutes is None
            else settings.interview_time_limit_minutes * 60
        ),
        current_question=(
            question_view(waiting, record.technical_language, record.hr_language)
            if waiting
            else None
        ),
        failure_code=record.failure_code,
    )
