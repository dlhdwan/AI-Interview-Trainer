"""Ứng dụng FastAPI của dịch vụ `interviewer`: dựng middleware, xử lý lỗi và gắn các router.

`app = create_app()` không mở kết nối nào lúc import; lifespan mới dựng kết nối khi chạy thật.
"""

import asyncio
import logging
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from pydantic import SecretStr
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse

from src.api.deps import ApiDeps, RuntimeConfigCache, build_api_deps, utc_now
from src.api.middleware import (
    BodySizeLimitMiddleware,
    RequestContextMiddleware,
    ServiceHoursMiddleware,
    security_headers,
)
from src.api.routes import answers, health, reports, sessions
from src.api.schemas import ErrorBody, ErrorDetail, ErrorResponse
from src.core.config import Settings, get_settings
from src.core.errors import (
    AppError,
    ConfigurationError,
    ExternalProviderError,
    WaitingRoomFullError,
)
from src.core.logging import configure_logging
from src.core.service_hours import ServiceHours, ServiceState

logger = logging.getLogger(__name__)

_ANSWERS_PATH: Final = re.compile(r"^/api/v1/sessions/[^/]+/answers$")
_CREATE_PATH: Final = "/api/v1/sessions"
_BODY_LIMIT_FACTOR: Final = 4  # mỗi ký tự UTF-8 tối đa 4 byte
_ANSWER_BODY_SLACK: Final = 4096
_WAITING_ROOM_RETRY_SECONDS: Final = 30

_PROVIDER_MESSAGE: Final = "Dịch vụ AI tạm thời không phản hồi, vui lòng thử lại sau."
_LLM_AUTH_MESSAGE: Final = (
    "Khóa API Gemini không hợp lệ hoặc đã bị từ chối. Vui lòng kiểm tra lại khóa API của bạn."
)
_STT_AUTH_MESSAGE: Final = (
    "Khóa API Groq không hợp lệ hoặc đã bị từ chối. Vui lòng kiểm tra lại hoặc gõ văn bản."
)
_GENERIC_SERVER_MESSAGE: Final = "Hệ thống đang gặp sự cố, vui lòng thử lại sau."
_VALIDATION_MESSAGE: Final = "Dữ liệu gửi lên không hợp lệ."
# Thông báo cố định cho từng mã lỗi 5xx: không bao giờ lấy `exc.message` của lỗi hệ thống.
_SERVER_MESSAGES: Final[dict[str, str]] = {
    "service_unavailable": "Hệ thống tạm ngừng nhận phiên mới, vui lòng quay lại sau.",
    "waiting_room_full": "Hệ thống đang đầy, vui lòng thử lại sau ít phút.",
    "stt_unconfigured": "Chưa cấu hình nhận dạng giọng nói.",
    "storage_unavailable": "Không truy cập được kho lưu trữ lúc này, vui lòng thử lại sau.",
}
_HTTP_CODES: Final[dict[int, str]] = {404: "not_found", 405: "method_not_allowed"}


def _body_limit(settings: Settings, method: str, path: str) -> int:
    """Giới hạn byte của body theo route (xem plan: tạo phiên, trả lời, còn lại)."""
    if method == "POST" and path == _CREATE_PATH:
        return settings.cv_max_bytes + _BODY_LIMIT_FACTOR * settings.request_body_max_bytes
    if method == "POST" and _ANSWERS_PATH.match(path):
        return settings.stt_max_audio_bytes + _ANSWER_BODY_SLACK
    return settings.request_body_max_bytes


def _error_response(
    status: int,
    code: str,
    message: str,
    *,
    details: list[ErrorDetail] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Phản hồi lỗi chuẩn hóa; luôn gắn header bảo mật (kể cả lỗi 500 đi ngoài middleware)."""
    body = ErrorResponse(error=ErrorBody(code=code, message=message, details=details))
    merged = security_headers()
    merged.update(headers or {})
    return JSONResponse(
        body.model_dump(mode="json", exclude_none=True), status_code=status, headers=merged
    )


async def _handle_app_error(request: Request, exc: Exception) -> JSONResponse:
    """`AppError` thành phản hồi chuẩn hóa; lỗi 5xx chỉ trả thông báo chung."""
    assert isinstance(exc, AppError)
    if isinstance(exc, ExternalProviderError):
        logger.error("provider_error", extra={"event": "provider_error", "error_code": exc.code})
        if exc.code == "llm_auth_error":
            return _error_response(401, "llm_auth_error", _LLM_AUTH_MESSAGE)
        if exc.code == "stt_auth_error":
            return _error_response(401, "stt_auth_error", _STT_AUTH_MESSAGE)
        return _error_response(503, "provider_unavailable", _PROVIDER_MESSAGE)
    headers = None
    if isinstance(exc, WaitingRoomFullError):
        headers = {"Retry-After": str(_WAITING_ROOM_RETRY_SECONDS)}
    if exc.http_status >= 500:
        logger.error("server_error", extra={"event": "server_error", "error_code": exc.code})
        message = _SERVER_MESSAGES.get(exc.code, _GENERIC_SERVER_MESSAGE)
        return _error_response(exc.http_status, exc.code, message, headers=headers)
    return _error_response(exc.http_status, exc.code, exc.message, headers=headers)


async def _handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    """Lỗi kiểm tra dữ liệu: chỉ trả vị trí và loại lỗi, không phản chiếu giá trị đã gửi."""
    assert isinstance(exc, RequestValidationError)
    details = [
        ErrorDetail(
            loc=[part if isinstance(part, int) else str(part) for part in error["loc"]],
            type=str(error["type"]),
        )
        for error in exc.errors()
    ]
    return _error_response(422, "validation_error", _VALIDATION_MESSAGE, details=details)


async def _handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
    """Lỗi HTTP của Starlette (404, 405...) theo cùng khung lỗi, không dùng `detail` gốc."""
    assert isinstance(exc, StarletteHTTPException)
    code = _HTTP_CODES.get(exc.status_code, "http_error")
    return _error_response(exc.status_code, code, "Yêu cầu không hợp lệ.")


async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    """Lỗi chưa lường trước: ghi tên lớp lỗi (không ghi nội dung) và trả 500 chung."""
    logger.error(
        "unhandled_error", extra={"event": "unhandled_error", "error_code": type(exc).__name__}
    )
    return _error_response(500, "internal_error", _GENERIC_SERVER_MESSAGE)


def _check_startup(settings: Settings) -> None:
    """Từ chối khởi động khi cấu hình phá cô lập hoặc bật tính năng chưa có."""
    if settings.sealed_database_url is not None:
        raise ConfigurationError(
            "interviewer không được nhận SEALED_DATABASE_URL (rubric chỉ dành cho evaluator)."
        )
    if settings.bot_check_enabled:
        raise ConfigurationError("BOT_CHECK_ENABLED chưa được hỗ trợ: dịch vụ chống bot chưa chốt.")


def _ip_salt(settings: Settings) -> SecretStr:
    """Muối băm IP: lấy từ cấu hình; thiếu (chỉ được phép ngoài production) thì sinh ngẫu nhiên.

    Muối ngẫu nhiên mất khi khởi động lại và không chia sẻ giữa các tiến trình, nên giới hạn tần
    suất theo IP yếu đi; compose bắt buộc `RATE_LIMIT_IP_SALT`. Chỉ cảnh báo một lần lúc dựng app.
    """
    if settings.rate_limit_ip_salt is not None and settings.rate_limit_ip_salt.get_secret_value():
        return settings.rate_limit_ip_salt
    logger.warning(
        "rate_limit_ip_salt_random",
        extra={"event": "rate_limit_ip_salt_random", "error_code": "salt_missing"},
    )
    return SecretStr(secrets.token_hex(16))


def _mount_routes(app: FastAPI, router: APIRouter) -> None:
    """Gắn thẳng từng route của `router` vào app (giữ prefix, dependency và response_model).

    Không dùng `include_router` vì bản FastAPI hiện tại bọc router đã gắn trong một lớp lười,
    khiến `app.routes` không còn liệt kê từng `APIRoute` (các test cô lập duyệt danh sách này).
    """
    app.router.routes.extend(router.routes)


def create_app(deps: ApiDeps | None = None) -> FastAPI:
    """Dựng ứng dụng. `deps=None` thì lifespan tự dựng kết nối thật từ cấu hình môi trường.

    Nếu tiến trình khởi động ngoài giờ mở cửa (database đang tắt), kết nối được dựng ở yêu cầu
    đầu tiên sau khi mở cửa thay vì làm hỏng lúc khởi động.
    """
    settings = deps.settings if deps is not None else get_settings()
    clock = deps.clock if deps is not None else utc_now
    hours = ServiceHours.from_settings(settings)
    build_lock = asyncio.Lock()
    owned: list[ApiDeps] = []

    def service_state() -> ServiceState:
        return "open" if hours is None else hours.state_at(clock())

    async def ensure_deps() -> None:
        if app.state.deps is not None:
            return
        async with build_lock:
            if app.state.deps is None:
                built = await build_api_deps(settings)
                owned.append(built)
                app.state.deps = built

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        _check_startup(settings)
        if app.state.deps is None:
            configure_logging(settings.log_level)
            if service_state() != "closed":
                await ensure_deps()
        try:
            yield
        finally:
            for built in owned:
                await built.notifier.close()
                await built.sessions.close()

    development = settings.app_env == "development"
    app = FastAPI(
        title="AI Interview Trainer API",
        lifespan=lifespan,
        docs_url="/docs" if development else None,
        redoc_url=None,
        openapi_url="/openapi.json" if development else None,
    )
    app.state.deps = deps
    app.state.settings = settings
    app.state.runtime_cache = RuntimeConfigCache(settings)
    app.state.ip_salt = _ip_salt(settings)

    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(Exception, _handle_unexpected)

    # Thứ tự: phần thêm sau nằm ngoài. RequestContext ngoài cùng để mọi response đều có header.
    app.add_middleware(
        BodySizeLimitMiddleware,
        limit_for=lambda method, path: _body_limit(settings, method, path),
    )
    if hours is not None:
        app.add_middleware(ServiceHoursMiddleware, state=service_state, ensure_ready=ensure_deps)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=[
            "Content-Type",
            "X-Turn-Id",
            "X-Bot-Check-Token",
            "X-LLM-Api-Key",
            "X-STT-Api-Key",
        ],
    )
    app.add_middleware(RequestContextMiddleware)

    for router in (health.router, sessions.router, answers.router, reports.router):
        _mount_routes(app, router)
    return app


app: FastAPI = create_app()
