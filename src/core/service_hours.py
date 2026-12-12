"""Giờ mở cửa của dịch vụ: hàm thuần, không đọc đồng hồ và không chạm hạ tầng.

Trên cloud, database bị tắt ngoài giờ mở cửa để tiết kiệm chi phí, nên `interviewer` phải tự biết
lúc nào đóng cửa mà không cần hỏi database. Không cấu hình giờ thì dịch vụ mở cả ngày.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Final, Literal

from src.core.config import Settings

# Việt Nam dùng UTC+7 quanh năm (không có giờ mùa hè) nên không cần cơ sở dữ liệu múi giờ.
VIETNAM_TZ: Final = timezone(timedelta(hours=7))

ServiceState = Literal["open", "closing", "closed"]
"""`open`: nhận phiên mới; `closing`: chỉ phục vụ phiên đang chạy; `closed`: đóng cửa."""


@dataclass(frozen=True)
class ServiceHours:
    """Khung giờ mở cửa trong ngày theo giờ Việt Nam (`close_hour` có thể là 24)."""

    open_hour: int
    close_hour: int
    last_session_minutes: int

    @classmethod
    def from_settings(cls, settings: Settings) -> "ServiceHours | None":
        """Khung giờ từ cấu hình; `None` nghĩa là mở cả ngày."""
        if settings.service_open_hour is None or settings.service_close_hour is None:
            return None
        return cls(
            open_hour=settings.service_open_hour,
            close_hour=settings.service_close_hour,
            last_session_minutes=settings.service_last_session_minutes,
        )

    def state_at(self, now: datetime) -> ServiceState:
        """Trạng thái tại thời điểm `now` (phải có múi giờ)."""
        local = now.astimezone(VIETNAM_TZ)
        minute = local.hour * 60 + local.minute
        close = self.close_hour * 60
        if not self.open_hour * 60 <= minute < close:
            return "closed"
        return "closing" if minute >= close - self.last_session_minutes else "open"
