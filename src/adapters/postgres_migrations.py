"""Áp migration SQL cho PostgreSQL bằng role chủ sở hữu.

Thư mục migration chứa các file `NNN_ten.sql` (NNN là 3 chữ số). Mỗi database có bảng
`schema_migrations(version, applied_at)`; chỉ áp file có số lớn hơn version cao nhất đã ghi,
mỗi file một transaction. Dùng psycopg đồng bộ vì đây là công cụ chạy tay, không nằm trong
đường xử lý request.

Role `interviewer_app`/`evaluator_app` không bao giờ được cấp URL của role chủ sở hữu.
"""

import logging
import re
from pathlib import Path

import psycopg
from pydantic import SecretStr

from src.core.errors import ConfigurationError, StorageError

logger = logging.getLogger(__name__)

_MIGRATION_NAME = re.compile(r"^(\d{3})_[A-Za-z0-9_]+\.sql$")


def require_migration_files(directory: Path) -> None:
    """Báo lỗi nếu thư mục migration không tồn tại hoặc không có file `.sql` nào.

    Thiếu file thì không được báo "đã ở phiên bản mới nhất" (image thiếu `migrations/` từng bị
    coi là không còn gì để áp).
    """
    if not directory.is_dir():
        raise ConfigurationError(
            "Không tìm thấy thư mục migration.", code="migrations_directory_missing"
        )
    if next(directory.glob("*.sql"), None) is None:
        raise ConfigurationError(
            "Thư mục migration không có file .sql nào.", code="migrations_empty"
        )


def pending_migrations(directory: Path, applied: int) -> list[tuple[int, Path]]:
    """Liệt kê các migration có số lớn hơn `applied`, sắp xếp tăng dần.

    Raise `ValueError` nếu có file `.sql` sai mẫu `NNN_ten.sql` hoặc hai file trùng số, và
    `ConfigurationError` nếu thư mục không tồn tại hoặc không có file `.sql` nào.
    """
    require_migration_files(directory)
    found: dict[int, Path] = {}
    for path in sorted(directory.glob("*.sql")):
        match = _MIGRATION_NAME.match(path.name)
        if match is None:
            raise ValueError(f"Tên file migration không đúng mẫu NNN_ten.sql: {path.name}")
        version = int(match.group(1))
        if version in found:
            raise ValueError(
                f"Trùng số migration {version:03d}: {found[version].name}, {path.name}"
            )
        found[version] = path
    return [(version, found[version]) for version in sorted(found) if version > applied]


def apply_migrations(url: SecretStr, directory: Path) -> list[int]:
    """Áp các migration còn thiếu vào database ở `url`. Trả danh sách version đã áp.

    Thư mục thiếu hoặc không có file `.sql` thì raise `ConfigurationError` (trước khi kết nối).

    Mỗi file chạy trong một transaction cùng với việc ghi `schema_migrations`; lỗi thì file đó
    được hoàn tác và hàm raise `StorageError` (không kèm nội dung lỗi của driver).
    """
    require_migration_files(directory)
    applied_versions: list[int] = []
    try:
        with psycopg.connect(url.get_secret_value()) as conn:
            exists = conn.execute("SELECT to_regclass('public.schema_migrations')").fetchone()
            current = 0
            if exists is not None and exists[0] is not None:
                row = conn.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
                ).fetchone()
                current = int(row[0]) if row is not None else 0
            conn.commit()
            for version, path in pending_migrations(directory, current):
                sql = path.read_text(encoding="utf-8")
                with conn.transaction():
                    conn.execute(sql)
                    conn.execute(
                        "INSERT INTO schema_migrations (version) VALUES (%s) "
                        "ON CONFLICT (version) DO NOTHING",
                        (version,),
                    )
                applied_versions.append(version)
                logger.info("Đã áp migration.", extra={"event": "migration_applied"})
    except psycopg.Error as exc:
        raise StorageError("Không áp được migration.") from exc
    return applied_versions
