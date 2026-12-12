"""Model công khai của API: mọi model `extra="forbid"`, không chứa trường nào của rubric.

Báo cáo cuối buổi dùng thẳng `EvaluationReport` (`src.schemas.report`). Các model ở đây chỉ dùng cho
`interviewer`, nên nằm trong `src/api/` thay vì `src/schemas/public.py`.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.ports.session_store import SessionStatus
from src.schemas.public import TURN_ID_PATTERN, Language, Stage, TurnKind

# Trạng thái trả cho client; "deleted" chỉ xuất hiện trong phản hồi của DELETE.
ResponseStatus = SessionStatus | Literal["deleted"]


class _ApiModel(BaseModel):
    """Nền chung: cấm trường lạ."""

    model_config = ConfigDict(extra="forbid")


class QuestionView(_ApiModel):
    """Câu hỏi đang chờ trả lời (chỉ gồm văn bản câu hỏi và vị trí trong buổi phỏng vấn)."""

    turn_id: str
    stage: Stage
    stage_index: int = Field(ge=1, le=6)
    kind: TurnKind
    main_question_index: int = Field(ge=1)
    question: str
    language: Language


class SessionView(_ApiModel):
    """Trạng thái phiên cho giao diện: không có kế hoạch, chủ đề hay gợi ý hỏi xoáy."""

    session_id: str
    status: SessionStatus
    technical_language: Language
    hr_language: Language
    stage: Stage | None
    stage_index: int | None
    main_questions_asked: int
    max_main_questions: int
    started_at: datetime | None
    time_limit_seconds: int | None
    current_question: QuestionView | None
    failure_code: str | None


class CreateSessionResponse(_ApiModel):
    """Kết quả tạo phiên (202): worker sẽ lập kế hoạch tiếp."""

    session_id: str
    status: SessionStatus


class AnswerTextRequest(_ApiModel):
    """Câu trả lời dạng văn bản."""

    turn_id: str = Field(pattern=TURN_ID_PATTERN)
    text: str = Field(min_length=1)


class AnswerResponse(_ApiModel):
    """Kết quả một lượt trả lời: transcript đã ẩn PII và câu hỏi kế tiếp (nếu còn)."""

    transcript: str
    status: SessionStatus
    next: QuestionView | None


class StatusResponse(_ApiModel):
    """Trạng thái ngắn của phiên sau finish, feedback hoặc xóa."""

    session_id: str
    status: ResponseStatus


class FeedbackRequest(_ApiModel):
    """Đánh giá của người dùng về buổi luyện tập (không gắn với phiên khi lưu)."""

    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=500)


class HealthResponse(_ApiModel):
    """Phản hồi của `/healthz`."""

    status: Literal["ok"]


class ServiceHoursView(_ApiModel):
    """Giờ mở cửa theo giờ Việt Nam; phiên mới dừng nhận trước giờ đóng `last_session_minutes`."""

    open_hour: int
    close_hour: int
    last_session_minutes: int


class PublicAppConfig(_ApiModel):
    """Cấu hình công khai cho giao diện (BYOK, STT mặc định, giới hạn thời gian, giờ mở cửa)."""

    byok_enabled: bool
    server_llm_configured: bool
    server_stt_configured: bool
    time_limit_seconds: int | None
    service_hours: ServiceHoursView | None = None


class ErrorDetail(_ApiModel):
    """Một lỗi kiểm tra dữ liệu: chỉ vị trí và loại lỗi, không bao giờ kèm giá trị đã gửi."""

    loc: list[str | int]
    type: str


class ErrorBody(_ApiModel):
    """Nội dung lỗi chuẩn hóa."""

    code: str
    message: str
    details: list[ErrorDetail] | None = None


class ErrorResponse(_ApiModel):
    """Khung phản hồi lỗi."""

    error: ErrorBody
