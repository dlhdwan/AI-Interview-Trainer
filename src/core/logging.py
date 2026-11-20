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
    }
)

_BASE_LOG_FIELDS: frozenset[str] = frozenset({"timestamp", "severity", "logger", "message"})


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
    """Thiết lập root logger xuất log JSON sạch ra stdout hoặc stream chỉ định."""
    target_stream = stream if stream is not None else sys.stdout
    handler = logging.StreamHandler(target_stream)
    handler.setFormatter(SafeJsonFormatter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(level.upper())


def get_logger(name: str) -> logging.Logger:
    """Lấy logger theo tên module."""
    return logging.getLogger(name)
