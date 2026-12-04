"""Cấu hình log JSON an toàn, không ghi nội dung nhạy cảm ra log."""

import logging
import sys
from typing import Any, TextIO

from pythonjsonlogger.json import JsonFormatter

ALLOWED_LOG_FIELDS: frozenset[str] = frozenset(
    {
        "severity",
        "event",
        "request_id",
        "session_id",
        "route",
        "status",
        "latency_ms",
        "call",
        "model",
        "input_tokens",
        "output_tokens",
        "cached_tokens",
        "error_code",
        "stage",
        "job_id",
        "job_kind",
        "attempt",
    }
)

_BASE_LOG_FIELDS: frozenset[str] = frozenset({"timestamp", "severity", "logger", "message"})

# Logger của SDK/HTTP bên thứ ba: ở mức DEBUG chúng ghi nguyên request (bytes audio, glossary,
# prompt gửi LLM) vào `message`. Luôn giữ ở WARNING trở lên bất kể LOG_LEVEL.
_NOISY_THIRD_PARTY_LOGGERS: tuple[str, ...] = (
    "groq",
    "httpx",
    "httpcore",
    "httpx2",
    "httpcore2",
    "google_genai",
    "google.genai",
)

# Logger của uvicorn: mặc định có handler riêng (không qua `SafeJsonFormatter`) và ghi traceback
# thô lẫn access log kèm path/query. Cho đi qua handler JSON của root; access log tắt hẳn vì
# middleware của `interviewer` đã ghi một dòng JSON mỗi request (route mẫu, không có query).
_UVICORN_LOGGERS: tuple[str, ...] = ("uvicorn", "uvicorn.error")
_UVICORN_ACCESS_LOGGER = "uvicorn.access"


class SafeJsonFormatter(JsonFormatter):
    """Định dạng log JSON chỉ giữ lại metadata kỹ thuật được phép."""

    def __init__(self) -> None:
        super().__init__(
            fmt="%(levelname)s %(name)s %(message)s",
            rename_fields={"levelname": "severity", "name": "logger"},
            timestamp=True,
            json_ensure_ascii=False,
        )

    def add_fields(
        self,
        log_data: dict[str, Any],
        record: logging.LogRecord,
        message_dict: dict[str, Any],
    ) -> None:
        """Thêm trường chuẩn và lọc bỏ mọi trường ngoài danh sách cho phép."""
        super().add_fields(log_data, record, message_dict)
        if "severity" not in log_data:
            log_data["severity"] = record.levelname
        if "logger" not in log_data:
            log_data["logger"] = record.name

        permitted = _BASE_LOG_FIELDS | ALLOWED_LOG_FIELDS
        for key in [k for k in log_data if k not in permitted]:
            del log_data[key]


def configure_logging(level: str = "INFO", stream: TextIO | None = None) -> None:
    """Thiết lập root logger xuất log JSON sạch ra stdout hoặc stream chỉ định.

    Logger của `groq`, `httpx`, `httpcore`, `google_genai`... bị ép tối thiểu WARNING dù
    `level` là DEBUG: ở DEBUG các SDK này ghi nội dung request (audio thô, prompt, glossary),
    vi phạm quy tắc log không chứa nội dung ứng viên.
    """
    target_stream = stream if stream is not None else sys.stdout
    handler = logging.StreamHandler(target_stream)
    handler.setFormatter(SafeJsonFormatter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(level.upper())
    root_level = root_logger.level
    for name in _NOISY_THIRD_PARTY_LOGGERS:
        logging.getLogger(name).setLevel(max(root_level, logging.WARNING))
    _route_uvicorn_through_root()


def _route_uvicorn_through_root() -> None:
    """Gỡ handler riêng của uvicorn để log của nó đi qua handler JSON của root."""
    for name in (*_UVICORN_LOGGERS, _UVICORN_ACCESS_LOGGER):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    logging.getLogger(_UVICORN_ACCESS_LOGGER).setLevel(logging.CRITICAL + 1)


def get_logger(name: str) -> logging.Logger:
    """Lấy logger theo tên module."""
    return logging.getLogger(name)
