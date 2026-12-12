"""Hàm dùng chung của các route: kiểm Origin, đọc body, tính hạn phiên, chuyển sang chấm điểm."""

from datetime import datetime, timedelta

from fastapi import Request

from src.adapters.safe_notify import notify_safely as notify_job_safely
from src.api.deps import ApiDeps, DepsDep
from src.api.security import check_origin
from src.core.config import Settings
from src.core.errors import SessionConflictError, SessionNotFoundError
from src.ports.session_store import SessionRecord
from src.ports.task_queue import JobRequest

_MUTATING_METHODS = frozenset({"POST", "DELETE"})


async def require_origin(request: Request, deps: DepsDep) -> None:
    """Yêu cầu POST/DELETE phải có Origin thuộc danh sách cho phép (chống CSRF)."""
    if request.method in _MUTATING_METHODS:
        check_origin(request.headers.get("origin"), deps.settings.allowed_origins)


async def read_body(request: Request) -> bytes:
    """Đọc body còn lại trong RAM (đã bị middleware giới hạn kích thước).

    Dùng `stream()` thay cho `body()` để Starlette không giữ thêm một bản sao trong request.
    """
    chunks = [chunk async for chunk in request.stream() if chunk]
    return b"".join(chunks)


def session_expiry(settings: Settings, now: datetime) -> datetime:
    """Hạn mới của phiên: `now` cộng thời gian sống cấu hình."""
    return now + timedelta(hours=settings.session_ttl_hours)


async def notify_safely(deps: ApiDeps, job: JobRequest) -> None:
    """Báo `evaluator` có job mới sau khi store đã commit; lỗi nào cũng chỉ ghi cảnh báo."""
    await notify_job_safely(deps.notifier, job)


async def move_to_scoring(deps: ApiDeps, record: SessionRecord, now: datetime) -> SessionRecord:
    """Chuyển phiên sang `scoring` kèm job `score`.

    Nếu có request khác ghi trước (lệch version) thì đọc lại bản mới nhất và trả về nguyên trạng,
    vì request kia đã chuyển phiên hoặc xử lý xong lượt cuối.
    """
    job = JobRequest(kind="score", session_id=record.session_id)
    try:
        updated = await deps.sessions.update(
            record.session_id,
            expected_version=record.version,
            now=now,
            expires_at=session_expiry(deps.settings, now),
            status="scoring",
            job=job,
        )
    except SessionConflictError as exc:
        if exc.code != "concurrent_update":
            raise
    else:
        await notify_safely(deps, job)
        return updated
    fresh = await deps.sessions.get(record.session_id, now=now)
    if fresh is None:
        raise SessionNotFoundError("Phiên không còn tồn tại.")
    return fresh
