"""Trích văn bản từ CV (PDF, DOCX, LaTeX) hoàn toàn trong bộ nhớ.

Định dạng nhận diện theo nội dung (magic bytes), không tin đuôi file hay content-type.
Giới hạn trung thực: Python không xóa được bytes khỏi RAM. Module chỉ bảo đảm không ghi đĩa
(không file tạm) và không giữ tham chiếu tới `data` sau khi hàm trả về (không lưu vào biến
module hay thuộc tính).
"""

from pathlib import PurePath
from typing import Final

import pymupdf

from src.core.errors import CvInputError, CvNoTextLayerError
from src.intake.cv_docx import read_docx_text
from src.intake.cv_tex import read_tex_text
from src.intake.validators import check_cv_upload, normalize_text

_PDF_MAGIC: Final = b"%PDF"
_ZIP_MAGIC: Final = b"PK\x03\x04"
_OLE_MAGIC: Final = bytes.fromhex("D0CF11E0A1B11AE1")  # .doc đời cũ hoặc file Word có mật khẩu
# Giá trị mặc định khớp `Settings`; nơi gọi thường truyền giá trị từ cấu hình.
DEFAULT_DOCX_MAX_UNPACKED_BYTES: Final = 20 * 1024 * 1024
DEFAULT_DOCX_MAX_ENTRIES: Final = 1000
_SUPPORTED_EXTENSIONS: Final = frozenset({".pdf", ".docx", ".tex"})
_UNSUPPORTED_MESSAGE: Final = (
    "Định dạng CV không được hỗ trợ. Hãy gửi PDF có lớp chữ, Word .docx hoặc LaTeX .tex."
)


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
        raise CvInputError(
            "Không đọc được file CV (PDF hỏng). Hãy xuất lại PDF rồi gửi lại.",
            code="cv_unreadable",
        ) from None

    if encrypted:
        raise CvInputError(
            "CV đặt mật khẩu, vui lòng gỡ mật khẩu rồi tải lại.", code="cv_encrypted"
        )
    if page_count == 0:
        raise CvInputError(
            "Không đọc được file CV (PDF hỏng). Hãy xuất lại PDF rồi gửi lại.",
            code="cv_unreadable",
        )
    if page_count > max_pages:
        raise CvInputError(
            f"CV quá nhiều trang: tối đa {max_pages} trang. Hãy rút gọn CV rồi gửi lại.",
            code="cv_too_many_pages",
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


def _non_space_chars(text: str) -> int:
    return sum(1 for char in text if not char.isspace())


def _suffix(filename: str | None) -> str:
    """Đuôi file viết thường (rỗng nếu không có tên); chỉ dùng chọn câu thông báo."""
    return PurePath(filename).suffix.lower() if filename else ""


def _unsupported(filename: str | None) -> CvInputError:
    """Lỗi định dạng; nếu đuôi file thuộc danh sách hỗ trợ thì nhắc nội dung không khớp đuôi.

    Tên file chỉ dùng để chọn câu thông báo, không được log và không được đưa vào thông báo.
    """
    suffix = _suffix(filename)
    if suffix in _SUPPORTED_EXTENSIONS:
        return CvInputError(
            f"Nội dung file không đúng định dạng {suffix}. "
            "Hãy xuất lại file hoặc gửi PDF có lớp chữ, Word .docx, LaTeX .tex.",
            code="cv_unsupported_format",
        )
    return CvInputError(_UNSUPPORTED_MESSAGE, code="cv_unsupported_format")


def _pdf_text(data: bytes, *, max_pages: int, min_text_chars: int) -> str:
    text = normalize_text("\n\n".join(_read_pages(data, max_pages=max_pages)))
    if _non_space_chars(text) < min_text_chars:
        raise CvNoTextLayerError(
            "CV không có lớp văn bản (có thể là bản scan). Hãy xuất lại CV thành PDF có chữ "
            "chọn được, hoặc gửi file Word .docx hoặc LaTeX .tex."
        )
    return text


def extract_cv_text(
    data: bytes,
    *,
    max_bytes: int,
    max_pages: int,
    max_chars: int,
    min_text_chars: int,
    filename: str | None = None,
    docx_max_unpacked_bytes: int = DEFAULT_DOCX_MAX_UNPACKED_BYTES,
    docx_max_entries: int = DEFAULT_DOCX_MAX_ENTRIES,
) -> str:
    """Trích văn bản (đã chuẩn hóa, đã cắt) từ bytes PDF, DOCX hoặc LaTeX.

    Nhận diện theo nội dung: `%PDF` là PDF; zip (`PK\\x03\\x04`) là DOCX; chữ ký OLE là `.doc`
    đời cũ; file chữ có đuôi .tex hoặc không đuôi thì đọc như LaTeX, đuôi khác thì từ chối.
    Raise `CvInputError` (mỗi ca một mã: `cv_empty`, `cv_too_large`, `cv_unsupported_format`,
    `cv_legacy_doc`, `cv_unreadable`, `cv_encrypted`, `cv_too_many_pages`) hoặc
    `CvNoTextLayerError` (PDF scan). `filename` chỉ để chọn câu thông báo.
    """
    check_cv_upload(data, max_bytes=max_bytes)
    if data.startswith(_PDF_MAGIC):
        text = _pdf_text(data, max_pages=max_pages, min_text_chars=min_text_chars)
        return _truncate_at_whitespace(text, max_chars)

    if data.startswith(_ZIP_MAGIC):
        raw = read_docx_text(
            data,
            max_unpacked_bytes=docx_max_unpacked_bytes,
            max_entries=docx_max_entries,
            max_chars=max_chars,
        )
    elif data.startswith(_OLE_MAGIC):
        raise CvInputError(
            "File Word .doc đời cũ (hoặc file Word đặt mật khẩu) không đọc được. "
            "Hãy lưu lại thành .docx (không mật khẩu) hoặc xuất ra PDF rồi gửi lại.",
            code="cv_legacy_doc",
        )
    elif b"\x00" in data or _suffix(filename) not in ("", ".tex"):
        # File nhị phân khác (ảnh, nén...) hoặc file chữ mang đuôi khác .tex (vd .txt).
        raise _unsupported(filename)
    else:
        raw = read_tex_text(data, max_chars=max_chars)

    text = normalize_text(raw)
    if _non_space_chars(text) < min_text_chars:
        raise CvInputError(
            "CV không có nội dung chữ để đọc (file trống hoặc quá ngắn). "
            "Hãy kiểm tra file rồi gửi lại.",
            code="cv_empty",
        )
    return _truncate_at_whitespace(text, max_chars)
