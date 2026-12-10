"""Port SessionStore: lưu phiên phỏng vấn, báo cáo, phản hồi và bộ đếm giới hạn tốc độ.

Hợp đồng cho mọi adapter:
- Chỉ lưu kiểu công khai (`PublicInterviewPlan`, `IsolatedInterviewSessionState`,
  `EvaluationReport`); không bao giờ nhận hay trả rubric niêm phong.
- Chống ghi chồng bằng khóa lạc quan: `update`/`complete_with_report`/`add_feedback` nhận
  `expected_version`; lệch thì raise `SessionConflictError(code="concurrent_update")`, phiên
  không còn thì raise `SessionNotFoundError`. Khi lỗi thì không ghi gì, kể cả job kèm theo.
- Đổi trạng thái và thêm job (`JobRequest`) nằm trong cùng một transaction.
- Mọi mốc thời gian do nơi gọi truyền vào; `get` coi `expires_at <= now` là đã hết hạn.
- `create` có thể kèm trần phiên đồng thời: kiểm và chèn trong cùng một transaction (khóa), nên
  nhiều request cùng lúc không vượt trần; đầy thì raise `WaitingRoomFullError`.
- Bộ đếm chi phí (`count_answer_attempt`, `reserve_stt_seconds`) cập nhật bằng câu lệnh riêng,
  không đổi `version`, để không làm hỏng khóa lạc quan của luồng trả lời.
- Dữ liệu `candidate` đã được ẩn PII trước khi tới đây.
- Lỗi kho lưu trữ raise `StorageError` với thông báo chung.

File này chỉ import `src.schemas.public`, `src.schemas.report` và `src.ports.task_queue`.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from src.ports.task_queue import JobRequest
from src.schemas.public import (
    SESSION_ID_PATTERN,
    CandidateInput,
    IsolatedInterviewSessionState,
    Language,
    PublicInterviewPlan,
)
from src.schemas.report import EvaluationReport

SessionStatus = Literal["planning", "ready", "interviewing", "scoring", "done", "failed"]

# Các trạng thái được tính vào số phiên đang hoạt động (phòng chờ).
ACTIVE_STATUSES: Final[frozenset[SessionStatus]] = frozenset({"planning", "ready", "interviewing"})


class SessionRecord(BaseModel):
    """Một phiên phỏng vấn như được lưu. Không chứa rubric."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str = Field(pattern=SESSION_ID_PATTERN)
    status: SessionStatus
    token_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    technical_language: Language
    hr_language: Language = "en"
    consent_at: datetime
    candidate: CandidateInput  # đã ẩn PII
    plan: PublicInterviewPlan | None = None
    state: IsolatedInterviewSessionState | None = None
    failure_code: str | None = Field(default=None, pattern=r"^[a-z_]{1,64}$")
    feedback_submitted: bool = False
    version: int = Field(default=0, ge=0)
    # Bộ đếm chi phí theo phiên (xem `SessionStore.count_answer_attempt`/`reserve_stt_seconds`).
    answer_attempts: int = Field(default=0, ge=0)
    stt_seconds_used: float = Field(default=0, ge=0)
    # Khóa API LLM của người dùng (BYOK) ở dạng bản mã AES-256-GCM; xóa ngay khi phiên kết thúc.
    llm_api_key_enc: str | None = None
    created_at: datetime
    last_activity_at: datetime
    expires_at: datetime


class RuntimeConfig(BaseModel):
    """Cờ vận hành đọc từ database (cầu dao nhận phiên mới, trần phiên đồng thời)."""

    model_config = ConfigDict(extra="forbid")

    accept_new_sessions: bool = True
    max_active_sessions: int = Field(ge=0)
    llm_fallback_enabled: bool = False


class FeedbackRecord(BaseModel):
    """Phản hồi CSAT ẩn danh. Cố ý không có `session_id` nên không truy ngược về phiên."""

    model_config = ConfigDict(extra="forbid")

    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=500)  # đã ẩn PII
    versions: dict[str, str]
    created_at: datetime
    expires_at: datetime


class SessionStore(Protocol):
    """Cổng lưu phiên (PostgreSQL ở bản local, có thể thêm adapter cloud sau)."""

    async def create(
        self,
        record: SessionRecord,
        *,
        job: JobRequest,
        max_active_sessions: int | None = None,
        active_since: datetime | None = None,
    ) -> None:
        """Tạo phiên kèm job. Trùng `session_id` thì raise `SessionConflictError`.

        Có `max_active_sessions` (kèm `active_since`) thì đếm phiên đang hoạt động (như
        `count_active`) và chèn trong cùng transaction có khóa; đã đạt trần thì raise
        `WaitingRoomFullError`, không ghi gì.
        """
        ...

    async def get(self, session_id: str, *, now: datetime) -> SessionRecord | None:
        """Đọc phiên. Trả `None` nếu không có hoặc `expires_at <= now`."""
        ...

    async def update(
        self,
        session_id: str,
        *,
        expected_version: int,
        now: datetime,
        expires_at: datetime,
        status: SessionStatus | None = None,
        plan: PublicInterviewPlan | None = None,
        state: IsolatedInterviewSessionState | None = None,
        failure_code: str | None = None,
        job: JobRequest | None = None,
    ) -> SessionRecord:
        """Cập nhật phiên (khóa lạc quan). Trường truyền `None` thì giữ nguyên.

        Luôn đặt `last_activity_at = now` và tăng `version` thêm 1.
        """
        ...

    async def mark_failed(
        self, session_id: str, *, from_status: SessionStatus, failure_code: str, now: datetime
    ) -> bool:
        """Chuyển phiên sang `failed` nếu đang ở `from_status`. Trả `False` nếu không khớp."""
        ...

    async def complete_with_report(
        self,
        session_id: str,
        report: EvaluationReport,
        *,
        expected_version: int,
        now: datetime,
        expires_at: datetime,
    ) -> None:
        """Ghi báo cáo, chuyển `done` và đặt hạn mới cho phiên, các lượt và báo cáo."""
        ...

    async def get_report(self, session_id: str, *, now: datetime) -> EvaluationReport | None:
        """Đọc báo cáo. Trả `None` nếu chưa có, đã hết hạn hoặc phiên không tồn tại."""
        ...

    async def delete(self, session_id: str, *, job: JobRequest | None) -> bool:
        """Xóa phiên (lượt và báo cáo xóa theo) và thêm job nếu có.

        Phiên không tồn tại thì vẫn thêm job và trả `False`.
        """
        ...

    async def count_active(self, *, active_since: datetime) -> int:
        """Đếm phiên ở trạng thái `ACTIVE_STATUSES` có `last_activity_at >= active_since`."""
        ...

    async def increment_rate_limit(self, bucket: str, *, expires_at: datetime) -> int:
        """Tăng bộ đếm của `bucket` và trả số đếm sau khi tăng."""
        ...

    async def release_rate_limit(self, bucket: str) -> None:
        """Trả lại một lượt đã đếm của `bucket` (không xuống dưới 0, bucket không có thì bỏ qua).

        Dùng khi yêu cầu tạo phiên bị từ chối vì đầu vào sai trước khi tốn lượt gọi LLM,
        để ứng viên sửa CV rồi gửi lại mà không bị khóa.
        """
        ...

    async def count_answer_attempt(self, session_id: str) -> int:
        """Tăng bộ đếm số lần gọi `POST /answers` của phiên và trả số đếm SAU khi tăng.

        Gọi TRƯỚC khi gọi STT/LLM. Không đổi `version`. Phiên không còn thì raise
        `SessionNotFoundError`.
        """
        ...

    async def reserve_stt_seconds(self, session_id: str, *, seconds: float, budget: float) -> bool:
        """Cộng `seconds` vào tổng số giây audio đã gửi STT nếu tổng mới không vượt `budget`.

        Trả `False` (không cộng gì) nếu vượt ngân sách. Không đổi `version`. Phiên không còn thì
        raise `SessionNotFoundError`.
        """
        ...

    async def get_runtime_config(self) -> RuntimeConfig | None:
        """Đọc cờ vận hành. Trả `None` nếu chưa có dòng cấu hình."""
        ...

    async def add_feedback(
        self,
        session_id: str,
        feedback: FeedbackRecord,
        *,
        expected_version: int,
        now: datetime,
    ) -> None:
        """Ghi phản hồi ẩn danh và đặt `feedback_submitted`. Mỗi phiên chỉ một lần.

        Gửi lần hai raise `SessionConflictError(code="feedback_already_sent")`.
        """
        ...

    async def purge_expired(self, *, now: datetime) -> int | None:
        """Xóa dữ liệu có `expires_at < now`. Trả số dòng đã xóa, `None` nếu nơi khác đang dọn."""
        ...

    async def existing_session_ids(self, session_ids: Sequence[str]) -> set[str]:
        """Trả tập con của `session_ids` đang tồn tại (dùng để quét rubric mồ côi)."""
        ...

    async def close(self) -> None:
        """Giải phóng tài nguyên của adapter."""
        ...
