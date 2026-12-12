"""Phụ thuộc dùng chung của API: dựng kho, LLM, STT, Agent 2 và cache cấu hình runtime."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated, Final

from fastapi import Depends, Request
from pydantic import SecretStr

from src.adapters.llm_factory import build_llm_client
from src.adapters.noop_task_notifier import NoopTaskNotifier
from src.adapters.postgres_common import open_pool
from src.adapters.postgres_session_store import PostgresSessionStore
from src.adapters.stt_factory import build_stt_client
from src.adapters.task_notifier_factory import build_task_notifier
from src.agent2_interviewer.interviewer import Interviewer
from src.core.config import Settings
from src.core.errors import ConfigurationError, InputValidationError
from src.core.key_crypto import decrypt_user_secret
from src.interview_flow import FlowLimits
from src.ports.llm import LLMClient
from src.ports.session_store import RuntimeConfig, SessionRecord, SessionStore
from src.ports.stt import SpeechToText
from src.ports.task_notifier import TaskNotifier

LLM_KEY_HEADER: Final = "x-llm-api-key"
STT_KEY_HEADER: Final = "x-stt-api-key"
_MAX_API_KEY_CHARS: Final = 256


def utc_now() -> datetime:
    """Đồng hồ thật: thời điểm hiện tại theo UTC, có múi giờ."""
    return datetime.now(UTC)


def read_api_key_header(request: Request, header_name: str, *, enabled: bool) -> SecretStr | None:
    """Đọc khóa API từ header request (BYOK); trả `None` nếu trống, báo lỗi 422 nếu bất thường.

    Khi BYOK tắt (`enabled=False`) header bị bỏ qua hoàn toàn: server chỉ dùng khóa của mình,
    không nhận khóa lạ từ client và không cần `BYOK_ENCRYPTION_KEY`.
    """
    if not enabled:
        return None
    raw = request.headers.get(header_name)
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if (
        len(cleaned) > _MAX_API_KEY_CHARS
        or not cleaned.isascii()
        or any(ch.isspace() or ord(ch) < 32 for ch in cleaned)
    ):
        raise InputValidationError(
            "Khóa API gửi lên không đúng định dạng.", code="api_key_invalid", http_status=422
        )
    return SecretStr(cleaned)


@dataclass(frozen=True)
class ApiDeps:
    """Mọi thứ route cần; test tiêm bản giả, chạy thật dựng bằng `build_api_deps`."""

    settings: Settings
    sessions: SessionStore
    llm: LLMClient | None
    stt: SpeechToText | None
    interviewer: Interviewer | None
    clock: Callable[[], datetime]
    # Báo cho `evaluator` biết có job mới; mặc định không làm gì (bản local, test cũ).
    notifier: TaskNotifier = field(default_factory=NoopTaskNotifier)


def resolve_llm(
    deps: ApiDeps,
    *,
    user_key: SecretStr | None = None,
    record: SessionRecord | None = None,
) -> LLMClient:
    """Chọn `LLMClient` cho request hiện tại (ưu tiên khóa BYOK của người dùng nếu có)."""
    settings = deps.settings
    if user_key is not None:
        return build_llm_client(settings, api_key=user_key)
    if record is not None and record.llm_api_key_enc is not None:
        if settings.byok_encryption_key is None:
            raise ConfigurationError("Thiếu BYOK_ENCRYPTION_KEY để giải mã khóa API của phiên.")
        decrypted = decrypt_user_secret(
            record.llm_api_key_enc,
            master_key=settings.byok_encryption_key,
            session_id=record.session_id,
        )
        return build_llm_client(settings, api_key=decrypted)
    if settings.byok_enabled:
        raise InputValidationError(
            "Vui lòng nhập khóa API Gemini của bạn để bắt đầu.",
            code="llm_api_key_required",
            http_status=422,
        )
    if deps.llm is None:
        raise ConfigurationError("Dịch vụ chưa cấu hình khóa API LLM.")
    return deps.llm


def resolve_interviewer(
    deps: ApiDeps,
    *,
    user_key: SecretStr | None = None,
    record: SessionRecord | None = None,
) -> Interviewer:
    """Dựng `Interviewer` với khóa của phiên (BYOK) hoặc dùng lại thực thể mặc định của server."""
    uses_user_key = user_key is not None or (
        record is not None and record.llm_api_key_enc is not None
    )
    if not uses_user_key and not deps.settings.byok_enabled and deps.interviewer is not None:
        return deps.interviewer
    llm = resolve_llm(deps, user_key=user_key, record=record)
    return Interviewer(llm, limits=FlowLimits.from_settings(deps.settings), settings=deps.settings)


def resolve_stt(deps: ApiDeps, *, user_stt_key: SecretStr | None = None) -> SpeechToText | None:
    """Chọn `SpeechToText`: ưu tiên khóa Groq của người dùng; bật BYOK không dùng khóa server."""
    if user_stt_key is not None:
        return build_stt_client(deps.settings, api_key=user_stt_key)
    if deps.settings.byok_enabled:
        return None
    return deps.stt


async def build_api_deps(settings: Settings) -> ApiDeps:
    """Dựng phụ thuộc thật: pool PostgreSQL phiên, LLM, STT (nếu có cấu hình) và Agent 2.

    Chỉ dùng `SESSION_DATABASE_URL`; `interviewer` không bao giờ nhận URL của database sealed.
    `TaskNotifier` dựng theo `TASK_DISPATCHER` (`none` thì không làm gì).
    Khi `byok_enabled=True` và không có `LLM_API_KEY` phía server, `llm`/`stt`/`interviewer` là
    `None` và được dựng theo khóa người dùng gửi lên ở từng phiên.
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
        has_server_llm = settings.llm_api_key is not None and bool(
            settings.llm_api_key.get_secret_value()
        )
        llm: LLMClient | None = (
            None if settings.byok_enabled and not has_server_llm else build_llm_client(settings)
        )
        has_server_stt = (
            settings.stt_provider != "unconfigured"
            and settings.stt_api_key is not None
            and bool(settings.stt_api_key.get_secret_value())
        )
        skip_server_stt = settings.stt_provider == "unconfigured" or (
            settings.byok_enabled and not has_server_stt
        )
        stt: SpeechToText | None = None if skip_server_stt else build_stt_client(settings)
        notifier = build_task_notifier(settings)
    except Exception:
        await sessions.close()
        raise
    interviewer = (
        None
        if llm is None
        else Interviewer(llm, limits=FlowLimits.from_settings(settings), settings=settings)
    )
    return ApiDeps(
        settings=settings,
        sessions=sessions,
        llm=llm,
        stt=stt,
        interviewer=interviewer,
        clock=utc_now,
        notifier=notifier,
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
