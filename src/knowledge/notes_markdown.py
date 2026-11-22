"""Đọc, kiểm tra và chia mẩu markdown của các nguồn ghi chú phỏng vấn.

Module làm việc trên dữ liệu công khai (ghi chú tổng hợp), không đụng tới rubric niêm phong.
Không log nội dung văn bản; báo cáo chỉ nêu tên nguồn, số trang và số dòng.
"""

import re
import unicodedata
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, Field

from src.knowledge import sources as sources_registry
from src.knowledge.sources import NoteSource

HEADER_RE: Final = re.compile(
    r"^<!-- source_pdf: (?P<pdf>[^|]+?) \| source_image: (?P<image>[^|]+?) "
    r"\| page: (?P<page>\d+) -->$"
)
TEXT_LAYER_IMAGE: Final = "text_layer"

_PAGE_FILE_RE: Final = re.compile(r"^page_(\d+)\.md$")
_CONTINUATION_RE: Final = re.compile(r"^<!--\s*tiếp theo(?:\s+(?P<label>Q(?:\d+|\?)))?\s*-->$")
_FOOTER_RE: Final = re.compile(r"^<!--\s*footer\b.*-->$")
_QUESTION_RE: Final = re.compile(r"^###\s+Q(?P<num>\d+|\?)\s*:\s*(?P<text>.*)$")
_BROKEN_QUESTION_RE: Final = re.compile(r"^###\s+Q(?:\d+|\?)")
_HEADING_RE: Final = re.compile(r"^(?P<hashes>#{1,6})\s+(?P<title>.*?)\s*$")
_UNREADABLE_RE: Final = re.compile(r"\[\?(?::[^\]]*)?\]")
_CHAPTER_RE: Final = re.compile(r"^\d+\.\s")
_TOC_RE: Final = re.compile(r"table of contents|mục lục|^contents$", re.IGNORECASE)
_ANSWER_PREFIX_RE: Final = re.compile(r"^\s*A\s*:\s*")
_LIST_START_RE: Final = re.compile(r"^(?:[-*+]\s|\d+[.)]\s)")
_CONTEXT_RADIUS: Final = 30


class PageHeader(BaseModel):
    """Thông tin trong dòng header của một trang markdown."""

    pdf: str
    image: str
    page: int


class NotePage(BaseModel):
    """Một trang markdown đã đọc. `lines` gồm cả dòng header (dòng 1 = chỉ số 0)."""

    source_slug: str
    page: int
    path: Path
    header: PageHeader | None
    lines: list[str]


class QuestionHeading(BaseModel):
    """Heading câu hỏi `### Q<n>:` hoặc `### Q?:`."""

    label: str
    number: int | None
    text: str
    page: int
    line_no: int


class UnreadableMark(BaseModel):
    """Một chỗ OCR không đọc được (`[?]` hoặc `[?: a / b]`)."""

    source_slug: str
    page: int
    line_no: int
    mark: str
    context: str


class Issue(BaseModel):
    """Một phát hiện khi kiểm tra markdown."""

    level: Literal["error", "warning"]
    source_slug: str
    page: int | None
    message: str


class SourceCheckResult(BaseModel):
    """Kết quả kiểm tra một nguồn."""

    source_slug: str
    question_count: int
    expected: int | None
    issues: list[Issue] = Field(default_factory=list)
    unreadable: list[UnreadableMark] = Field(default_factory=list)


class CheckReport(BaseModel):
    """Kết quả kiểm tra mọi nguồn."""

    results: list[SourceCheckResult]

    @property
    def has_errors(self) -> bool:
        """Có ít nhất một issue mức error ở bất kỳ nguồn nào."""
        return any(issue.level == "error" for res in self.results for issue in res.issues)


class NoteSegment(BaseModel):
    """Một mẩu văn bản để đưa vào index: câu hỏi-đáp (`qa`) hoặc một mục (`section`)."""

    kind: Literal["qa", "section"]
    source_slug: str
    pages: list[int]
    chapter_title: str | None
    section_title: str | None
    question_label: str | None
    question: str | None
    body: str


class _FlowLine(BaseModel):
    """Một dòng của dòng chảy nội dung đã ghép trang, kèm các trang gốc."""

    text: str
    pages: tuple[int, ...]
    line_no: int


# --------------------------------------------------------------------------------------
# Đọc trang
# --------------------------------------------------------------------------------------


def _read_lines(path: Path) -> list[str]:
    """Đọc file UTF-8, chuẩn hóa CRLF thành LF và NFC, tách thành dòng."""
    text = path.read_bytes().decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    text = unicodedata.normalize("NFC", text)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _page_path(ocr_dir: Path, source: NoteSource, page: int) -> Path:
    return ocr_dir / source.slug / f"page_{page:02d}.md"


def _parse_header(line: str | None) -> PageHeader | None:
    if line is None:
        return None
    match = HEADER_RE.match(line.strip())
    if match is None:
        return None
    return PageHeader(
        pdf=match.group("pdf"), image=match.group("image"), page=int(match.group("page"))
    )


def load_source_pages(ocr_dir: Path, source: NoteSource) -> list[NotePage]:
    """Đọc các trang `page_01..page_N` của một nguồn theo thứ tự; bỏ qua trang không tồn tại."""
    pages: list[NotePage] = []
    for number in range(1, source.page_count + 1):
        path = _page_path(ocr_dir, source, number)
        if not path.is_file():
            continue
        lines = _read_lines(path)
        pages.append(
            NotePage(
                source_slug=source.slug,
                page=number,
                path=path,
                header=_parse_header(lines[0] if lines else None),
                lines=lines,
            )
        )
    return pages


# --------------------------------------------------------------------------------------
# Dòng chảy nội dung
# --------------------------------------------------------------------------------------


def _is_fence(line: str) -> bool:
    return line.strip().startswith("```")


def _content_lines(page: NotePage) -> list[tuple[int, str]]:
    """Các dòng nội dung của trang (bỏ header, marker tiếp theo và footer), kèm số dòng."""
    result: list[tuple[int, str]] = []
    for index, line in enumerate(page.lines):
        if index == 0 and page.header is not None:
            continue
        stripped = line.strip()
        if _CONTINUATION_RE.match(stripped) or _FOOTER_RE.match(stripped):
            continue
        result.append((index + 1, line.rstrip()))
    return result


def _has_continuation_marker(page: NotePage) -> bool:
    return any(_CONTINUATION_RE.match(line.strip()) for line in page.lines[1:2])


def _joinable(previous: str, first: str) -> bool:
    """Dòng đầu trang mới có nên nối vào dòng cuối trang trước hay không."""
    if not previous.strip() or not first.strip():
        return False
    if previous.lstrip().startswith(("#", "|", "```")) or _is_fence(first):
        return False
    return not (
        first.lstrip().startswith(("#", "|")) or _LIST_START_RE.match(first.lstrip()) is not None
    )


def _build_flow(pages: list[NotePage]) -> list[_FlowLine]:
    """Ghép các trang thành một dòng chảy; nối dòng bị ngắt trang khi có marker tiếp theo."""
    flow: list[_FlowLine] = []
    in_fence = False
    for page in pages:
        lines = _content_lines(page)
        join_pending = _has_continuation_marker(page) and bool(flow)
        for line_no, text in lines:
            if join_pending and text.strip():
                join_pending = False
                last_index = next(
                    (i for i in range(len(flow) - 1, -1, -1) if flow[i].text.strip()), None
                )
                if (
                    not in_fence
                    and last_index is not None
                    and _joinable(flow[last_index].text, text)
                ):
                    del flow[last_index + 1 :]  # bỏ dòng trống cuối trang trước, vì chắc chắn nối
                    last = flow[last_index]
                    flow[last_index] = _FlowLine(
                        text=f"{last.text.rstrip()} {text.strip()}",
                        pages=(*last.pages, page.page),
                        line_no=last.line_no,
                    )
                    continue
            if _is_fence(text):
                in_fence = not in_fence
            flow.append(_FlowLine(text=text, pages=(page.page,), line_no=line_no))
    return flow


# --------------------------------------------------------------------------------------
# Kiểm tra
# --------------------------------------------------------------------------------------


def question_headings(page: NotePage) -> list[QuestionHeading]:
    """Liệt kê heading câu hỏi của trang (bỏ qua nội dung trong khối code)."""
    headings: list[QuestionHeading] = []
    in_fence = False
    for line_no, text in _content_lines(page):
        if _is_fence(text):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _QUESTION_RE.match(text.strip())
        if match is None:
            continue
        num = match.group("num")
        headings.append(
            QuestionHeading(
                label=f"Q{num}",
                number=None if num == "?" else int(num),
                text=match.group("text").strip(),
                page=page.page,
                line_no=line_no,
            )
        )
    return headings


def _check_page_files(ocr_dir: Path, source: NoteSource, issues: list[Issue]) -> None:
    """Kiểm tra thiếu hoặc thừa file page_XX.md."""
    existing: set[int] = set()
    for path in (ocr_dir / source.slug).glob("page_*.md"):
        match = _PAGE_FILE_RE.match(path.name)
        if match is None or path.name != f"page_{int(match.group(1)):02d}.md":
            issues.append(
                Issue(
                    level="error",
                    source_slug=source.slug,
                    page=None,
                    message=f"Tên file '{path.name}' sai quy cách, cần dạng page_XX.md.",
                )
            )
            continue
        existing.add(int(match.group(1)))
    for number in range(1, source.page_count + 1):
        if number not in existing:
            issues.append(
                Issue(
                    level="error",
                    source_slug=source.slug,
                    page=number,
                    message=f"Thiếu file page_{number:02d}.md.",
                )
            )
    for number in sorted(existing):
        if not 1 <= number <= source.page_count:
            issues.append(
                Issue(
                    level="error",
                    source_slug=source.slug,
                    page=number,
                    message=f"File page_{number:02d}.md nằm ngoài khoảng 1..{source.page_count}.",
                )
            )


def _check_header(
    page: NotePage, source: NoteSource, images_root: Path, issues: list[Issue]
) -> None:
    """Kiểm tra dòng header của một trang."""

    def error(message: str) -> None:
        issues.append(
            Issue(level="error", source_slug=source.slug, page=page.page, message=message)
        )

    header = page.header
    if header is None:
        error("Dòng 1 không phải header hợp lệ (<!-- source_pdf: ... | source_image: ... -->).")
        return
    if header.pdf != source.pdf_name:
        error("Tên PDF trong header khác tên PDF của nguồn.")
    if header.page != page.page:
        error("Số trang trong header khác số trong tên file.")
    if source.image_dir is None:
        if header.image != TEXT_LAYER_IMAGE:
            error(f"Nguồn có lớp văn bản phải dùng source_image: {TEXT_LAYER_IMAGE}.")
        return
    image_pattern = re.compile(rf"^{re.escape(source.image_dir)}/page_{page.page:02d}_[^/]+\.jpg$")
    if image_pattern.match(header.image) is None:
        error("source_image không có dạng <image_dir>/page_XX_*.jpg.")
    elif not (images_root / header.image).is_file():
        error("File ảnh trong header không tồn tại.")


def _check_continuations(pages: list[NotePage], source: NoteSource, issues: list[Issue]) -> None:
    """Kiểm tra marker tiếp theo và các cảnh báo về vị trí footer, đầu trang."""
    last_label: str | None = None
    for page in pages:
        marker_label: str | None = None
        for index, line in enumerate(page.lines):
            match = _CONTINUATION_RE.match(line.strip())
            if match is None:
                continue
            marker_label = match.group("label")
            if index != 1:
                issues.append(
                    Issue(
                        level="error",
                        source_slug=source.slug,
                        page=page.page,
                        message="Marker 'tiếp theo' phải nằm ở dòng 2.",
                    )
                )
            elif page.page == 1:
                issues.append(
                    Issue(
                        level="error",
                        source_slug=source.slug,
                        page=page.page,
                        message="Marker 'tiếp theo' không được xuất hiện ở trang 1.",
                    )
                )
            elif marker_label is not None and marker_label != last_label:
                issues.append(
                    Issue(
                        level="error",
                        source_slug=source.slug,
                        page=page.page,
                        message=(
                            f"Marker 'tiếp theo {marker_label}' không khớp câu hỏi cuối "
                            f"trước đó ({last_label or 'không có'})."
                        ),
                    )
                )
        headings = question_headings(page)
        if headings:
            last_label = headings[-1].label
        _check_page_opening(page, source, issues)
        _check_footer_position(page, source, issues)


def _check_page_opening(page: NotePage, source: NoteSource, issues: list[Issue]) -> None:
    """Cảnh báo trang (từ trang 2) mở đầu bằng văn bản thường mà không có marker tiếp theo."""
    if page.page < 2 or _has_continuation_marker(page):
        return
    for _line_no, text in _content_lines(page):
        stripped = text.strip()
        if not stripped:
            continue
        if not stripped.startswith(("#", "<!--")):
            issues.append(
                Issue(
                    level="warning",
                    source_slug=source.slug,
                    page=page.page,
                    message="Trang mở đầu bằng văn bản thường nhưng thiếu marker 'tiếp theo'.",
                )
            )
        return


def _check_footer_position(page: NotePage, source: NoteSource, issues: list[Issue]) -> None:
    """Cảnh báo khi comment footer không nằm ở dòng nội dung cuối của trang."""
    footer_indexes = [i for i, line in enumerate(page.lines) if _FOOTER_RE.match(line.strip())]
    if not footer_indexes:
        return
    last_content = max(
        (i for i, line in enumerate(page.lines) if line.strip()),
        default=-1,
    )
    if footer_indexes[-1] != last_content:
        issues.append(
            Issue(
                level="warning",
                source_slug=source.slug,
                page=page.page,
                message="Comment footer không nằm ở dòng nội dung cuối.",
            )
        )


def _check_headings(
    pages: list[NotePage], source: NoteSource, issues: list[Issue]
) -> list[QuestionHeading]:
    """Kiểm tra heading câu hỏi: sai cú pháp, rỗng, trình tự, tổng số. Trả về danh sách heading."""
    headings: list[QuestionHeading] = []
    for page in pages:
        in_fence = False
        for line_no, text in _content_lines(page):
            if _is_fence(text):
                in_fence = not in_fence
            elif (
                not in_fence
                and _BROKEN_QUESTION_RE.match(text.strip())
                and _QUESTION_RE.match(text.strip()) is None
            ):
                issues.append(
                    Issue(
                        level="error",
                        source_slug=source.slug,
                        page=page.page,
                        message=f"Heading câu hỏi sai cú pháp ở dòng {line_no}.",
                    )
                )
        headings.extend(question_headings(page))

    for heading in headings:
        if not heading.text:
            issues.append(
                Issue(
                    level="error",
                    source_slug=source.slug,
                    page=heading.page,
                    message=f"Heading {heading.label} ở dòng {heading.line_no} rỗng nội dung.",
                )
            )
    _check_sequence(headings, source, issues)
    if source.expected_questions is not None and source.expected_questions != len(headings):
        issues.append(
            Issue(
                level="error",
                source_slug=source.slug,
                page=None,
                message=f"Đếm được {len(headings)} câu, kỳ vọng {source.expected_questions}.",
            )
        )
    labels = {heading.label == "Q?" for heading in headings}
    if len(labels) == 2:
        issues.append(
            Issue(
                level="warning",
                source_slug=source.slug,
                page=None,
                message="Nguồn có cả nhãn Q<n> lẫn Q? .",
            )
        )
    return headings


def _check_sequence(
    headings: list[QuestionHeading], source: NoteSource, issues: list[Issue]
) -> None:
    """Với nguồn đánh số: số Q phải liên tục từ 1, không trùng."""
    if not source.numbered:
        return
    seen: set[int] = set()
    expected = 1
    for heading in headings:
        if heading.number is None:
            issues.append(
                Issue(
                    level="error",
                    source_slug=source.slug,
                    page=heading.page,
                    message="Nguồn đánh số không được có nhãn Q?.",
                )
            )
            continue
        if heading.number in seen:
            message = f"Số {heading.label} bị trùng."
        elif heading.number != expected:
            message = f"Số {heading.label} không liên tục (mong đợi Q{expected})."
        else:
            message = ""
        if message:
            issues.append(
                Issue(level="error", source_slug=source.slug, page=heading.page, message=message)
            )
        if heading.number not in seen:
            expected = heading.number + 1
        seen.add(heading.number)


def _check_empty_bodies(flow: list[_FlowLine], source: NoteSource, issues: list[Issue]) -> None:
    """Cảnh báo câu hỏi có thân rỗng (dựa trên dòng chảy đã ghép trang)."""
    in_fence = False
    current: _FlowLine | None = None
    has_body = False

    def finish() -> None:
        if current is not None and not has_body:
            issues.append(
                Issue(
                    level="warning",
                    source_slug=source.slug,
                    page=current.pages[0],
                    message=f"Câu hỏi ở dòng {current.line_no} có thân rỗng.",
                )
            )

    for line in flow:
        if _is_fence(line.text):
            in_fence = not in_fence
        heading = None if in_fence else _HEADING_RE.match(line.text.strip())
        if heading is not None and len(heading.group("hashes")) <= 3:
            finish()
            is_question = _QUESTION_RE.match(line.text.strip()) is not None
            current, has_body = (line, False) if is_question else (None, False)
            continue
        if line.text.strip():
            has_body = True
    finish()


def _find_unreadable(pages: list[NotePage], source: NoteSource) -> list[UnreadableMark]:
    marks: list[UnreadableMark] = []
    for page in pages:
        for index, line in enumerate(page.lines):
            if index == 0 and page.header is not None:
                continue
            for match in _UNREADABLE_RE.finditer(line):
                start = max(0, match.start() - _CONTEXT_RADIUS)
                end = min(len(line), match.end() + _CONTEXT_RADIUS)
                marks.append(
                    UnreadableMark(
                        source_slug=source.slug,
                        page=page.page,
                        line_no=index + 1,
                        mark=match.group(0),
                        context=line[start:end],
                    )
                )
    return marks


def check_source(ocr_dir: Path, images_root: Path, source: NoteSource) -> SourceCheckResult:
    """Kiểm tra markdown của một nguồn theo các luật ở plan (T4)."""
    issues: list[Issue] = []
    if not (ocr_dir / source.slug).is_dir():
        issues.append(
            Issue(
                level="error",
                source_slug=source.slug,
                page=None,
                message="Thư mục nguồn không tồn tại.",
            )
        )
        return SourceCheckResult(
            source_slug=source.slug,
            question_count=0,
            expected=source.expected_questions,
            issues=issues,
        )

    _check_page_files(ocr_dir, source, issues)
    pages = load_source_pages(ocr_dir, source)
    for page in pages:
        _check_header(page, source, images_root, issues)
    _check_continuations(pages, source, issues)
    headings = _check_headings(pages, source, issues)
    _check_empty_bodies(_build_flow(pages), source, issues)

    return SourceCheckResult(
        source_slug=source.slug,
        question_count=len(headings),
        expected=source.expected_questions,
        issues=issues,
        unreadable=_find_unreadable(pages, source),
    )


def check_all(ocr_dir: Path, images_root: Path) -> CheckReport:
    """Kiểm tra mọi nguồn trong registry."""
    return CheckReport(
        results=[
            check_source(ocr_dir, images_root, source) for source in sources_registry.NOTE_SOURCES
        ]
    )


# --------------------------------------------------------------------------------------
# Chia mẩu
# --------------------------------------------------------------------------------------


class _Builder:
    """Bộ gom dòng cho một mẩu đang mở."""

    def __init__(
        self,
        kind: Literal["qa", "section"],
        *,
        chapter: str | None,
        section: str | None,
        label: str | None = None,
        question: str | None = None,
        pages: tuple[int, ...] = (),
    ) -> None:
        self.kind = kind
        self.chapter = chapter
        self.section = section
        self.label = label
        self.question = question
        self.lines: list[_FlowLine] = []
        self.heading_pages = pages


def _first_content_h2(flow: list[_FlowLine]) -> str | None:
    """Heading `##` đầu tiên của nguồn (bỏ mục lục), dùng làm chapter dự phòng."""
    in_fence = False
    for line in flow:
        if _is_fence(line.text):
            in_fence = not in_fence
            continue
        match = None if in_fence else _HEADING_RE.match(line.text.strip())
        if match and len(match.group("hashes")) == 2 and not _TOC_RE.search(match.group("title")):
            return match.group("title")
    return None


def _pages_of(lines: list[_FlowLine], extra: tuple[int, ...] = ()) -> list[int]:
    pages = set(extra)
    for line in lines:
        pages.update(line.pages)
    return sorted(pages)


def _split_units(lines: list[_FlowLine]) -> list[tuple[list[_FlowLine], bool]]:
    """Chia dòng thành các đơn vị: đoạn (cách nhau dòng trống) hoặc bắt đầu bằng heading ###."""
    paragraphs: list[list[_FlowLine]] = []
    current: list[_FlowLine] = []
    in_fence = False
    for line in lines:
        stripped = line.text.strip()
        fence_line = _is_fence(line.text)
        if not in_fence and not fence_line:
            if not stripped:
                if current:
                    paragraphs.append(current)
                    current = []
                continue
            if stripped.startswith("###") and current:
                paragraphs.append(current)
                current = []
        current.append(line)
        if fence_line:
            in_fence = not in_fence
    if current:
        paragraphs.append(current)
    return [(paragraph, False) for paragraph in paragraphs]


def _unit_size(unit: list[_FlowLine]) -> int:
    return sum(len(line.text) for line in unit) + max(len(unit) - 1, 0)


def _expand_oversize(
    units: list[tuple[list[_FlowLine], bool]], max_chars: int
) -> list[tuple[list[_FlowLine], bool]]:
    """Đơn vị dài hơn ngưỡng và nhiều dòng thì tách theo dòng (không bao giờ cắt giữa dòng)."""
    expanded: list[tuple[list[_FlowLine], bool]] = []
    for unit, glue in units:
        has_fence = any(_is_fence(line.text) for line in unit)
        if len(unit) > 1 and _unit_size(unit) > max_chars and not has_fence:
            for index, line in enumerate(unit):
                expanded.append(([line], glue if index == 0 else True))
        else:
            expanded.append((unit, glue))
    return expanded


def _render(items: list[tuple[list[_FlowLine], bool]]) -> str:
    parts: list[str] = []
    for index, (unit, glue) in enumerate(items):
        text = "\n".join(line.text for line in unit)
        if index == 0:
            parts.append(text)
        else:
            parts.append(("\n" if glue else "\n\n") + text)
    return "".join(parts).strip()


def _pack_section(lines: list[_FlowLine], max_chars: int) -> list[tuple[str, list[_FlowLine]]]:
    """Cắt thân mục thành các phần ≤ max_chars tại ranh giới đoạn, heading ### hoặc hàng bảng."""
    units = _expand_oversize(_split_units(lines), max_chars)
    parts: list[list[tuple[list[_FlowLine], bool]]] = []
    current: list[tuple[list[_FlowLine], bool]] = []
    for unit, glue in units:
        candidate = [*current, (unit, glue)]
        if current and len(_render(candidate)) > max_chars:
            parts.append(current)
            current = [(unit, False)]
        else:
            current = candidate
    if current:
        parts.append(current)
    return [(_render(part), [line for unit, _ in part for line in unit]) for part in parts]


def _flush_builder(
    builder: _Builder | None,
    segments: list[NoteSegment],
    *,
    source: NoteSource,
    min_section_chars: int,
    max_section_chars: int,
) -> None:
    if builder is None:
        return
    if builder.kind == "qa":
        body = "\n".join(line.text for line in builder.lines).strip()
        body = _ANSWER_PREFIX_RE.sub("", body, count=1)
        segments.append(
            NoteSegment(
                kind="qa",
                source_slug=source.slug,
                pages=_pages_of(builder.lines, builder.heading_pages),
                chapter_title=builder.chapter,
                section_title=builder.section,
                question_label=builder.label,
                question=builder.question,
                body=body,
            )
        )
        return

    if builder.section is not None and _TOC_RE.search(builder.section):
        return
    body = "\n".join(line.text for line in builder.lines).strip()
    if not body or len(body) < min_section_chars:
        return
    for index, (part_text, part_lines) in enumerate(
        _pack_section(builder.lines, max_section_chars)
    ):
        if not part_text:
            continue
        heading_pages = builder.heading_pages if index == 0 else ()
        segments.append(
            NoteSegment(
                kind="section",
                source_slug=source.slug,
                pages=_pages_of(part_lines, heading_pages),
                chapter_title=builder.chapter,
                section_title=builder.section,
                question_label=None,
                question=None,
                body=part_text,
            )
        )


def segment_source(
    pages: list[NotePage],
    source: NoteSource,
    *,
    min_section_chars: int,
    max_section_chars: int,
) -> list[NoteSegment]:
    """Chia dòng chảy của một nguồn thành mẩu Q&A và mẩu mục (xác định, theo thứ tự trang/dòng)."""
    flow = _build_flow([page for page in pages if page.page not in source.skip_pages])
    fallback_chapter = _first_content_h2(flow)
    segments: list[NoteSegment] = []
    chapter: str | None = None
    section: str | None = None
    current: _Builder | None = None
    in_fence = False

    def flush() -> None:
        _flush_builder(
            current,
            segments,
            source=source,
            min_section_chars=min_section_chars,
            max_section_chars=max_section_chars,
        )

    def chapter_now() -> str | None:
        return chapter if chapter is not None else fallback_chapter

    for line in flow:
        if _is_fence(line.text):
            in_fence = not in_fence
        heading = None if in_fence or _is_fence(line.text) else _HEADING_RE.match(line.text.strip())
        level = len(heading.group("hashes")) if heading else 0

        if heading and level <= 2:
            flush()
            title = heading.group("title")
            if level == 2:
                section = title
                if _CHAPTER_RE.match(title):
                    chapter = title
            else:
                section = title
            current = _Builder("section", chapter=chapter_now(), section=section, pages=line.pages)
            continue

        if heading and level == 3:
            question = _QUESTION_RE.match(line.text.strip())
            if question:
                flush()
                current = _Builder(
                    "qa",
                    chapter=chapter_now(),
                    section=section,
                    label=f"Q{question.group('num')}",
                    question=question.group("text").strip(),
                    pages=line.pages,
                )
                continue
            if current is None or current.kind == "qa":
                flush()
                current = _Builder("section", chapter=chapter_now(), section=section)

        if current is None:
            current = _Builder("section", chapter=chapter_now(), section=section)
        current.lines.append(line)

    flush()
    return segments
