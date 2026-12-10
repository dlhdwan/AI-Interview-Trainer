"""Đọc văn bản CV dạng DOCX hoàn toàn trong bộ nhớ (BytesIO, không file tạm).

DOCX là file zip nên phải chặn zip bomb trước khi giao cho `python-docx`: kiểm tổng dung lượng
giải nén và số entry theo thông tin khai trong thư mục zip. `zipfile` không đọc quá `file_size`
đã khai của từng entry nên giới hạn này là cận trên thật của lượng dữ liệu được giải nén.
Không log nội dung CV.
"""

import io
import zipfile
from collections.abc import Iterator
from typing import Final

from docx import Document
from docx.document import Document as DocumentObject
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph

from src.core.errors import CvInputError

_MAIN_PART: Final = "word/document.xml"
_MAX_TABLE_DEPTH: Final = 3
_CELL_SEPARATOR: Final = " | "
# Bộ thu chữ dừng khi vượt `max_chars` nhân hệ số này (còn dư cho khoảng trắng bị dọn sau).
_COLLECT_FACTOR: Final = 2
# Trần số hàng + ô bảng được duyệt. Hàng/ô rỗng không sinh chữ nên trần ký tự không chặn được
# file có hàng trăm nghìn hàng rỗng; CV thật chỉ vài trăm ô.
_MAX_TABLE_UNITS: Final = 5_000


class _Budget:
    """Đếm số hàng và ô bảng đã duyệt trong một lần đọc."""

    def __init__(self, limit: int) -> None:
        self.left = limit

    def take(self) -> bool:
        """Trừ một đơn vị; trả False khi đã hết hạn mức (dừng duyệt bảng)."""
        self.left -= 1
        return self.left >= 0


def _unreadable() -> CvInputError:
    return CvInputError(
        "Không đọc được file CV (file Word hỏng hoặc quá lớn khi giải nén). "
        "Hãy lưu lại thành .docx hoặc xuất ra PDF rồi gửi lại.",
        code="cv_unreadable",
    )


def check_docx_archive(data: bytes, *, max_unpacked_bytes: int, max_entries: int) -> None:
    """Kiểm file zip có phải DOCX và không phải zip bomb; không giải nén dữ liệu nào."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError, NotImplementedError):
        raise _unreadable() from None

    if len(infos) > max_entries or sum(info.file_size for info in infos) > max_unpacked_bytes:
        raise _unreadable()
    if any(info.flag_bits & 0x1 for info in infos):  # entry bị mã hóa
        raise _unreadable()
    if _MAIN_PART not in {info.filename for info in infos}:
        raise CvInputError(
            "File zip này không phải tài liệu Word. "
            "Hãy gửi PDF có lớp chữ, Word .docx hoặc LaTeX .tex.",
            code="cv_unsupported_format",
        )


def _table_lines(table: Table, depth: int, budget: _Budget) -> Iterator[str]:
    """Mỗi hàng bảng thành một dòng, các ô nối bằng ` | `; ô lặp chữ liền nhau chỉ giữ một lần.

    Duyệt thẳng phần tử `w:tc` của từng hàng thay vì `row.cells`: `row.cells` bung ô gộp theo
    `w:gridSpan` (giá trị do file tự khai), một ô khai gridSpan cả triệu làm treo CPU.
    """
    for row in table.rows:
        if not budget.take():
            return
        cells: list[str] = []
        for tc in row._tr.tc_lst:  # noqa: SLF001 - python-docx không có API công khai cho w:tc
            if not budget.take():
                return
            parts = list(_block_lines(_Cell(tc, table), depth + 1, budget))
            text = " ".join(part for part in parts if part)
            if text and (not cells or cells[-1] != text):
                cells.append(text)
        if cells:
            yield _CELL_SEPARATOR.join(cells)


def _block_lines(container: DocumentObject | _Cell, depth: int, budget: _Budget) -> Iterator[str]:
    """Đoạn văn và bảng theo đúng thứ tự trong tài liệu (`iter_inner_content`)."""
    for block in container.iter_inner_content():
        if isinstance(block, Paragraph):
            yield block.text
        elif isinstance(block, Table) and depth < _MAX_TABLE_DEPTH:
            yield from _table_lines(block, depth, budget)


def read_docx_text(
    data: bytes, *, max_unpacked_bytes: int, max_entries: int, max_chars: int
) -> str:
    """Văn bản thô của DOCX (đoạn văn và chữ trong bảng, theo thứ tự tài liệu).

    Raise `CvInputError` (`cv_unreadable`, `cv_unsupported_format`) khi file không đọc được.
    """
    check_docx_archive(data, max_unpacked_bytes=max_unpacked_bytes, max_entries=max_entries)
    try:
        document = Document(io.BytesIO(data))
        lines: list[str] = []
        total = 0
        for line in _block_lines(document, 0, _Budget(_MAX_TABLE_UNITS)):
            lines.append(line)
            total += len(line) + 1
            if total > max_chars * _COLLECT_FACTOR:
                break
    except Exception:  # python-docx/lxml ném nhiều kiểu lỗi, quy hết về cv_unreadable
        raise _unreadable() from None
    return "\n".join(lines)
