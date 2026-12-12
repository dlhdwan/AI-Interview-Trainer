"""Kiểm tra sống và cấu hình công khai cho giao diện (không chạm database hay LLM)."""

from fastapi import APIRouter, Request

from src.api.deps import ApiDeps
from src.api.schemas import HealthResponse, PublicAppConfig, ServiceHoursView
from src.core.config import Settings
from src.core.service_hours import ServiceHours

router = APIRouter()


@router.get("/healthz", response_model=HealthResponse)
async def healthz() -> HealthResponse:
    """Trả `ok` khi tiến trình đang chạy."""
    return HealthResponse(status="ok")


@router.get("/api/v1/config", response_model=PublicAppConfig)
async def public_config(request: Request) -> PublicAppConfig:
    """Thông tin chế độ BYOK, STT mặc định, giới hạn thời gian và giờ mở cửa cho frontend.

    Ngoài giờ mở cửa, `interviewer` có thể chưa dựng phụ thuộc (database đang tắt) nhưng route này
    vẫn phải trả lời để giao diện báo giờ mở cửa.
    """
    deps: ApiDeps | None = request.app.state.deps
    settings: Settings = request.app.state.settings
    hours = ServiceHours.from_settings(settings)
    return PublicAppConfig(
        byok_enabled=settings.byok_enabled,
        server_llm_configured=deps is not None and deps.llm is not None,
        server_stt_configured=deps is not None and deps.stt is not None,
        time_limit_seconds=(
            None
            if settings.interview_time_limit_minutes is None
            else settings.interview_time_limit_minutes * 60
        ),
        service_hours=(
            None
            if hours is None
            else ServiceHoursView(
                open_hour=hours.open_hour,
                close_hour=hours.close_hour,
                last_session_minutes=hours.last_session_minutes,
            )
        ),
    )
