"""Gọi `TaskNotifier` theo kiểu "cố gắng hết sức": lỗi nào cũng chỉ ghi cảnh báo, không lan ra."""

import logging
from datetime import datetime

from src.ports.task_notifier import TaskNotifier
from src.ports.task_queue import JobRequest

logger = logging.getLogger(__name__)


async def notify_safely(
    notifier: TaskNotifier, job: JobRequest, *, not_before: datetime | None = None
) -> None:
    """Báo `evaluator` có job (sau khi store đã commit); mọi `Exception` chỉ được ghi cảnh báo.

    Mất tín hiệu không mất job (job nằm trong bảng `jobs`, lần quét sau sẽ lấy), nên không để
    lỗi này làm hỏng luồng gọi. Log chỉ có loại job, mã lỗi hoặc tên lớp lỗi và mã HTTP của nhà
    cung cấp (nếu có), không có nội dung phiên.
    """
    try:
        await notifier.notify(job, not_before=not_before)
    except Exception as exc:  # ranh giới best-effort: không nuốt âm thầm, chỉ ghi cảnh báo
        extra: dict[str, object] = {
            "event": "task_notify_failed",
            "job_kind": job.kind,
            "error_code": getattr(exc, "code", type(exc).__name__),
        }
        status = getattr(exc, "provider_status", None)
        if isinstance(status, int):
            extra["status"] = status
        logger.warning("task_notify_failed", extra=extra)
