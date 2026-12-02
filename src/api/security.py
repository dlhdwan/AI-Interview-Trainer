"""Xác thực phiên bằng cookie, kiểm Origin, địa chỉ IP và nhóm đếm giới hạn tốc độ.

Cookie `__session` có dạng `<session_id>.<token>`. Chỉ băm SHA-256 của token được lưu ở database,
nên lộ database không đủ để chiếm phiên. Mọi lỗi xác thực dùng chung một thông báo 401.
"""

import hashlib
import hmac
import re
import secrets
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Final

from fastapi import Request, Response
from pydantic import SecretStr

from src.core.errors import OriginForbiddenError, SessionUnauthorizedError
from src.ports.session_store import SessionRecord, SessionStore
from src.schemas.public import SESSION_ID_PATTERN

SESSION_COOKIE: Final = "__session"
COOKIE_PATH: Final = "/api"

_SESSION_ID_RE: Final = re.compile(SESSION_ID_PATTERN)
_UNAUTHORIZED_MESSAGE: Final = "Phiên không hợp lệ hoặc đã hết hạn."
_FORBIDDEN_ORIGIN_MESSAGE: Final = "Nguồn gửi yêu cầu không được phép."
# Băm giả để thời gian xử lý khi phiên không tồn tại gần giống khi token sai.
_DUMMY_TOKEN_HASH: Final = "0" * 64


def new_session_credentials() -> tuple[str, str]:
    """Sinh `(session_id, token)` mới: ID ngẫu nhiên 32 ký tự hex và token URL-safe."""
    return uuid.uuid4().hex, secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Băm SHA-256 của token (chuỗi hex 64 ký tự) để lưu thay cho token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def parse_session_cookie(value: str | None) -> tuple[str, str] | None:
    """Tách cookie ở dấu chấm đầu tiên thành `(session_id, token)`; sai dạng thì trả `None`."""
    if not value or "." not in value:
        return None
    session_id, _, token = value.partition(".")
    if not token or _SESSION_ID_RE.fullmatch(session_id) is None:
        return None
    return session_id, token


def verify_token(token: str, token_hash: str) -> bool:
    """So sánh token với băm đã lưu bằng phép so sánh thời gian không đổi."""
    return hmac.compare_digest(hash_token(token), token_hash)


def check_origin(origin: str | None, allowed: Sequence[str]) -> None:
    """Chỉ cho qua khi header Origin có mặt và nằm trong danh sách cho phép."""
    if not origin or origin not in allowed:
        raise OriginForbiddenError(_FORBIDDEN_ORIGIN_MESSAGE)


def client_ip(forwarded_for: str | None, peer: str | None, *, trusted_hops: int) -> str:
    """Địa chỉ IP của client: phần tử thứ `trusted_hops` tính từ phải của X-Forwarded-For.

    `trusted_hops=0` hoặc không có header thì dùng địa chỉ kết nối trực tiếp. Header ngắn hơn số
    hop tin cậy thì cũng dùng địa chỉ kết nối, vì không thể tin phần tử nào do client tự điền.
    """
    fallback = peer or "unknown"
    if trusted_hops <= 0 or not forwarded_for:
        return fallback
    parts = [item.strip() for item in forwarded_for.split(",") if item.strip()]
    if len(parts) < trusted_hops:
        return fallback
    return parts[-trusted_hops]


def ip_rate_bucket(ip: str, *, salt: SecretStr, now: datetime) -> str:
    """Tên nhóm đếm theo giờ: HMAC-SHA256 của IP (không lưu IP gốc) cộng mốc giờ UTC."""
    digest = hmac.new(salt.get_secret_value().encode("utf-8"), ip.encode("utf-8"), "sha256")
    return f"{digest.hexdigest()}_{now.astimezone(UTC):%Y%m%d%H}"


def set_session_cookie(
    response: Response, session_id: str, token: str, *, secure: bool, max_age: int
) -> None:
    """Đặt cookie phiên: HttpOnly, SameSite=Strict, Path=/api, `Secure` theo cấu hình."""
    response.set_cookie(
        SESSION_COOKIE,
        f"{session_id}.{token}",
        max_age=max_age,
        path=COOKIE_PATH,
        secure=secure,
        httponly=True,
        samesite="strict",
    )


def clear_session_cookie(response: Response, *, secure: bool) -> None:
    """Xóa cookie phiên (Max-Age=0) với đúng thuộc tính đã dùng khi đặt."""
    response.delete_cookie(
        SESSION_COOKIE, path=COOKIE_PATH, secure=secure, httponly=True, samesite="strict"
    )


async def authorize_session(
    request: Request, session_id: str, *, sessions: SessionStore, now: datetime
) -> SessionRecord:
    """Xác thực yêu cầu thuộc về phiên `session_id`; mọi lỗi đều là 401 cùng một thông báo."""
    parsed = parse_session_cookie(request.cookies.get(SESSION_COOKIE))
    if parsed is None or parsed[0] != session_id:
        raise SessionUnauthorizedError(_UNAUTHORIZED_MESSAGE)
    record = await sessions.get(session_id, now=now)
    if record is None:
        verify_token(parsed[1], _DUMMY_TOKEN_HASH)
        raise SessionUnauthorizedError(_UNAUTHORIZED_MESSAGE)
    if not verify_token(parsed[1], record.token_hash):
        raise SessionUnauthorizedError(_UNAUTHORIZED_MESSAGE)
    return record
