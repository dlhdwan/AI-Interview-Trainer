"""Đọc văn bản CV dạng LaTeX (.tex) trong bộ nhớ và chuyển sang chữ thường bằng `pylatexenc`.

Giới hạn: chỉ đọc đúng một file. Lệnh `\\input` / `\\include` (file con) không được hỗ trợ,
nội dung file con sẽ không có trong CV. Không biên dịch LaTeX, không chạy macro nào.
Không log nội dung CV.
"""

import re
from typing import Final

from pylatexenc.latex2text import LatexNodes2Text

from src.core.errors import CvInputError

_BEGIN_DOC: Final = r"\begin{document}"
_END_DOC: Final = r"\end{document}"
_DOC_MARKERS: Final = (r"\documentclass", _BEGIN_DOC)
# Dấu `%` chưa bị escape (số dấu `\` liền trước là chẵn) mở đầu một chú thích tới hết dòng.
_COMMENT_RE: Final = re.compile(r"(?<!\\)((?:\\\\)*)%[^\n]*")
# pylatexenc chạy bằng Python thuần nên chặn cỡ đầu vào: LaTeX nhiều ký hiệu hơn chữ nhìn thấy.
_RAW_FACTOR: Final = 4
# `\href{url}{chữ}`: pylatexenc 2.11 lỗi (IndexError) khi đổi macro này, nên bỏ phần `\href{url}`
# và chỉ giữ `{chữ}`; địa chỉ liên kết không cần cho phỏng vấn.
_HREF_RE: Final = re.compile(r"\\href\s*\{[^{}]*\}\s*\{")


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CvInputError(
            "Không đọc được file CV: file .tex phải lưu bằng mã hóa UTF-8. "
            "Hãy lưu lại bằng UTF-8 (hoặc xuất ra PDF) rồi gửi lại.",
            code="cv_unreadable",
        ) from None


def _document_body(source: str) -> str:
    """Phần giữa `\\begin{document}` và `\\end{document}`; thiếu thì lấy nguyên file."""
    start = source.find(_BEGIN_DOC)
    if start < 0:
        return source
    body = source[start + len(_BEGIN_DOC) :]
    end = body.find(_END_DOC)
    return body if end < 0 else body[:end]


def read_tex_text(data: bytes, *, max_chars: int) -> str:
    """Văn bản thô của file `.tex` (bỏ chú thích, bỏ phần preamble, đã chuyển sang chữ).

    Raise `CvInputError` (`cv_unreadable`, `cv_unsupported_format`) khi không phải LaTeX hợp lệ.
    """
    source = _COMMENT_RE.sub(lambda match: match.group(1), _decode(data))
    if not any(marker in source for marker in _DOC_MARKERS):
        raise CvInputError(
            "File không giống LaTeX: thiếu \\documentclass hoặc \\begin{document}. "
            "Hãy gửi PDF có lớp chữ, Word .docx hoặc LaTeX .tex hoàn chỉnh.",
            code="cv_unsupported_format",
        )
    body = _HREF_RE.sub("{", _document_body(source)[: max_chars * _RAW_FACTOR])
    try:
        return LatexNodes2Text().latex_to_text(body)
    except Exception:  # pylatexenc có thể ném nhiều kiểu lỗi, quy hết về cv_unreadable
        raise CvInputError(
            "Không đọc được file LaTeX. Hãy kiểm tra file (lệnh \\input file con không được "
            "hỗ trợ) hoặc xuất ra PDF rồi gửi lại.",
            code="cv_unreadable",
        ) from None
