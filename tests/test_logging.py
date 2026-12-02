"""Unit tests cho module ghi log JSON sạch `src.core.logging`."""

import io
import json
import logging

from src.core.logging import configure_logging, get_logger


def test_logging_outputs_valid_json_with_allowed_fields() -> None:
    """Xuất log JSON hợp lệ chứa severity và các trường kỹ thuật được phép."""
    buffer = io.StringIO()
    configure_logging(level="INFO", stream=buffer)
    try:
        logger = get_logger("tests.logging.allowed")
        logger.info(
            "Hoàn tất lời gọi LLM",
            extra={
                "session_id": "sess-123",
                "event": "llm_call_completed",
                "latency_ms": 420,
                "input_tokens": 150,
            },
        )
    finally:
        logging.getLogger().handlers.clear()

    payload = json.loads(buffer.getvalue().strip())
    assert payload["severity"] == "INFO"
    assert payload["logger"] == "tests.logging.allowed"
    assert payload["message"] == "Hoàn tất lời gọi LLM"
    assert payload["session_id"] == "sess-123"
    assert payload["event"] == "llm_call_completed"
    assert payload["latency_ms"] == 420
    assert payload["input_tokens"] == 150
    assert "timestamp" in payload


def test_logging_strips_sensitive_extra_fields() -> None:
    """Loại bỏ hoàn toàn các trường chứa JD, CV, transcript, rubric hoặc token."""
    buffer = io.StringIO()
    configure_logging(level="INFO", stream=buffer)
    try:
        logger = get_logger("tests.logging.sensitive")
        logger.warning(
            "Thử ghi log có dữ liệu nhạy cảm",
            extra={
                "session_id": "sess-456",
                "jd": "Tuyển AI Engineer Intern",
                "cv": "Nguyễn Văn A - BKHN",
                "transcript": "Em dùng LoRA để fine-tune",
                "rubric": {"must_have_keys": ["k1"]},
                "answer": "Câu trả lời thô",
                "token": "secret-session-token",
            },
        )
    finally:
        logging.getLogger().handlers.clear()

    payload = json.loads(buffer.getvalue().strip())
    assert payload["session_id"] == "sess-456"
    for forbidden in ("jd", "cv", "transcript", "rubric", "answer", "token"):
        assert forbidden not in payload


def test_configure_logging_debug_clamps_third_party_loggers_to_warning() -> None:
    """Khi LOG_LEVEL=DEBUG, các logger SDK bên thứ ba vẫn bị giữ tối thiểu mức WARNING."""
    third_party = ("groq", "httpx", "httpcore", "google_genai")
    tracked = (*third_party, "groq._base_client")
    root_logger = logging.getLogger()
    saved_root_level = root_logger.level
    saved_levels = {name: logging.getLogger(name).level for name in tracked}

    for name in tracked:
        logging.getLogger(name).setLevel(logging.NOTSET)

    buffer = io.StringIO()
    configure_logging(level="DEBUG", stream=buffer)
    try:
        assert root_logger.getEffectiveLevel() == logging.DEBUG
        for name in third_party:
            assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING

        groq_child = logging.getLogger("groq._base_client")
        assert groq_child.getEffectiveLevel() >= logging.WARNING
        groq_child.debug("Request options: CANARY_AUDIO_BYTES_RAW")
        assert "CANARY_AUDIO_BYTES_RAW" not in buffer.getvalue()
    finally:
        root_logger.handlers.clear()
        root_logger.setLevel(saved_root_level)
        for name, level in saved_levels.items():
            logging.getLogger(name).setLevel(level)
