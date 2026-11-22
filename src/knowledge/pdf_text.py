"""Trích văn bản từ PDF có lớp văn bản (PyMuPDF) thành markdown từng trang.

Đầu ra có cùng định dạng với markdown OCR: dòng 1 là header, heading `##`/`###`, câu hỏi
`### Q?:`, marker `<!-- tiếp theo -->` khi trang mở đầu giữa đoạn. Không log nội dung PDF.
"""

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import pymupdf

from src.core.errors import BankValidationError
from src.knowledge.notes_markdown import TEXT_LAYER_IMAGE
from src.knowledge.sources import NoteSource

_SECTION_LABELS: Final = (
    "Interview Anchor",
    "Core Pipeline",
    "Interview Questions and Answers",
    "Interview Cheatsheet",
)
_HEADING_SIZE_RATIO: Final = 1.3
_SUBSECTION_SIZE_RATIO: Final = 1.05
_CELL_GAP_PT: Final = 15.0  # khoảng trống ngang tối thiểu để tách ô bảng
_ROW_TOLERANCE_PT: Final = 3.0
_PARAGRAPH_GAP_RATIO: Final = 1.75  # khoảng cách dòng tối đa (theo cỡ chữ) để nối dòng bị ngắt
_HEADER_ZONE_PT: Final = 50.0  # vùng đầu trang chứa tiêu đề chạy
_FOOTER_ZONE_RATIO: Final = 0.9  # vùng cuối trang chứa số trang
_MONO_CHAR_WIDTH_RATIO: Final = 0.525
_BOLD_HEADING_MAX_CHARS: Final = 100

_NUMBER_ONLY_RE: Final = re.compile(r"^(?:[A-Z]\.)?\d+(?:\.\d+)*\.?$")
_PAGE_NUMBER_RE: Final = re.compile(r"^(?:\d{1,4}|[ivxlcdm]{1,7})$")
_RIGHTS_RE: Final = re.compile(r"^all rights reserved\.?$", re.IGNORECASE)
_DOT_LEADER_RE: Final = re.compile(r"(?:\s*\.){4,}\s*")
_NUMBER_PREFIX_RE: Final = re.compile(r"^\d+(?:\.\d+)*\s+")
_SUBSECTION_RE: Final = re.compile(r"^\d+(?:\.\d+)+\s+\S")
_CHAPTER_WORD_RE: Final = re.compile(r"^(?P<word>Chapter|Appendix)\s+(?P<id>\w+)$", re.IGNORECASE)
_QUESTION_RE: Final = re.compile(r"^Q\s*[:.]\s*(?P<text>.*)$")
_ANSWER_RE: Final = re.compile(r"^A\s*:\s*(?P<text>.*)$")
_BULLET_RE: Final = re.compile(r"^[•●▪◦▸‣∙]\s*")


@dataclass
class _Span:
    text: str
    x0: float
    x1: float
    y0: float
    y1: float
    size: float
    bold: bool
    mono: bool


@dataclass
class _Row:
    """Một hàng chữ trên trang (các span cùng đường cơ sở)."""

    spans: list[_Span] = field(default_factory=list)

    @property
    def y0(self) -> float:
        return min(span.y0 for span in self.spans)

    @property
    def y1(self) -> float:
        return max(span.y1 for span in self.spans)

    @property
    def x0(self) -> float:
        return self.visible[0].x0 if self.visible else self.spans[0].x0

    @property
    def visible(self) -> list[_Span]:
        return [span for span in self.spans if span.text.strip()]

    @property
    def size(self) -> float:
        counts: Counter[float] = Counter()
        for span in self.visible:
            counts[round(span.size, 1)] += len(span.text.strip())
        return counts.most_common(1)[0][0] if counts else 0.0

    @property
    def bold(self) -> bool:
        return bool(self.visible) and self.visible[0].bold

    @property
    def all_bold(self) -> bool:
        return bool(self.visible) and all(span.bold for span in self.visible)

    @property
    def mono(self) -> bool:
        return bool(self.visible) and all(span.mono for span in self.visible)

    @property
    def cells(self) -> list[tuple[str, float]]:
        """Các ô (văn bản, x0) của hàng, tách theo khoảng trống ngang lớn."""
        cells: list[tuple[str, float]] = []
        current = ""
        current_x0 = 0.0
        prev_x1: float | None = None
        for span in sorted(self.spans, key=lambda s: s.x0):
            if not span.text.strip():
                if current and not current.endswith(" "):
                    current += " "
                prev_x1 = span.x1
                continue
            gap = 0.0 if prev_x1 is None else span.x0 - prev_x1
            plain = _normalize_cell(current)
            if prev_x1 is not None and gap > _CELL_GAP_PT and not _NUMBER_ONLY_RE.match(plain):
                cells.append((plain, current_x0))
                current = ""
            if not current:
                current_x0 = span.x0
            elif gap > 0.8 and not current.endswith(" ") and not span.text.startswith(" "):
                current += " "
            current += span.text
            prev_x1 = span.x1
        if current.strip():
            cells.append((_normalize_cell(current), current_x0))
        return [(text, x0) for text, x0 in cells if text]

    @property
    def text(self) -> str:
        return " ".join(text for text, _ in self.cells)


@dataclass
class _Item:
    """Một khối đầu ra của trang."""

    kind: str  # h2, h3, q, a, bullet, text, table, code
    lines: list[str]
    last_y0: float = 0.0
    size: float = 0.0


def _normalize_cell(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("­", "")
    text = _DOT_LEADER_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


# --------------------------------------------------------------------------------------
# Dựng hàng chữ
# --------------------------------------------------------------------------------------


def _page_rows(page: pymupdf.Page) -> list[_Row]:
    """Gom các span của trang thành hàng chữ theo thứ tự đọc từ trên xuống."""
    spans: list[_Span] = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            for raw in line["spans"]:
                x0, y0, x1, y1 = raw["bbox"]
                spans.append(
                    _Span(
                        text=raw["text"],
                        x0=x0,
                        x1=x1,
                        y0=y0,
                        y1=y1,
                        size=float(raw["size"]),
                        bold=bool(raw["flags"] & 16),
                        mono="mono" in str(raw["font"]).lower(),
                    )
                )
    spans.sort(key=lambda s: (s.y0, s.x0))
    rows: list[_Row] = []
    anchors: list[float] = []
    for span in spans:
        if rows and abs(span.y0 - anchors[-1]) <= _ROW_TOLERANCE_PT:
            rows[-1].spans.append(span)
        else:
            rows.append(_Row(spans=[span]))
            anchors.append(span.y0)
    return [row for row in rows if row.visible]


def _body_size(all_rows: list[list[_Row]]) -> float:
    """Cỡ chữ thân: cỡ chữ phổ biến nhất theo số ký tự trên toàn tài liệu."""
    counts: Counter[float] = Counter()
    for rows in all_rows:
        for row in rows:
            for span in row.visible:
                counts[round(span.size, 1)] += len(span.text.strip())
    if not counts:
        return 0.0
    return counts.most_common(1)[0][0]


def _repeated_texts(all_rows: list[list[_Row]]) -> set[str]:
    """Các dòng xuất hiện trên >= 50% số trang (tiêu đề/chân trang chạy lặp)."""
    page_count = len(all_rows)
    if page_count < 3:
        return set()
    threshold = max(2, math.ceil(page_count * 0.5))
    seen: Counter[str] = Counter()
    for rows in all_rows:
        for text in {row.text for row in rows if row.text}:
            seen[text] += 1
    return {text for text, count in seen.items() if count >= threshold}


def _is_noise_row(row: _Row, page_height: float, body: float, repeated: set[str]) -> bool:
    """Dòng cần bỏ: tiêu đề/chân trang chạy, số trang, bản quyền lặp."""
    text = row.text
    if not text or text in repeated or _RIGHTS_RE.match(text):
        return True
    in_header_zone = row.y0 < _HEADER_ZONE_PT and row.size <= body * 1.05
    if in_header_zone:
        return True
    in_footer_zone = row.y0 > page_height * _FOOTER_ZONE_RATIO
    return in_footer_zone and _PAGE_NUMBER_RE.match(text) is not None


# --------------------------------------------------------------------------------------
# Chuyển hàng chữ thành khối markdown
# --------------------------------------------------------------------------------------


def _heading_text(text: str) -> str | None:
    """Nếu `text` là nhãn mục chuẩn (có thể kèm số mục) thì trả nhãn; ngược lại None."""
    label = _NUMBER_PREFIX_RE.sub("", text).strip()
    for known in _SECTION_LABELS:
        if label.lower() == known.lower():
            return known
    return None


def _code_item(rows: list[_Row]) -> _Item:
    """Khối code từ các hàng chữ monospace, giữ thụt lề theo vị trí ngang."""
    base = min(row.x0 for row in rows)
    lines: list[str] = ["```"]
    for row in rows:
        char_width = max(row.size * _MONO_CHAR_WIDTH_RATIO, 1.0)
        line = ""
        for span in sorted(row.spans, key=lambda s: s.x0):
            column = round((span.x0 - base) / char_width)
            line = line.ljust(column) + span.text
        lines.append(line.rstrip())
    lines.append("```")
    return _Item(kind="code", lines=lines, last_y0=rows[-1].y0, size=rows[-1].size)


def _classify(row: _Row, body: float) -> tuple[str, str]:
    """Phân loại một hàng chữ (không phải code, không phải bảng): trả về (kind, text)."""
    text = row.text
    label = _heading_text(text)
    if label is not None:
        return "h2", label
    if row.size >= body * _HEADING_SIZE_RATIO - 0.05:
        return "h2", text
    if row.bold and row.size >= body * _SUBSECTION_SIZE_RATIO and _SUBSECTION_RE.match(text):
        return "h3", text
    question = _QUESTION_RE.match(text)
    if question:
        return "q", question.group("text").strip()
    answer = _ANSWER_RE.match(text)
    if answer:
        return "a", f"A: {answer.group('text').strip()}".rstrip()
    if _BULLET_RE.match(text):
        return "bullet", f"- {_BULLET_RE.sub('', text).strip()}"
    return "text", text


def _table_item(row: _Row, previous: _Item | None) -> _Item:
    cells = [text for text, _ in row.cells]
    line = "| " + " | ".join(cells) + " |"
    lines = [line]
    if previous is None or previous.kind != "table":
        lines.append("| " + " | ".join("---" for _ in cells) + " |")
    return _Item(kind="table", lines=lines, last_y0=row.y0, size=row.size)


def _append_to_table_cell(previous: _Item, row: _Row, cell_x0s: list[float]) -> bool:
    """Gắn hàng một ô vào ô tương ứng của hàng bảng trước (ô nhiều dòng). True nếu gắn được."""
    text, x0 = row.cells[0]
    index = min(range(len(cell_x0s)), key=lambda i: abs(cell_x0s[i] - x0))
    if abs(cell_x0s[index] - x0) > 6.0:
        return False
    cells = [part.strip() for part in previous.lines[0].strip().strip("|").split("|")]
    if index >= len(cells):
        return False
    cells[index] = f"{cells[index]} {text}".strip()
    previous.lines[0] = "| " + " | ".join(cells) + " |"  # dòng dữ liệu, không phải dòng '---'
    previous.last_y0 = row.y0
    return True


def _page_items(rows: list[_Row], body: float) -> list[_Item]:
    """Chuyển các hàng chữ của một trang thành danh sách khối."""
    items: list[_Item] = []
    table_cell_x0s: list[float] = []
    pending_chapter: str | None = None
    index = 0
    while index < len(rows):
        row = rows[index]
        previous = items[-1] if items else None

        if row.mono:
            block = [row]
            while index + 1 < len(rows) and rows[index + 1].mono:
                index += 1
                block.append(rows[index])
            items.append(_code_item(block))
            index += 1
            continue

        cells = row.cells
        if len(cells) >= 2:
            items.append(_table_item(row, previous))
            table_cell_x0s = [x0 for _, x0 in cells]
            index += 1
            continue

        if (
            previous is not None
            and previous.kind == "table"
            and row.y0 - previous.last_y0 <= row.size * _PARAGRAPH_GAP_RATIO
            and _append_to_table_cell(previous, row, table_cell_x0s)
        ):
            index += 1
            continue

        kind, text = _classify(row, body)
        chapter_match = _CHAPTER_WORD_RE.match(text) if kind == "h2" else None
        if chapter_match:
            word, ident = chapter_match.group("word"), chapter_match.group("id")
            pending_chapter = f"{ident}. " if word.lower() == "chapter" else f"Appendix {ident}. "
            index += 1
            continue
        if kind == "h2" and pending_chapter is not None:
            text = f"{pending_chapter}{text}"
            pending_chapter = None

        close_to_previous = (
            previous is not None and row.y0 - previous.last_y0 <= row.size * _PARAGRAPH_GAP_RATIO
        )
        if kind == "h2" and previous is not None and previous.kind == "h2":
            if previous.lines[-1] == f"## {text}":
                index += 1
                continue  # nhãn mục lặp ngay sau tiêu đề cùng tên
            if close_to_previous and previous.size == row.size:
                previous.lines[-1] = f"{previous.lines[-1]} {text}"  # tiêu đề dài bị xuống dòng
                previous.last_y0 = row.y0
                index += 1
                continue
        if (
            kind == "text"
            and row.all_bold
            and len(text) <= _BOLD_HEADING_MAX_CHARS
            and not (close_to_previous and previous is not None and previous.kind == "q")
        ):
            kind = (
                "h3"  # dòng in đậm hoàn toàn là tiêu đề nhỏ (ví dụ "Example interview questions")
            )
        mergeable = (
            kind == "text"
            and previous is not None
            and previous.kind in {"text", "q", "a", "bullet"}
            and close_to_previous
        )
        if mergeable and previous is not None:
            previous.lines[-1] = f"{previous.lines[-1]} {text}"
            previous.last_y0 = row.y0
        else:
            prefix = {"h2": "## ", "h3": "### ", "q": "### Q?: "}.get(kind, "")
            items.append(_Item(kind=kind, lines=[f"{prefix}{text}"], last_y0=row.y0, size=row.size))
        index += 1

    if pending_chapter is not None:
        items.append(_Item(kind="h2", lines=[f"## {pending_chapter.strip()}"]))
    return items


def _render_page(items: list[_Item], source: NoteSource, page_number: int) -> str:
    """Ghép các khối thành nội dung `page_XX.md`."""
    header = (
        f"<!-- source_pdf: {source.pdf_name} | source_image: {TEXT_LAYER_IMAGE} "
        f"| page: {page_number} -->"
    )
    lines = [header]
    if page_number > 1 and items and items[0].kind not in {"h2", "h3", "q"}:
        lines.append("<!-- tiếp theo -->")
    previous: _Item | None = None
    for item in items:
        glued = previous is not None and (
            (previous.kind == "q" and item.kind == "a")
            or (previous.kind == "table" and item.kind == "table")
        )
        if previous is not None and not glued:
            lines.append("")
        lines.extend(item.lines)
        previous = item
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------
# API công khai
# --------------------------------------------------------------------------------------


def extract_text_layer_pages(pdf_path: Path, source: NoteSource) -> list[str]:
    """Trích nội dung từng trang của PDF có lớp văn bản thành chuỗi markdown `page_XX.md`."""
    try:
        with pymupdf.open(pdf_path) as doc:
            if doc.page_count != source.page_count:
                raise BankValidationError(
                    f"PDF '{source.pdf_name}' có {doc.page_count} trang, registry khai báo "
                    f"{source.page_count} trang."
                )
            all_rows = [_page_rows(page) for page in doc]
            heights = [float(page.rect.height) for page in doc]
    except (RuntimeError, ValueError) as exc:  # pymupdf báo PDF hỏng bằng RuntimeError
        raise BankValidationError(f"Không đọc được PDF '{source.pdf_name}' (file hỏng).") from exc

    body = _body_size(all_rows)
    repeated = _repeated_texts(all_rows)
    removed_repeated: set[str] = set()
    pages: list[str] = []
    for page_index, rows in enumerate(all_rows):
        kept: list[_Row] = []
        for row in rows:
            if _is_noise_row(row, heights[page_index], body, repeated):
                if row.text in repeated:
                    removed_repeated.add(row.text)
                continue
            kept.append(row)
        pages.append(_render_page(_page_items(kept, body), source, page_index + 1))

    footer_note = " | ".join(sorted(removed_repeated)) or None
    if footer_note and pages:
        pages[0] = pages[0].rstrip("\n") + f"\n\n<!-- footer: {footer_note} -->\n"
    return pages


def write_pages(pages: list[str], out_dir: Path, *, force: bool) -> list[Path]:
    """Ghi các trang ra `page_XX.md`; không ghi đè file có sẵn trừ khi `force=True`."""
    paths = [out_dir / f"page_{number:02d}.md" for number in range(1, len(pages) + 1)]
    if not force:
        existing = [path.name for path in paths if path.exists()]
        if existing:
            raise FileExistsError(f"File đã tồn tại, dùng --force để ghi đè: {', '.join(existing)}")
    out_dir.mkdir(parents=True, exist_ok=True)
    for path, content in zip(paths, pages, strict=True):
        path.write_text(content, encoding="utf-8", newline="\n")
    return paths
