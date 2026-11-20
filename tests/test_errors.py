"""Unit tests cho hệ thống exception nghiệp vụ `src.core.errors`."""

from src.core.errors import (
    AppError,
    ConfigurationError,
    ExternalProviderError,
    InputValidationError,
    RateLimitExceededError,
    RubricIsolationError,
    ServiceUnavailableError,
    SessionConflictError,
    SessionNotFoundError,
    WaitingRoomFullError,
)


def test_app_error_exposes_default_metadata_and_str() -> None:
    """AppError lưu code, http_status, message và trả về message qua str()."""
    err = AppError("Đã xảy ra lỗi nội bộ")

    assert err.code == "internal_error"
    assert err.http_status == 500
    assert err.message == "Đã xảy ra lỗi nội bộ"
    assert str(err) == "Đã xảy ra lỗi nội bộ"


def test_app_error_allows_custom_code_and_status() -> None:
    """Cho phép ghi đè code và http_status khi khởi tạo lỗi."""
    err = InputValidationError(
        "JD quá ngắn",
        code="jd_too_short",
        http_status=422,
    )

    assert isinstance(err, AppError)
    assert err.code == "jd_too_short"
    assert err.http_status == 422
    assert err.message == "JD quá ngắn"


def test_domain_errors_have_expected_http_statuses() -> None:
    """Mỗi lớp lỗi con mang đúng mã trạng thái HTTP và mã lỗi mặc định."""
    cases = [
        (ConfigurationError("thiếu config"), "configuration_error", 500),
        (InputValidationError("sai input"), "input_validation_error", 400),
        (SessionNotFoundError("không thấy phiên"), "session_not_found", 404),
        (SessionConflictError("xung đột trạng thái"), "session_conflict", 409),
        (RateLimitExceededError("quá lượt"), "rate_limit_exceeded", 429),
        (WaitingRoomFullError("phòng chờ đầy"), "waiting_room_full", 503),
        (ServiceUnavailableError("bảo trì"), "service_unavailable", 503),
        (RubricIsolationError("lộ rubric"), "rubric_isolation_error", 500),
        (ExternalProviderError("lỗi provider"), "external_provider_error", 502),
    ]

    for err, expected_code, expected_status in cases:
        assert isinstance(err, AppError)
        assert err.code == expected_code
        assert err.http_status == expected_status
        assert str(err) == err.message
