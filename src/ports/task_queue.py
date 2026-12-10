"""Port TaskQueue: hàng đợi việc nền giữa `interviewer` và `evaluator`.

Hợp đồng cho mọi adapter:
- Job không mang nội dung, chỉ có loại việc và ID phiên (không JD, CV, transcript, rubric).
- `dedupe_key` (`{kind}:{session_id}`) là duy nhất: thêm hai lần cùng khóa thì chỉ có một job.
- `claim` chỉ lấy job `queued` có `run_after <= now`, theo thứ tự `run_after` tăng dần; mỗi lần
  claim tăng `attempts` và đánh dấu `running`. Hai lần claim không bao giờ trả cùng một job.
- `heartbeat` gia hạn `locked_at` của job đang chạy; `requeue_stale` chỉ lấy job mất heartbeat.
- Mọi mốc thời gian do nơi gọi truyền vào (`now`), adapter không tự đọc đồng hồ.
- Lỗi kho lưu trữ raise `StorageError` với thông báo chung.

File này không import `src.schemas.*`.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

JobKind = Literal["plan", "score", "purge"]
JobStatus = Literal["queued", "running", "done", "failed"]


@dataclass(frozen=True)
class JobRequest:
    """Yêu cầu thêm một job (chưa có ID, chưa có trạng thái)."""

    kind: JobKind
    session_id: str

    @property
    def dedupe_key(self) -> str:
        """Khóa chống trùng: mỗi loại việc chỉ có một job cho mỗi phiên."""
        return f"{self.kind}:{self.session_id}"


@dataclass(frozen=True)
class Job:
    """Một job đã được `claim`. Không có payload hay nội dung nào ngoài ID phiên."""

    job_id: str
    kind: JobKind
    session_id: str
    attempts: int
    max_attempts: int


class TaskQueue(Protocol):
    """Cổng hàng đợi job (PostgreSQL ở bản local, có thể thêm adapter cloud sau)."""

    async def enqueue(self, job: JobRequest, *, now: datetime, expires_at: datetime) -> bool:
        """Thêm job, chạy được từ `now`. Trả `False` nếu đã có job cùng `dedupe_key`."""
        ...

    async def claim(self, *, worker_id: str, now: datetime) -> Job | None:
        """Lấy một job đến hạn và đánh dấu đang chạy. Trả `None` nếu hàng đợi rỗng."""
        ...

    async def complete(self, job_id: str) -> None:
        """Đánh dấu job đã xong."""
        ...

    async def retry_later(self, job_id: str, *, run_after: datetime, error_code: str) -> None:
        """Đưa job về `queued` để chạy lại từ `run_after`, ghi mã lỗi lần vừa rồi."""
        ...

    async def fail(self, job_id: str, *, error_code: str) -> None:
        """Đánh dấu job thất bại hẳn, sẽ không được claim nữa."""
        ...

    async def last_error_code(self, job_id: str) -> str | None:
        """Mã lỗi của lần chạy thất bại gần nhất của job (`None` nếu chưa có hoặc job không còn)."""
        ...

    async def heartbeat(self, job_id: str, *, now: datetime) -> bool:
        """Gia hạn `locked_at = now` của job đang `running`. Trả `False` nếu job không còn chạy.

        Worker gọi định kỳ trong lúc chạy job dài để `requeue_stale` chỉ lấy lại job đã mất
        heartbeat (worker chết), không lấy job vẫn đang được xử lý.
        """
        ...

    async def requeue_stale(self, *, locked_before: datetime) -> int:
        """Đặt lại `queued` các job `running` có `locked_at < locked_before`. Trả số job.

        Job còn heartbeat có `locked_at` mới nên không bị lấy.
        """
        ...

    async def close(self) -> None:
        """Giải phóng tài nguyên của adapter."""
        ...
