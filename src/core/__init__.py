"""Tiện ích nền tảng dùng chung: cấu hình, logging và hệ thống lỗi."""

from src.core.config import PROJECT_ROOT, Settings, get_settings
from src.core.errors import AppError
from src.core.logging import configure_logging, get_logger

__all__ = [
    "AppError",
    "PROJECT_ROOT",
    "Settings",
    "configure_logging",
    "get_logger",
    "get_settings",
]
