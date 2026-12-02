"""Kiểm tra sống: không chạm database hay LLM."""

from fastapi import APIRouter

from src.api.schemas import HealthResponse

router = APIRouter()


@router.get("/healthz", response_model=HealthResponse)
async def healthz() -> HealthResponse:
    """Trả `ok` khi tiến trình đang chạy."""
    return HealthResponse(status="ok")
