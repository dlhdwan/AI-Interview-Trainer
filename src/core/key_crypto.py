"""Mã hóa đối xứng AEAD (AES-256-GCM) cho khóa API người dùng tự nhập (BYOK).

Khóa chỉ tồn tại dạng bản mã trong database `interview` suốt vòng đời phiên (để `evaluator` dùng
khi lập kế hoạch và chấm điểm): cột bị đặt về NULL ngay khi phiên `done` hoặc `failed`, và mất
cùng dòng phiên khi người dùng xóa hoặc job dọn 24 giờ chạy (phiên bỏ dở giữ bản mã tới lúc đó).
Mỗi bản mã gắn AAD là `session_id` nên không thể tráo giữa hai phiên khác nhau.
Không bao giờ log plaintext, ciphertext hay master key.
"""

import base64
import hashlib
import secrets
from typing import Final

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

from src.core.errors import AppError, ConfigurationError

_NONCE_BYTES: Final = 12
_VERSION_PREFIX: Final = "v1:"
_MIN_MASTER_KEY_BYTES: Final = 16


def _derive_aes_key(master_key: SecretStr) -> bytes:
    """Suy xuất khóa 256-bit từ `BYOK_ENCRYPTION_KEY` bằng SHA-256."""
    raw = master_key.get_secret_value().encode("utf-8")
    if len(raw) < _MIN_MASTER_KEY_BYTES:
        raise ConfigurationError("BYOK_ENCRYPTION_KEY phải dài tối thiểu 16 ký tự.")
    return hashlib.sha256(raw).digest()


def encrypt_user_secret(plaintext: str, *, master_key: SecretStr, session_id: str) -> str:
    """Mã hóa chuỗi khóa API bằng AES-256-GCM với AAD=`session_id`; trả chuỗi `v1:<b64>`."""
    if not plaintext:
        raise ValueError("Không thể mã hóa khóa rỗng.")
    aes = AESGCM(_derive_aes_key(master_key))
    nonce = secrets.token_bytes(_NONCE_BYTES)
    ciphertext = aes.encrypt(nonce, plaintext.encode("utf-8"), session_id.encode("utf-8"))
    token = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
    return f"{_VERSION_PREFIX}{token}"


def decrypt_user_secret(token: str, *, master_key: SecretStr, session_id: str) -> SecretStr:
    """Giải mã chuỗi `v1:<b64>` bằng AES-256-GCM với AAD=`session_id`; sai khóa/AAD thì báo lỗi."""
    if not token.startswith(_VERSION_PREFIX):
        raise AppError("Dữ liệu khóa API mã hóa không đúng định dạng.", code="byok_key_invalid")
    try:
        blob = base64.urlsafe_b64decode(token[len(_VERSION_PREFIX) :].encode("ascii"))
    except ValueError as exc:
        raise AppError("Dữ liệu khóa API mã hóa không hợp lệ.", code="byok_key_invalid") from exc
    if len(blob) <= _NONCE_BYTES:
        raise AppError("Dữ liệu khóa API mã hóa bị cắt cụt.", code="byok_key_invalid")
    nonce, ciphertext = blob[:_NONCE_BYTES], blob[_NONCE_BYTES:]
    aes = AESGCM(_derive_aes_key(master_key))
    try:
        raw = aes.decrypt(nonce, ciphertext, session_id.encode("utf-8"))
    except InvalidTag as exc:
        raise AppError(
            "Không giải mã được khóa API của phiên.", code="byok_key_decrypt_failed"
        ) from exc
    return SecretStr(raw.decode("utf-8"))
