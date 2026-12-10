"""Test tích hợp trên PostgreSQL thật kiểm cô lập quyền giữa interviewer_app và evaluator_app."""

from __future__ import annotations

import os
from uuid import uuid4

import psycopg
import pytest

pytestmark = pytest.mark.db


def _require_env_url(env_name: str) -> str:
    """Đọc URL kết nối database từ biến môi trường hoặc bỏ qua test nếu chưa đặt."""
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        pytest.skip(f"Chưa đặt biến môi trường {env_name}.")
    return raw


def test_interviewer_app_cannot_connect_to_sealed_database() -> None:
    """Role interviewer_app bị từ chối kết nối vào database sealed ở mức PostgreSQL."""
    url = _require_env_url("TEST_DB_API_SEALED_URL")

    with pytest.raises(psycopg.OperationalError) as exc_info:
        psycopg.connect(url)

    assert "permission denied for database" in str(exc_info.value).lower()


def test_interviewer_app_cannot_update_or_delete_jobs() -> None:
    """Role interviewer_app không có quyền UPDATE hoặc DELETE trên bảng jobs."""
    url = _require_env_url("TEST_DB_API_INTERVIEW_URL")

    with psycopg.connect(url) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE jobs SET status = 'done' WHERE false")
        conn.rollback()

        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM jobs WHERE false")
        conn.rollback()


def test_interviewer_app_cannot_update_runtime_config_or_create_table() -> None:
    """Role interviewer_app không được sửa runtime_config và không được tạo bảng mới."""
    url = _require_env_url("TEST_DB_API_INTERVIEW_URL")

    with psycopg.connect(url) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE runtime_config SET accept_new_sessions = false WHERE id = 1")
        conn.rollback()

        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE unauthorized_probe (id int)")
        conn.rollback()


def test_interviewer_app_can_insert_jobs_and_select_runtime_config() -> None:
    """Role interviewer_app đọc được runtime_config và thêm được dòng mới vào jobs."""
    url = _require_env_url("TEST_DB_API_INTERVIEW_URL")
    probe_sid = f"role_probe_{uuid4().hex[:10]}"

    with psycopg.connect(url) as conn:
        try:
            row = conn.execute(
                "SELECT accept_new_sessions, max_active_sessions, llm_fallback_enabled "
                "FROM runtime_config WHERE id = 1"
            ).fetchone()
            assert row is not None

            inserted = conn.execute(
                "INSERT INTO jobs "
                "(kind, session_id, dedupe_key, status, attempts, max_attempts, "
                "run_after, expires_at) "
                "VALUES ('plan', %s, %s, 'queued', 0, 3, now(), now() + interval '1 day') "
                "RETURNING id",
                (probe_sid, f"plan:{probe_sid}"),
            ).fetchone()
            assert inserted is not None
            assert inserted[0] is not None
        finally:
            conn.rollback()


def test_evaluator_app_connects_both_databases_and_sees_schema_migrations_v1() -> None:
    """Role evaluator_app kết nối được cả interview và sealed, thấy schema_migrations version 1."""
    interview_url = _require_env_url("TEST_DB_WORKER_INTERVIEW_URL")
    sealed_url = _require_env_url("TEST_DB_WORKER_SEALED_URL")

    for url in (interview_url, sealed_url):
        with psycopg.connect(url) as conn:
            rows = conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
            versions = [row[0] for row in rows]
            assert 1 in versions
