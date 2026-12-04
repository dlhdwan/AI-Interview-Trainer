"""Unit tests kiểm tra logic migration và quy tắc phân quyền tĩnh trong SQL/script khởi tạo."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import psycopg
import pytest
from pydantic import SecretStr

from src.adapters.postgres_migrations import apply_migrations, pending_migrations
from src.core.config import PROJECT_ROOT
from src.core.errors import AppError


def test_pending_migrations_filters_and_sorts(tmp_path: Path) -> None:
    """pending_migrations lọc các file có số lớn hơn applied và sắp xếp tăng dần."""
    (tmp_path / "003_c.sql").write_text("SELECT 3;", encoding="utf-8")
    (tmp_path / "001_a.sql").write_text("SELECT 1;", encoding="utf-8")
    (tmp_path / "002_b.sql").write_text("SELECT 2;", encoding="utf-8")

    all_pending = pending_migrations(tmp_path, applied=0)
    assert all_pending == [
        (1, tmp_path / "001_a.sql"),
        (2, tmp_path / "002_b.sql"),
        (3, tmp_path / "003_c.sql"),
    ]

    after_one = pending_migrations(tmp_path, applied=1)
    assert after_one == [
        (2, tmp_path / "002_b.sql"),
        (3, tmp_path / "003_c.sql"),
    ]

    assert pending_migrations(tmp_path, applied=3) == []


@pytest.mark.parametrize("bad_name", ["bad.sql", "01_short.sql", "abc_init.sql", "001_.sql"])
def test_pending_migrations_rejects_invalid_filename(tmp_path: Path, bad_name: str) -> None:
    """Tên file không khớp mẫu NNN_*.sql phải raise ValueError."""
    (tmp_path / bad_name).write_text("SELECT 1;", encoding="utf-8")
    with pytest.raises(ValueError):
        pending_migrations(tmp_path, applied=0)


def test_pending_migrations_rejects_duplicate_version(tmp_path: Path) -> None:
    """Hai file migration trùng số version phải raise ValueError."""
    (tmp_path / "001_a.sql").write_text("SELECT 1;", encoding="utf-8")
    (tmp_path / "001_b.sql").write_text("SELECT 2;", encoding="utf-8")

    with pytest.raises(ValueError):
        pending_migrations(tmp_path, applied=0)


def test_sealed_init_sql_excludes_interviewer_app() -> None:
    """migrations/sealed/001_init.sql tuyệt đối không nhắc hoặc cấp quyền cho interviewer_app."""
    sql_path = PROJECT_ROOT / "migrations" / "sealed" / "001_init.sql"
    content = sql_path.read_text(encoding="utf-8")
    lowered = content.lower()

    assert "interviewer_app" not in lowered
    assert "evaluator_app" in lowered
    assert "rubrics" in lowered
    assert "schema_migrations" in lowered


def test_interview_init_sql_restricts_interviewer_app_privileges() -> None:
    """interviewer_app không được cấp UPDATE/DELETE trên jobs và không được ghi runtime_config."""
    sql_path = PROJECT_ROOT / "migrations" / "interview" / "001_init.sql"
    content = sql_path.read_text(encoding="utf-8")
    statements = [" ".join(stmt.split()).lower() for stmt in content.split(";") if stmt.strip()]

    for stmt in statements:
        if not stmt.startswith("grant ") or "interviewer_app" not in stmt:
            continue
        if " on table jobs " in stmt or " on jobs " in stmt:
            assert "update" not in stmt
            assert "delete" not in stmt
            assert "grant all" not in stmt
        if " on table runtime_config " in stmt or " on runtime_config " in stmt:
            assert "insert" not in stmt
            assert "update" not in stmt
            assert "delete" not in stmt
            assert "grant all" not in stmt


def test_roles_and_databases_script_isolates_sealed_and_has_no_literal_password() -> None:
    """01_roles_and_databases.sh cô lập database sealed và không chứa mật khẩu dạng chữ."""
    script_path = PROJECT_ROOT / "docker" / "postgres" / "init" / "01_roles_and_databases.sh"
    content = script_path.read_text(encoding="utf-8")
    normalized = " ".join(content.split())
    lowered = normalized.lower()

    assert "revoke connect on database sealed from public" in lowered
    assert "grant connect on database sealed to evaluator_app" in lowered
    assert not re.search(
        r"grant\s+connect\s+on\s+database\s+sealed\b[^;]*\binterviewer_app\b",
        lowered,
    )
    assert "nosuperuser" in lowered
    assert "nocreatedb" in lowered
    assert "nocreaterole" in lowered

    # Chặn kiểu viết cứng PASSWORD 'chuỗi' hoặc PASSWORD "chuỗi" (chỉ chấp nhận biến :'...').
    assert not re.search(r"(?i)\bpassword\s+['\"][^'\"]+['\"]", content)


def test_pending_migrations_rejects_missing_directory(tmp_path: Path) -> None:
    """Thư mục migration không tồn tại phải báo lỗi rõ ràng, không trả rỗng."""
    missing = tmp_path / "does_not_exist"
    with pytest.raises((AppError, ValueError, OSError)):
        pending_migrations(missing, applied=0)


def test_pending_migrations_rejects_empty_or_non_sql_directory(tmp_path: Path) -> None:
    """Thư mục rỗng hoặc không có file .sql phải báo lỗi, không coi là đã mới nhất."""
    with pytest.raises((AppError, ValueError, OSError)):
        pending_migrations(tmp_path, applied=0)

    (tmp_path / "README.txt").write_text("no sql here", encoding="utf-8")
    with pytest.raises((AppError, ValueError, OSError)):
        pending_migrations(tmp_path, applied=0)


class _FakeMigrationCursor:
    """Con trỏ giả trả về version 0 cho bảng schema_migrations."""

    def __init__(self, row: tuple[Any, ...]) -> None:
        self._row = row

    def fetchone(self) -> tuple[Any, ...]:
        return self._row


class _FakeMigrationConn:
    """Kết nối psycopg giả dùng để kiểm tra apply_migrations không cần Postgres."""

    def __enter__(self) -> _FakeMigrationConn:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, sql: str, *_params: object) -> _FakeMigrationCursor:
        if "to_regclass" in sql:
            return _FakeMigrationCursor(("schema_migrations",))
        return _FakeMigrationCursor((0,))

    def commit(self) -> None:
        return None


def test_apply_migrations_rejects_missing_or_empty_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """apply_migrations báo lỗi khi thư mục không tồn tại hoặc rỗng, không trả []."""
    monkeypatch.setattr(psycopg, "connect", lambda *_args, **_kwargs: _FakeMigrationConn())
    fake_url = SecretStr("postgresql://postgres:x@127.0.0.1:5432/interview")

    missing_dir = tmp_path / "missing_migrations"
    with pytest.raises((AppError, ValueError, OSError)):
        apply_migrations(fake_url, missing_dir)

    empty_dir = tmp_path / "empty_migrations"
    empty_dir.mkdir()
    with pytest.raises((AppError, ValueError, OSError)):
        apply_migrations(fake_url, empty_dir)


def test_all_sealed_migrations_exclude_interviewer_app() -> None:
    """Mọi file migration trong migrations/sealed/*.sql tuyệt đối không nhắc interviewer_app."""
    sealed_dir = PROJECT_ROOT / "migrations" / "sealed"
    sql_files = sorted(sealed_dir.glob("*.sql"))
    assert sql_files, "Phải có ít nhất một file migration trong migrations/sealed/."
    for sql_path in sql_files:
        assert "interviewer_app" not in sql_path.read_text(encoding="utf-8").lower()


def test_interview_migrations_include_003_hr_language() -> None:
    """Thư mục migrations/interview có đủ chuỗi version liên tiếp tới 3 (003_hr_language)."""
    migrations = pending_migrations(PROJECT_ROOT / "migrations" / "interview", applied=0)
    versions = [version for version, _ in migrations]
    assert versions == list(range(1, len(versions) + 1))
    assert 3 in versions

    path_003 = dict(migrations)[3]
    assert path_003.name == "003_hr_language.sql"
    sql = path_003.read_text(encoding="utf-8").lower()
    assert "hr_language" in sql
    assert "default 'en'" in sql
    assert "check" in sql
    assert "'vi'" in sql
    assert "'en'" in sql
    assert "values (3)" in sql
