"""Middleware ASGI thuần: giới hạn kích thước body, header bảo mật và log truy cập an toàn.

Log truy cập chỉ có `request_id`, mẫu route (không phải đường dẫn thô), mã trạng thái, độ trễ và
ID phiên nếu có. Không ghi IP, header, query hay nội dung request.
"""

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any, Final

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.core.errors import AppError
from src.core.service_hours import ServiceState
from src.schemas.public import SESSION_ID_PATTERN

logger = logging.getLogger(__name__)

_BODYLESS_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})
_SESSION_ID_RE: Final = re.compile(SESSION_ID_PATTERN)
_SECURITY_HEADERS: Final[tuple[tuple[str, str], ...]] = (
    ("Cache-Control", "no-store"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
)
_TOO_LARGE_MESSAGE: Final = "Nội dung gửi lên quá lớn."
_BAD_LENGTH_MESSAGE: Final = "Header Content-Length không hợp lệ."
_API_PREFIX: Final = "/api/v1/"
_CONFIG_PATH: Final = "/api/v1/config"
_CREATE_SESSION_PATH: Final = "/api/v1/sessions"
_CLOSED_MESSAGE: Final = "Hệ thống đang ngoài giờ mở cửa, vui lòng quay lại sau."
_CLOSING_MESSAGE: Final = "Sắp tới giờ đóng cửa nên hệ thống không nhận phiên mới."
_NOT_READY_MESSAGE: Final = "Hệ thống đang khởi động, vui lòng thử lại sau ít phút."


def security_headers() -> dict[str, str]:
    """Bộ header bảo mật gắn vào mọi response."""
    return dict(_SECURITY_HEADERS)


def _error_body(code: str, message: str) -> dict[str, Any]:
    """Khung lỗi chuẩn hóa giống `ErrorResponse`."""
    return {"error": {"code": code, "message": message}}


class BodySizeLimitMiddleware:
    """Từ chối 413 khi body vượt giới hạn, kể cả khi không có `Content-Length`.

    Với yêu cầu có body, middleware đọc hết body vào RAM (có chặn trần), rồi phát lại cho ứng dụng
    bên trong. Nhờ vậy route không đọc body vẫn bị chặn, và không có file tạm nào được tạo.
    """

    def __init__(self, app: ASGIApp, *, limit_for: Callable[[str, str], int]) -> None:
        self.app = app
        self._limit_for = limit_for

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Kiểm kích thước rồi chuyển tiếp yêu cầu."""
        if scope["type"] != "http" or scope["method"] in _BODYLESS_METHODS:
            await self.app(scope, receive, send)
            return
        limit = self._limit_for(scope["method"], scope["path"])
        declared = Headers(scope=scope).get("content-length")
        if declared is not None:
            try:
                declared_size = int(declared)
            except ValueError:
                declared_size = -1
            if declared_size < 0:
                await self._reject(scope, receive, send, 400, "bad_request", _BAD_LENGTH_MESSAGE)
                return
            if declared_size > limit:
                await self._reject(
                    scope, receive, send, 413, "payload_too_large", _TOO_LARGE_MESSAGE
                )
                return
        body = await self._read_body(receive, limit)
        if body is None:
            await self._reject(scope, receive, send, 413, "payload_too_large", _TOO_LARGE_MESSAGE)
            return
        await self.app(scope, _replay(body, receive), send)

    @staticmethod
    async def _read_body(receive: Receive, limit: int) -> bytes | None:
        """Đọc toàn bộ body; trả `None` nếu tổng byte vượt `limit`."""
        chunks: list[bytes] = []
        total = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return b""
            chunk: bytes = message.get("body", b"")
            total += len(chunk)
            if total > limit:
                return None
            if chunk:
                chunks.append(chunk)
            if not message.get("more_body", False):
                return b"".join(chunks)

    @staticmethod
    async def _reject(
        scope: Scope, receive: Receive, send: Send, status: int, code: str, message: str
    ) -> None:
        """Trả lỗi JSON chuẩn hóa mà không gọi ứng dụng bên trong."""
        response = JSONResponse(_error_body(code, message), status_code=status)
        await response(scope, receive, send)


def _replay(body: bytes, receive: Receive) -> Receive:
    """Phát lại body đã đọc đúng một lần, rồi chuyển các lời gọi sau cho `receive` gốc."""
    pending: list[bytes] = [body]

    async def replay() -> Message:
        if pending:
            data = pending.pop()
            return {"type": "http.request", "body": data, "more_body": False}
        return await receive()

    return replay


class ServiceHoursMiddleware:
    """Chặn API ngoài giờ mở cửa và dựng phụ thuộc khi mở cửa trở lại.

    Đứng ngoài `BodySizeLimitMiddleware` để không đọc body (CV, âm thanh) của yêu cầu bị từ chối.
    `/healthz` và `/api/v1/config` luôn đi qua vì không cần database.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        state: Callable[[], ServiceState],
        ensure_ready: Callable[[], Awaitable[None]],
    ) -> None:
        self.app = app
        self._state = state
        self._ensure_ready = ensure_ready

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Từ chối 503 theo trạng thái mở cửa, còn lại chuyển tiếp."""
        if (
            scope["type"] != "http"
            or scope["method"] == "OPTIONS"
            or not scope["path"].startswith(_API_PREFIX)
            or scope["path"] == _CONFIG_PATH
        ):
            await self.app(scope, receive, send)
            return
        state = self._state()
        creating = scope["method"] == "POST" and scope["path"] == _CREATE_SESSION_PATH
        rejection: tuple[str, str] | None = None
        if state == "closed":
            rejection = ("service_closed", _CLOSED_MESSAGE)
        elif state == "closing" and creating:
            rejection = ("service_closing", _CLOSING_MESSAGE)
        else:
            try:
                await self._ensure_ready()
            except AppError as exc:
                logger.error(
                    "deps_not_ready", extra={"event": "deps_not_ready", "error_code": exc.code}
                )
                rejection = ("storage_unavailable", _NOT_READY_MESSAGE)
        if rejection is not None:
            response = JSONResponse(_error_body(*rejection), status_code=503)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


class RequestContextMiddleware:
    """Sinh `request_id`, gắn header bảo mật vào mọi response và ghi một dòng log mỗi request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Bọc ứng dụng: đo độ trễ, gắn header, ghi log kể cả khi có lỗi chưa xử lý."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid.uuid4().hex
        started = time.perf_counter()
        status = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
                headers = MutableHeaders(scope=message)
                for name, value in _SECURITY_HEADERS:
                    headers[name] = value
                headers["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            _log_request(scope, request_id, status, started)


def _log_request(
    scope: MutableMapping[str, Any], request_id: str, status: int, started: float
) -> None:
    """Một dòng log: chỉ số liệu kỹ thuật, route theo mẫu và ID phiên nếu hợp lệ."""
    route = scope.get("route")
    route_template = getattr(route, "path", None) or "unmatched"
    extra: dict[str, Any] = {
        "event": "request",
        "request_id": request_id,
        "route": route_template,
        "status": status,
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }
    session_id = (scope.get("path_params") or {}).get("session_id")
    if isinstance(session_id, str) and _SESSION_ID_RE.fullmatch(session_id):
        extra["session_id"] = session_id
    logger.info("request", extra=extra)
