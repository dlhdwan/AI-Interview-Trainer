"""Kiểm tra sống và cấu hình công khai cho giao diện (không chạm database hay LLM)."""

from fastapi import APIRouter

from src.api.deps import DepsDep
from src.api.schemas import HealthResponse, PublicAppConfig

router = APIRouter()


@router.get("/healthz", response_model=HealthResponse)
async def healthz() -> HealthResponse:
    """Trả `ok` khi tiến trình đang chạy."""
    return HealthResponse(status="ok")


@router.get("/api/v1/config", response_model=PublicAppConfig)
async def public_config(deps: DepsDep) -> PublicAppConfig:
    """Thông tin chế độ BYOK, STT mặc định và giới hạn thời gian cho frontend."""
    settings = deps.settings
    return PublicAppConfig(
        byok_enabled=settings.byok_enabled,
        server_llm_configured=deps.llm is not None,
        server_stt_configured=deps.stt is not None,
        time_limit_seconds=(
            None
            if settings.interview_time_limit_minutes is None
            else settings.interview_time_limit_minutes * 60
        ),
    )
