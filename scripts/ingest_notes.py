"""CLI dựng index RAG (embedding + BM25 + manifest) vào `data/vector_db/`.

Chạy từ gốc repo: `uv run python -m scripts.ingest_notes [--provider fake] [--no-notes]`.
`--check-stale` chỉ kiểm tra index có cũ không (exit 1 nếu cũ hoặc chưa có).
"""

import argparse
import sys
from pathlib import Path

from pydantic import ValidationError

from scripts._common import configure_utf8_output
from src.adapters.embedding_factory import build_embedding_client
from src.agent1_evaluator.bank_index import (
    IndexManifest,
    build_index,
    is_index_stale,
    load_index,
)
from src.core.config import get_settings
from src.core.errors import AppError, ConfigurationError, IndexIntegrityError


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ingest_notes", description=__doc__)
    parser.add_argument("--no-notes", action="store_true", help="Chỉ dựng phần concept.")
    parser.add_argument("--out", type=Path, help="Thư mục đích (mặc định vector_db_dir).")
    parser.add_argument("--provider", choices=["fastembed", "fake"], help="Ghi đè settings.")
    parser.add_argument("--check-stale", action="store_true", help="Chỉ kiểm tra index có cũ.")
    return parser


def _print_manifest(manifest: IndexManifest) -> None:
    kinds = ", ".join(f"{k}={v}" for k, v in sorted(manifest.counts_by_kind.items())) or "(trống)"
    print(f"Số mẩu: {manifest.num_chunks} ({kinds})")
    print(f"Embedding: {manifest.embedding_provider} / {manifest.embedding_model}")
    print(f"Số chiều: {manifest.embedding_dim}")
    print(f"Mẩu trùng đã bỏ: {manifest.dropped_duplicates}")


def _check_stale(out_dir: Path, include_notes: bool) -> int:
    try:
        manifest = load_index(out_dir).manifest
    except (IndexIntegrityError, OSError) as exc:
        message = exc.message if isinstance(exc, IndexIntegrityError) else "Không đọc được index."
        print(f"Index chưa có hoặc hỏng: {message}", file=sys.stderr)
        return 1
    stale = is_index_stale(manifest, get_settings(), include_notes=include_notes)
    print("Index đã cũ, cần dựng lại." if stale else "Index còn mới.")
    return 1 if stale else 0


def main(argv: list[str] | None = None) -> int:
    """Điểm vào CLI; trả mã thoát."""
    configure_utf8_output()
    args = _build_parser().parse_args(argv)
    include_notes = not args.no_notes
    try:
        settings = get_settings()
        out_dir = args.out or settings.vector_db_dir
        if args.check_stale:
            return _check_stale(out_dir, include_notes)
        provider = args.provider or settings.embedding_provider
        if provider == "fake" and settings.app_env == "production":
            raise ConfigurationError("Không dùng embedding 'fake' ở môi trường production.")
        overridden = settings.model_copy(update={"embedding_provider": provider})
        embedder = build_embedding_client(overridden)
        manifest = build_index(settings, embedder, include_notes=include_notes, out_dir=out_dir)
    except AppError as exc:
        print(f"Lỗi: {exc.message}", file=sys.stderr)
        return 1
    except (ValidationError, OSError, UnicodeDecodeError) as exc:
        print(f"Lỗi: {type(exc).__name__} khi xử lý dữ liệu.", file=sys.stderr)
        return 1
    _print_manifest(manifest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
