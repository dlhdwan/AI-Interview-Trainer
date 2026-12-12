"""Notifier rỗng: bản local và test, `evaluator` tự hỏi bảng `jobs` nên không cần tín hiệu."""

from datetime import datetime

from src.ports.task_queue import JobRequest


class NoopTaskNotifier:
    """Không làm gì khi có job mới."""

    async def notify(self, job: JobRequest, *, not_before: datetime | None = None) -> None:
        """Bỏ qua tín hiệu."""

    async def close(self) -> None:
        """Không có tài nguyên để đóng."""
