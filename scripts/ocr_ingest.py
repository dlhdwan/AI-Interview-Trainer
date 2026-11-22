"""CLI nạp ghi chú: trích PDF có lớp văn bản và kiểm tra/đếm markdown OCR.

Chạy từ gốc repo: `uv run python -m scripts.ocr_ingest extract-pdf|check`.
Không gọi LLM. Mã thoát: 0 = ổn, 1 = có lỗi, 2 = sai tham số.
"""

import argparse
import sys

from pydantic import ValidationError

from scripts._common import configure_utf8_output
from src.core.config import get_settings
from src.core.errors import AppError
from src.knowledge.notes_markdown import SourceCheckResult, check_source
from src.knowledge.pdf_text import extract_text_layer_pages, write_pages
from src.knowledge.sources import NOTE_SOURCES, get_source_by_slug

_PDF_SLUG = "rag_architectures"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ocr_ingest", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    extract = sub.add_parser("extract-pdf", help="Trích PDF có lớp văn bản ra markdown.")
    extract.add_argument("--force", action="store_true", help="Ghi đè file đã có.")
    check = sub.add_parser("check", help="Kiểm tra và đếm markdown của các nguồn.")
    check.add_argument("--source", choices=[s.slug for s in NOTE_SOURCES], help="Chỉ một nguồn.")
    return parser


def _extract_pdf(force: bool) -> int:
    settings = get_settings()
    source = get_source_by_slug(_PDF_SLUG)
    pdf_path = settings.interview_bank_dir / source.pdf_name
    if not pdf_path.is_file():
        print(f"Không thấy file PDF: {pdf_path.name}", file=sys.stderr)
        return 1
    pages = extract_text_layer_pages(pdf_path, source)
    out_dir = settings.ocr_markdown_dir / source.slug
    try:
        paths = write_pages(pages, out_dir, force=force)
    except FileExistsError as exc:
        print(f"{exc}", file=sys.stderr)
        return 1
    print(f"{source.slug}: đã ghi {len(paths)} trang vào {out_dir}")
    return 0


def _print_result(result: SourceCheckResult) -> None:
    errors = [i for i in result.issues if i.level == "error"]
    warnings = [i for i in result.issues if i.level == "warning"]
    expected = "?" if result.expected is None else str(result.expected)
    print(
        f"{result.source_slug}: {result.question_count}/{expected} câu, {len(errors)} lỗi, "
        f"{len(warnings)} cảnh báo, {len(result.unreadable)} chỗ [?]"
    )
    for issue in result.issues:
        page = "-" if issue.page is None else f"p{issue.page:02d}"
        print(f"  [{issue.level}] {page}: {issue.message}")
    for mark in result.unreadable:
        print(f"  {mark.source_slug}/page_{mark.page:02d}.md:{mark.line_no}: {mark.context}")


def _check(slug: str | None) -> int:
    settings = get_settings()
    sources = [get_source_by_slug(slug)] if slug else list(NOTE_SOURCES)
    has_errors = False
    for source in sources:
        result = check_source(settings.ocr_markdown_dir, settings.source_images_dir, source)
        _print_result(result)
        has_errors = has_errors or any(i.level == "error" for i in result.issues)
    return 1 if has_errors else 0


def main(argv: list[str] | None = None) -> int:
    """Điểm vào CLI; trả mã thoát."""
    configure_utf8_output()
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "extract-pdf":
            return _extract_pdf(args.force)
        return _check(args.source)
    except AppError as exc:
        print(f"Lỗi: {exc.message}", file=sys.stderr)
        return 1
    except (ValidationError, OSError, UnicodeDecodeError) as exc:
        print(f"Lỗi: {type(exc).__name__} khi xử lý dữ liệu.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
