"""Chọn adapter TaskNotifier theo cấu hình."""

from src.adapters.cloud_tasks_notifier import build_cloud_tasks_notifier
from src.adapters.noop_task_notifier import NoopTaskNotifier
from src.core.config import Settings
from src.ports.task_notifier import TaskNotifier


def build_task_notifier(settings: Settings) -> TaskNotifier:
    """Tạo `TaskNotifier` theo `settings.task_dispatcher` (`none` thì không làm gì)."""
    if settings.task_dispatcher == "cloud_tasks":
        return build_cloud_tasks_notifier(settings)
    return NoopTaskNotifier()
