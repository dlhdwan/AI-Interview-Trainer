"""Định nghĩa hệ thống exception nghiệp vụ cho AI Interview Trainer."""


class AppError(Exception):
    """Lỗi gốc của ứng dụng với mã lỗi chuẩn hóa và mã trạng thái HTTP."""

    default_code: str = "internal_error"
    default_http_status: int = 500

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        http_status: int | None = None,
    ) -> None:
        self.code = code or self.default_code
        self.message = message
        self.http_status = http_status if http_status is not None else self.default_http_status
        super().__init__(message)


class ConfigurationError(AppError):
    """Lỗi cấu hình thiếu hoặc không hợp lệ."""

    default_code = "configuration_error"
    default_http_status = 500


class InputValidationError(AppError):
    """Lỗi dữ liệu đầu vào từ ứng viên không hợp lệ."""

    default_code = "input_validation_error"
    default_http_status = 400


class CvInputError(InputValidationError):
    """CV không dùng được (sai định dạng, hỏng, rỗng, không có dự án...). Ứng viên gửi lại được.

    Mỗi ca có một `code` riêng; thông điệp tiếng Việt hướng dẫn cách sửa, không trích nội dung CV.
    """

    default_code = "cv_unreadable"
    default_http_status = 422


class CvNoTextLayerError(CvInputError):
    """PDF CV không có lớp văn bản (thường là bản scan), không trích được nội dung."""

    default_code = "cv_no_text_layer"
    default_http_status = 422


class SessionNotFoundError(AppError):
    """Không tìm thấy phiên phỏng vấn hoặc phiên đã hết hạn."""

    default_code = "session_not_found"
    default_http_status = 404


class SessionConflictError(AppError):
    """Trạng thái phiên hiện tại không cho phép thực hiện thao tác này."""

    default_code = "session_conflict"
    default_http_status = 409


class InterviewFlowError(SessionConflictError):
    """Gọi luật phỏng vấn sai thứ tự hoặc với state không hợp lệ."""

    default_code = "interview_flow_error"
    default_http_status = 409


class RateLimitExceededError(AppError):
    """Vượt quá giới hạn số lượt yêu cầu cho phép."""

    default_code = "rate_limit_exceeded"
    default_http_status = 429


class WaitingRoomFullError(AppError):
    """Hệ thống đang đạt ngưỡng phiên hoạt động đồng thời."""

    default_code = "waiting_room_full"
    default_http_status = 503


class ServiceUnavailableError(AppError):
    """Dịch vụ tạm thời ngừng nhận phiên mới hoặc đang bảo trì."""

    default_code = "service_unavailable"
    default_http_status = 503


class RubricIsolationError(AppError):
    """Phát hiện vi phạm ranh giới cô lập rubric giữa Agent 1 và Agent 2."""

    default_code = "rubric_isolation_error"
    default_http_status = 500


class ExternalProviderError(AppError):
    """Lỗi giao tiếp với nhà cung cấp LLM, STT hoặc Embedding bên ngoài."""

    default_code = "external_provider_error"
    default_http_status = 502
    # Mã HTTP nhà cung cấp trả về (vd 503), chỉ để ghi log; khác `http_status` trả cho client.
    provider_status: int | None = None


class LLMOutputError(ExternalProviderError):
    """LLM trả đầu ra không khớp schema sau khi đã thử lại."""

    default_code = "llm_invalid_output"
    default_http_status = 502


class StorageError(AppError):
    """Không truy cập được kho lưu trữ (PostgreSQL). Thông báo chung, không kèm SQL hay tham số."""

    default_code = "storage_unavailable"
    default_http_status = 503


class BankValidationError(AppError):
    """Kho câu hỏi hoặc markdown nguồn không hợp lệ."""

    default_code = "bank_validation_error"
    default_http_status = 500


class IndexIntegrityError(AppError):
    """Index RAG thiếu file, sai hash hoặc sai định dạng."""

    default_code = "index_integrity_error"
    default_http_status = 500


class IndexMismatchError(ConfigurationError):
    """Index RAG được dựng bằng embedding hoặc tokenizer khác với cấu hình hiện tại."""

    default_code = "index_mismatch"
    default_http_status = 500


class SessionUnauthorizedError(AppError):
    """Thiếu hoặc sai thông tin xác thực phiên (cookie), phiên không tồn tại hoặc đã hết hạn.

    Mọi trường hợp dùng chung một thông báo để không lộ phiên nào đang tồn tại.
    """

    default_code = "session_unauthorized"
    default_http_status = 401


class OriginForbiddenError(AppError):
    """Yêu cầu thay đổi dữ liệu thiếu hoặc sai header Origin."""

    default_code = "origin_forbidden"
    default_http_status = 403


class PayloadTooLargeError(AppError):
    """Nội dung yêu cầu vượt giới hạn kích thước cho phép."""

    default_code = "payload_too_large"
    default_http_status = 413
