"""Test hợp đồng và tranh chấp đồng thời trên PostgreSQL thật cho SessionStore và TaskQueue."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable, Coroutine
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool
from pydantic import SecretStr
from tests.test_store_contract import (
    BASE_NOW,
    DEFAULT_TTL,
    check_add_feedback,
    check_complete_with_report,
    check_count_active,
    check_create_get_and_conflict,
    check_delete_with_purge_job,
    check_existing_session_ids,
    check_get_and_get_report_return_none_when_expired,
    check_hr_language_round_trip,
    check_increment_rate_limit,
    check_mark_failed,
    check_purge_expired,
    check_release_rate_limit,
    check_task_queue_lifecycle,
    check_turns_round_trip,
    check_update_optimistic_lock_and_not_found,
    make_public_plan,
    make_session_id,
    make_session_record,
)

from scripts._fake_interview import SAMPLE_CV_PROJECT, SAMPLE_CV_SKILLS, SAMPLE_CV_TEX
from src.adapters.fake_llm import FakeLLM
from src.adapters.postgres_common import open_pool
from src.adapters.postgres_session_store import PostgresSessionStore
from src.adapters.postgres_task_queue import PostgresTaskQueue
from src.agent2_interviewer.interviewer import Interviewer
from src.api.deps import ApiDeps
from src.api.main import create_app
from src.api.routes import sessions as sessions_route
from src.core.config import Settings
from src.core.errors import SessionConflictError
from src.intake.cv_extractor import CvExtraction
from src.interview_flow import FlowLimits
from src.ports.task_queue import Job, JobRequest

pytestmark = pytest.mark.db


def _require_worker_interview_url() -> SecretStr:
    """Đọc URL kết nối database interview của evaluator_app hoặc bỏ qua nếu chưa đặt."""
    raw = os.environ.get("TEST_DB_WORKER_INTERVIEW_URL", "").strip()
    if not raw:
        pytest.skip("Chưa đặt biến môi trường TEST_DB_WORKER_INTERVIEW_URL.")
    return SecretStr(raw)


def _require_owner_interview_url() -> SecretStr:
    """Đọc URL kết nối database interview của role chủ sở hữu hoặc bỏ qua nếu chưa đặt."""
    raw = os.environ.get("TEST_DB_OWNER_INTERVIEW_URL", "").strip()
    if not raw:
        pytest.skip("Chưa đặt biến môi trường TEST_DB_OWNER_INTERVIEW_URL.")
    return SecretStr(raw)


async def _set_max_active_sessions(owner_url: SecretStr, value: int) -> None:
    """Cập nhật max_active_sessions trong runtime_config qua kết nối chủ sở hữu."""
    async with (
        await psycopg.AsyncConnection.connect(owner_url.get_secret_value()) as conn,
        conn.cursor() as cur,
    ):
        await cur.execute(
            "UPDATE runtime_config SET max_active_sessions = %s WHERE id = 1",
            (value,),
        )


def _run_db(coro: Coroutine[Any, Any, Any]) -> Any:
    """Chạy coroutine trên Windows bằng SelectorEventLoop theo yêu cầu của psycopg async."""
    if sys.platform == "win32":
        return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)
    return asyncio.run(coro)


async def _clean_interview_tables(pool: AsyncConnectionPool) -> None:
    """Dọn dữ liệu test trong các bảng phiên, giữ nguyên runtime_config và schema_migrations."""
    tables = ("reports", "turns", "sessions", "jobs", "rate_limits", "feedback")
    async with pool.connection() as conn, conn.cursor() as cur:
        for table in tables:
            await cur.execute(f"DELETE FROM {table}")


async def _with_postgres_stores(
    action: Callable[
        [PostgresSessionStore, PostgresTaskQueue, AsyncConnectionPool], Awaitable[Any]
    ],
) -> Any:
    """Mở pool, dọn bảng trước/sau mỗi test và truyền cặp adapter PostgreSQL cho hàm kiểm tra."""
    url = _require_worker_interview_url()
    pool = await open_pool(url, min_size=2, max_size=5)
    store = PostgresSessionStore(pool, job_max_attempts=3, job_ttl=DEFAULT_TTL)
    queue = PostgresTaskQueue(pool, max_attempts=3)
    try:
        await _clean_interview_tables(pool)
        return await action(store, queue, pool)
    finally:
        await _clean_interview_tables(pool)
        await store.close()
        await queue.close()
        await pool.close()


@pytest.mark.parametrize(
    "contract_check",
    [
        check_create_get_and_conflict,
        check_update_optimistic_lock_and_not_found,
        check_turns_round_trip,
        check_get_and_get_report_return_none_when_expired,
        check_mark_failed,
        check_complete_with_report,
        check_delete_with_purge_job,
        check_count_active,
        check_increment_rate_limit,
        check_release_rate_limit,
        check_add_feedback,
        check_purge_expired,
        check_existing_session_ids,
        check_hr_language_round_trip,
        check_task_queue_lifecycle,
    ],
)
def test_postgres_store_contract(contract_check: object) -> None:
    """Tái chạy toàn bộ hợp đồng SessionStore và TaskQueue trên PostgreSQL thật."""

    async def _run(
        store: PostgresSessionStore,
        queue: PostgresTaskQueue,
        pool: AsyncConnectionPool,
    ) -> None:
        _ = pool
        await contract_check(store, queue)  # type: ignore[operator]

    _run_db(_with_postgres_stores(_run))


def test_db_get_runtime_config_returns_default_row() -> None:
    """get_runtime_config trả cấu hình mặc định từ migration 001_init.sql."""

    async def _run(
        store: PostgresSessionStore,
        queue: PostgresTaskQueue,
        pool: AsyncConnectionPool,
    ) -> None:
        _ = (queue, pool)
        cfg = await store.get_runtime_config()
        assert cfg is not None
        assert cfg.accept_new_sessions is True
        assert cfg.max_active_sessions == 20
        assert cfg.llm_fallback_enabled is False

    _run_db(_with_postgres_stores(_run))


def test_db_concurrent_update_only_one_succeeds() -> None:
    """Hai update cùng expected_version: một bên thành công, bên kia concurrent_update."""

    async def _run(
        store: PostgresSessionStore,
        queue: PostgresTaskQueue,
        pool: AsyncConnectionPool,
    ) -> None:
        _ = (queue, pool)
        sid = make_session_id("race_upd")
        await store.create(
            make_session_record(sid, status="planning", now=BASE_NOW),
            job=JobRequest(kind="plan", session_id=sid),
        )
        plan = make_public_plan()
        t1 = BASE_NOW + timedelta(seconds=10)

        results = await asyncio.gather(
            store.update(
                sid,
                expected_version=0,
                now=t1,
                expires_at=t1 + DEFAULT_TTL,
                status="ready",
                plan=plan,
            ),
            store.update(
                sid,
                expected_version=0,
                now=t1,
                expires_at=t1 + DEFAULT_TTL,
                status="ready",
                plan=plan,
            ),
            return_exceptions=True,
        )

        successes = [item for item in results if not isinstance(item, BaseException)]
        conflicts = [item for item in results if isinstance(item, SessionConflictError)]
        assert len(successes) == 1
        assert successes[0].version == 1
        assert len(conflicts) == 1
        assert conflicts[0].code == "concurrent_update"

    _run_db(_with_postgres_stores(_run))


def test_db_concurrent_claim_returns_distinct_jobs() -> None:
    """Hai worker claim song song nhận hai job khác nhau, không bao giờ trùng một job."""

    async def _run(
        store: PostgresSessionStore,
        queue: PostgresTaskQueue,
        pool: AsyncConnectionPool,
    ) -> None:
        _ = (store, pool)
        sid_1 = make_session_id("race_j1")
        sid_2 = make_session_id("race_j2")
        await queue.enqueue(
            JobRequest(kind="plan", session_id=sid_1),
            now=BASE_NOW,
            expires_at=BASE_NOW + DEFAULT_TTL,
        )
        await queue.enqueue(
            JobRequest(kind="score", session_id=sid_2),
            now=BASE_NOW,
            expires_at=BASE_NOW + DEFAULT_TTL,
        )

        first, second = await asyncio.gather(
            queue.claim(worker_id="w_a", now=BASE_NOW + timedelta(seconds=1)),
            queue.claim(worker_id="w_b", now=BASE_NOW + timedelta(seconds=1)),
        )
        assert first is not None
        assert second is not None
        assert first.job_id != second.job_id
        assert {first.session_id, second.session_id} == {sid_1, sid_2}

        # Chỉ còn 1 job mới: một bên nhận Job, bên còn lại nhận None.
        sid_3 = make_session_id("race_j3")
        await queue.enqueue(
            JobRequest(kind="purge", session_id=sid_3),
            now=BASE_NOW,
            expires_at=BASE_NOW + DEFAULT_TTL,
        )
        c1, c2 = await asyncio.gather(
            queue.claim(worker_id="w_a", now=BASE_NOW + timedelta(seconds=2)),
            queue.claim(worker_id="w_b", now=BASE_NOW + timedelta(seconds=2)),
        )
        claimed_jobs = [item for item in (c1, c2) if isinstance(item, Job)]
        none_results = [item for item in (c1, c2) if item is None]
        assert len(claimed_jobs) == 1
        assert claimed_jobs[0].session_id == sid_3
        assert len(none_results) == 1

    _run_db(_with_postgres_stores(_run))


def test_db_concurrent_purge_expired_no_double_count() -> None:
    """Hai lời gọi purge_expired song song không đếm trùng cùng một dòng đã xóa."""

    async def _run(
        store: PostgresSessionStore,
        queue: PostgresTaskQueue,
        pool: AsyncConnectionPool,
    ) -> None:
        _ = queue
        expired_1 = make_session_id("race_p1")
        expired_2 = make_session_id("race_p2")
        fresh = make_session_id("race_pf")

        expired_at = BASE_NOW - timedelta(minutes=5)
        for sid in (expired_1, expired_2):
            await store.create(
                make_session_record(sid, now=BASE_NOW - timedelta(hours=2), expires_at=expired_at),
                job=JobRequest(kind="plan", session_id=sid),
            )
        await store.create(
            make_session_record(fresh, now=BASE_NOW, expires_at=BASE_NOW + timedelta(hours=5)),
            job=JobRequest(kind="plan", session_id=fresh),
        )
        async with pool.connection() as conn, conn.cursor() as cur:
            await cur.execute("DELETE FROM jobs")

        res_a, res_b = await asyncio.gather(
            store.purge_expired(now=BASE_NOW),
            store.purge_expired(now=BASE_NOW),
        )
        counts = [item for item in (res_a, res_b) if item is not None]
        assert len(counts) >= 1
        assert sum(counts) == 2
        assert await store.existing_session_ids([expired_1, expired_2, fresh]) == {fresh}

    _run_db(_with_postgres_stores(_run))


def test_db_create_session_burst_never_exceeds_max_active_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Burst 8 request tạo phiên trên PostgreSQL thật không vượt quá max_active_sessions=3."""
    httpx = pytest.importorskip("httpx")
    orig_build = sessions_route.build_candidate_input

    async def _slow_build(*args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(0.02)
        return await orig_build(*args, **kwargs)

    monkeypatch.setattr(sessions_route, "build_candidate_input", _slow_build)

    async def _run() -> None:
        url = _require_worker_interview_url()
        owner_url = _require_owner_interview_url()
        pool = await open_pool(url, min_size=2, max_size=12)
        store = PostgresSessionStore(pool, job_max_attempts=3, job_ttl=DEFAULT_TTL)
        cfg = Settings(
            _env_file=None,
            allowed_origins=["http://localhost:8080"],
            cookie_secure=False,
            rate_limit_ip_salt=SecretStr("x" * 16),
            embedding_provider="fake",
            sessions_per_ip_per_hour=50,
        )
        llm = FakeLLM(
            structured_responses={
                CvExtraction: [CvExtraction(projects=[SAMPLE_CV_PROJECT], skills=SAMPLE_CV_SKILLS)]
                * 10
            }
        )
        deps = ApiDeps(
            settings=cfg,
            sessions=store,
            llm=llm,
            stt=None,
            interviewer=Interviewer(llm, limits=FlowLimits.from_settings(cfg), settings=cfg),
            clock=lambda: BASE_NOW,
        )
        app = create_app(deps)
        updated_runtime_config = False
        try:
            await _clean_interview_tables(pool)
            await _set_max_active_sessions(owner_url, 3)
            updated_runtime_config = True

            payload = {
                "jd": (
                    "Tuyển thực tập sinh AI/ML: nắm vững kiểm soát data leakage, "
                    "PyTorch và pipeline RAG."
                ),
                "technical_language": "vi",
                "consent": "true",
            }
            transport = httpx.ASGITransport(app=app)
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
            ):
                responses = await asyncio.gather(
                    *[
                        client.post(
                            "/api/v1/sessions",
                            data=payload,
                            files={"cv": ("cv.tex", SAMPLE_CV_TEX, "text/plain")},
                            headers={"Origin": "http://localhost:8080"},
                        )
                        for _ in range(8)
                    ]
                )
            ok = [r for r in responses if r.status_code == 202]
            full = [r for r in responses if r.status_code == 503]
            assert len(ok) == 3
            assert len(full) == 5
            for r in full:
                assert r.json()["error"]["code"] == "waiting_room_full"
            active = await store.count_active(
                active_since=BASE_NOW - timedelta(minutes=cfg.waiting_room_activity_minutes)
            )
            assert active == 3
        finally:
            try:
                if updated_runtime_config:
                    await _set_max_active_sessions(owner_url, 20)
                await _clean_interview_tables(pool)
            finally:
                await store.close()
                await pool.close()

    _run_db(_run())
