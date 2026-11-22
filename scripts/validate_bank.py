"""CLI kiểm tra `concept_questions.json` và `project_probing_patterns.json`.

Chạy từ gốc repo: `uv run python -m scripts.validate_bank`. Chỉ in id và thông điệp,
không in nội dung key/trap. Mã thoát: 0 = không có lỗi, 1 = có lỗi.
"""

import argparse
import sys
from pathlib import Path

from pydantic import ValidationError

from scripts._common import configure_utf8_output
from src.agent1_evaluator.bank_validation import BankReport, validate_bank_files
from src.core.config import get_settings
from src.core.errors import AppError


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="validate_bank", description=__doc__)
    parser.add_argument("--concept", type=Path, help="Đường dẫn concept_questions.json.")
    parser.add_argument("--patterns", type=Path, help="Đường dẫn project_probing_patterns.json.")
    parser.add_argument("--ocr-dir", type=Path, help="Thư mục ocr_markdown.")
    return parser


def _print_counts(title: str, counts: dict[str, int]) -> None:
    body = ", ".join(f"{name}={count}" for name, count in sorted(counts.items())) or "(trống)"
    print(f"{title}: {body}")


def _print_report(report: BankReport) -> None:
    _print_counts("Theo topic", report.counts_by_topic)
    _print_counts("Theo độ khó", report.counts_by_tier)
    _print_counts("Theo trạng thái", report.counts_by_status)
    _print_counts("Pattern theo category", report.pattern_counts_by_category)
    errors = sum(1 for issue in report.issues if issue.level == "error")
    print(f"Tổng: {errors} lỗi, {len(report.issues) - errors} cảnh báo")
    for issue in report.issues:
        where = issue.file if issue.item_id is None else f"{issue.file}:{issue.item_id}"
        print(f"  [{issue.level}] {where}: {issue.message}")


def main(argv: list[str] | None = None) -> int:
    """Điểm vào CLI; trả mã thoát."""
    configure_utf8_output()
    args = _build_parser().parse_args(argv)
    try:
        settings = get_settings()
        report = validate_bank_files(
            args.concept or settings.concept_questions_path,
            args.patterns or settings.probing_patterns_path,
            ocr_dir=args.ocr_dir or settings.ocr_markdown_dir,
        )
    except AppError as exc:
        print(f"Lỗi: {exc.message}", file=sys.stderr)
        return 1
    except (ValidationError, OSError, UnicodeDecodeError) as exc:
        print(f"Lỗi: {type(exc).__name__} khi xử lý dữ liệu.", file=sys.stderr)
        return 1
    _print_report(report)
    return 1 if report.has_errors else 0


if __name__ == "__main__":
    sys.exit(main())
