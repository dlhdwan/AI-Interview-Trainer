"""Trích văn bản từ CV dạng PDF hoàn toàn trong bộ nhớ.

Giới hạn trung thực: Python không xóa được bytes khỏi RAM. Module chỉ bảo đảm không ghi đĩa
(không file tạm) và không giữ tham chiếu tới `data` sau khi hàm trả về (không lưu vào biến
module hay thuộc tính).
"""

import pymupdf

from src.core.errors import CvNoTextLayerError, InputValidationError
from src.intake.validators import check_cv_upload, normalize_text


def _page_text(page: pymupdf.Page) -> str:
    """Văn bản một trang; không cắt theo khung trang để CV có dòng dài tràn lề vẫn đủ chữ.

    Chữ nằm ngoài trang (nếu có) vẫn đi qua bộ ẩn PII và được bọc `<cv>` khi gửi LLM.
    """
    return str(page.get_text("text", clip=pymupdf.INFINITE_RECT()))


def _read_pages(data: bytes, *, max_pages: int) -> list[str]:
    """Mở PDF từ bytes và trả văn bản từng trang; map mọi lỗi mở/đọc thành lỗi nghiệp vụ."""
    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass:
                encrypted = True
                page_count = 0
                pages: list[str] = []
            else:
                encrypted = False
                page_count = doc.page_count
                pages = [_page_text(page) for page in doc] if 0 < page_count <= max_pages else []
    except Exception:  # PyMuPDF ném nhiều kiểu lỗi, quy hết về cv_unreadable
        raise InputValidationError(
            "Không đọc được file CV (PDF hỏng).", code="cv_unreadable"
        ) from None

    if encrypted:
        raise InputValidationError(
            "CV đặt mật khẩu, vui lòng gỡ mật khẩu rồi tải lại.", code="cv_encrypted"
        )
    if page_count == 0:
        raise InputValidationError("Không đọc được file CV (PDF hỏng).", code="cv_unreadable")
    if page_count > max_pages:
        raise InputValidationError(
            f"CV quá nhiều trang: tối đa {max_pages} trang.", code="cv_too_many_pages"
        )
    return pages


def _truncate_at_whitespace(text: str, max_chars: int) -> str:
    """Cắt còn ≤ `max_chars` tại khoảng trắng gần nhất để không cắt đôi email/SĐT."""
    if len(text) <= max_chars:
        return text
    if text[max_chars].isspace():
        return text[:max_chars].rstrip()
    head = text[:max_chars]
    cut = max((head.rfind(ch) for ch in " \n\t"), default=-1)
    return (head[:cut] if cut > 0 else head).rstrip()


def extract_cv_text(
    data: bytes,
    *,
    max_bytes: int,
    max_pages: int,
    max_chars: int,
    min_text_chars: int,
) -> str:
    """Trích văn bản (đã chuẩn hóa, đã cắt) từ bytes PDF.

    Raise `InputValidationError` (mã `cv_invalid`, `cv_encrypted`, `cv_too_many_pages`,
    `cv_unreadable`) hoặc `CvNoTextLayerError` khi PDF scan hoặc gần như không có chữ.
    """
    check_cv_upload(data, max_bytes=max_bytes)
    pages = _read_pages(data, max_pages=max_pages)
    text = normalize_text("\n\n".join(pages))
    if sum(1 for char in text if not char.isspace()) < min_text_chars:
        raise CvNoTextLayerError(
            "CV không có lớp văn bản (có thể là bản scan). "
            "Vui lòng nhập tay phần Skills và Project Pitch."
        )
    return _truncate_at_whitespace(text, max_chars)
