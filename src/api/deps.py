"""Phụ thuộc dùng chung của API: dựng kho, LLM, STT, Agent 2 và cache cấu hình runtime."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request

from src.adapters.llm_factory import build_llm_client
from src.adapters.postgres_common import open_pool
from src.adapters.postgres_session_store import PostgresSessionStore
from src.adapters.stt_factory import build_stt_client
from src.agent2_interviewer.interviewer import Interviewer
from src.core.config import Settings
from src.core.errors import ConfigurationError
from src.interview_flow import FlowLimits
from src.ports.llm import LLMClient
from src.ports.session_store import RuntimeConfig, SessionStore
from src.ports.stt import SpeechToText


def utc_now() -> datetime:
    """Đồng hồ thật: thời điểm hiện tại theo UTC, có múi giờ."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class ApiDeps:
    """Mọi thứ route cần; test tiêm bản giả, chạy thật dựng bằng `build_api_deps`."""

    settings: Settings
    sessions: SessionStore
    llm: LLMClient
    stt: SpeechToText | None
    interviewer: Interviewer
    clock: Callable[[], datetime]


async def build_api_deps(settings: Settings) -> ApiDeps:
    """Dựng phụ thuộc thật: pool PostgreSQL phiên, LLM, STT (nếu có cấu hình) và Agent 2.

    Chỉ dùng `SESSION_DATABASE_URL`; `interviewer` không bao giờ nhận URL của database sealed.
    """
    if settings.session_database_url is None:
        raise ConfigurationError("Thiếu SESSION_DATABASE_URL cho dịch vụ interviewer.")
    pool = await open_pool(
        settings.session_database_url,
        min_size=settings.db_pool_min_size,
        max_size=settings.db_pool_max_size,
    )
    ttl = timedelta(hours=settings.session_ttl_hours)
    sessions = PostgresSessionStore(
        pool, job_max_attempts=settings.worker_max_attempts, job_ttl=ttl
    )
    try:
        llm = build_llm_client(settings)
        stt = None if settings.stt_provider == "unconfigured" else build_stt_client(settings)
    except Exception:
        await sessions.close()
        raise
    interviewer = Interviewer(llm, limits=FlowLimits.from_settings(settings), settings=settings)
    return ApiDeps(
        settings=settings,
        sessions=sessions,
        llm=llm,
        stt=stt,
        interviewer=interviewer,
        clock=utc_now,
    )


def get_deps(request: Request) -> ApiDeps:
    """Lấy `ApiDeps` đã gắn vào ứng dụng (lúc tạo app hoặc trong lifespan)."""
    deps: ApiDeps | None = request.app.state.deps
    if deps is None:
        raise ConfigurationError("Dịch vụ interviewer chưa khởi tạo xong.")
    return deps


DepsDep = Annotated[ApiDeps, Depends(get_deps)]
"""Kiểu tham số route để nhận `ApiDeps` qua dependency injection."""


class RuntimeConfigCache:
    """Cache `runtime_config` (cầu dao, trần phiên đồng thời) trong vài chục giây."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._value: RuntimeConfig | None = None
        self._fetched_at: datetime | None = None

    async def get(self, sessions: SessionStore, now: datetime) -> RuntimeConfig:
        """Trả cấu hình hiện hành; không có dòng nào trong DB thì dùng giá trị mặc định."""
        ttl = timedelta(seconds=self._settings.runtime_config_cache_seconds)
        fetched = self._fetched_at
        if self._value is not None and fetched is not None and fetched <= now < fetched + ttl:
            return self._value
        stored = await sessions.get_runtime_config()
        value = stored or RuntimeConfig(
            accept_new_sessions=True,
            max_active_sessions=self._settings.default_max_active_sessions,
            llm_fallback_enabled=False,
        )
        self._value = value
        self._fetched_at = now
        return value
