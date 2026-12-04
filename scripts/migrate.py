"""CLI áp migration SQL cho PostgreSQL bằng role chủ sở hữu.

Chạy từ gốc repo: `uv run python -m scripts.migrate --database interview|sealed`.
URL lấy từ `MIGRATION_INTERVIEW_DATABASE_URL` / `MIGRATION_SEALED_DATABASE_URL` (role chủ sở
hữu, không phải `interviewer_app`/`evaluator_app`). Chỉ in version đã áp,
không in URL hay mật khẩu.
Mã thoát: 0 = thành công, 1 = lỗi.
"""

import argparse
import sys

from pydantic import SecretStr

from scripts._common import configure_utf8_output
from src.adapters.postgres_migrations import apply_migrations
from src.core.config import PROJECT_ROOT, Settings, get_settings
from src.core.errors import AppError, ConfigurationError

_MIGRATIONS_DIR = PROJECT_ROOT / "migrations"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="migrate", description=__doc__)
    parser.add_argument(
        "--database",
        choices=("interview", "sealed"),
        required=True,
        help="Database cần áp migration.",
    )
    return parser


def _migration_url(settings: Settings, database: str) -> SecretStr:
    """Lấy URL của role chủ sở hữu cho database được chọn."""
    url = (
        settings.migration_interview_database_url
        if database == "interview"
        else settings.migration_sealed_database_url
    )
    if url is None:
        env_name = f"MIGRATION_{database.upper()}_DATABASE_URL"
        raise ConfigurationError(f"Thiếu biến môi trường {env_name}.")
    return url


def main(argv: list[str] | None = None) -> int:
    """Điểm vào CLI; trả mã thoát."""
    configure_utf8_output()
    args = _build_parser().parse_args(argv)
    try:
        url = _migration_url(get_settings(), args.database)
        versions = apply_migrations(url, _MIGRATIONS_DIR / args.database)
    except (AppError, ValueError, OSError) as exc:
        detail = exc.message if isinstance(exc, AppError) else type(exc).__name__
        print(f"Lỗi: {detail}", file=sys.stderr)
        return 1
    if versions:
        print(f"Đã áp migration của database {args.database}: " + ", ".join(map(str, versions)))
    else:
        print(f"Database {args.database} đã ở phiên bản mới nhất.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
