"""Port TaskNotifier: đánh thức `evaluator` ngay khi có job mới trong hàng đợi.

Hàng đợi job vẫn là bảng `jobs` ở PostgreSQL (`TaskQueue`); notifier chỉ là tín hiệu "có việc",
không phải nơi lưu job. Mất tín hiệu thì job vẫn nằm trong bảng và sẽ được lấy ở lần quét sau.

Hợp đồng cho mọi adapter:
- Gọi sau khi transaction ghi job đã commit; adapter không được làm hỏng luồng gọi: nơi gọi bọc
  lời gọi trong `notify_safely` và chỉ ghi cảnh báo khi lỗi.
- Tín hiệu không mang nội dung: không session_id, JD, CV, transcript hay rubric.
- Log của adapter chỉ chứa loại job, mã trạng thái hoặc tên lớp lỗi, không bao giờ chứa token.

File này chỉ import `src.ports.task_queue`; không import `src.schemas.*` hay SDK của cloud.
"""

from datetime import datetime
from typing import Protocol

from src.ports.task_queue import JobRequest


class TaskNotifier(Protocol):
    """Cổng báo cho `evaluator` biết vừa có job mới."""

    async def notify(self, job: JobRequest, *, not_before: datetime | None = None) -> None:
        """Gửi tín hiệu cho job vừa được thêm. Lỗi thì raise để nơi gọi ghi cảnh báo.

        `not_before` (có múi giờ) là mốc sớm nhất nên đánh thức `evaluator`, dùng khi job được
        đặt lại để chạy sau (backoff). `None` nghĩa là đánh thức ngay.
        """
        ...

    async def close(self) -> None:
        """Giải phóng tài nguyên của adapter (kết nối HTTP...)."""
        ...
