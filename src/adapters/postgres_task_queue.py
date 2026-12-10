"""Adapter PostgreSQL cho `TaskQueue`: hàng đợi job dựa trên bảng `jobs`.

Bảng `jobs` không chứa nội dung, chỉ loại việc và ID phiên. `claim` dùng `FOR UPDATE SKIP LOCKED`
nên nhiều worker lấy job song song mà không giẫm chân nhau.
"""

from datetime import datetime

from psycopg_pool import AsyncConnectionPool

from src.adapters.postgres_common import db_errors, insert_job
from src.ports.task_queue import Job, JobRequest, TaskQueue

_CLAIM_SQL = """
UPDATE jobs
   SET status = 'running', locked_at = %s, locked_by = %s, attempts = attempts + 1
 WHERE id = (SELECT id FROM jobs
              WHERE status = 'queued' AND run_after <= %s
              ORDER BY run_after, created_at, id
              FOR UPDATE SKIP LOCKED
              LIMIT 1)
RETURNING id, kind, session_id, attempts, max_attempts
"""

_RELEASE_SQL = """
UPDATE jobs
   SET status = %s, locked_at = NULL, locked_by = NULL,
       run_after = COALESCE(%s, run_after), last_error_code = COALESCE(%s, last_error_code)
 WHERE id = %s::uuid
"""

_HEARTBEAT_SQL = """
UPDATE jobs SET locked_at = %s WHERE id = %s::uuid AND status = 'running'
"""

_REQUEUE_STALE_SQL = """
UPDATE jobs
   SET status = 'queued', locked_at = NULL, locked_by = NULL
 WHERE status = 'running' AND locked_at < %s
"""


class PostgresTaskQueue(TaskQueue):
    """Hàng đợi job trên PostgreSQL, dùng cho `evaluator` (và `enqueue` độc lập)."""

    def __init__(self, pool: AsyncConnectionPool, *, max_attempts: int) -> None:
        self._pool = pool
        self._max_attempts = max_attempts

    async def enqueue(self, job: JobRequest, *, now: datetime, expires_at: datetime) -> bool:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            return await insert_job(
                cur,
                job,
                max_attempts=self._max_attempts,
                run_after=now,
                expires_at=expires_at,
            )

    async def claim(self, *, worker_id: str, now: datetime) -> Job | None:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(_CLAIM_SQL, (now, worker_id, now))
            row = await cur.fetchone()
        if row is None:
            return None
        job_id, kind, session_id, attempts, max_attempts = row
        return Job(
            job_id=str(job_id),
            kind=kind,
            session_id=session_id,
            attempts=attempts,
            max_attempts=max_attempts,
        )

    async def complete(self, job_id: str) -> None:
        await self._release(job_id, "done", run_after=None, error_code=None)

    async def retry_later(self, job_id: str, *, run_after: datetime, error_code: str) -> None:
        await self._release(job_id, "queued", run_after=run_after, error_code=error_code)

    async def fail(self, job_id: str, *, error_code: str) -> None:
        await self._release(job_id, "failed", run_after=None, error_code=error_code)

    async def _release(
        self, job_id: str, status: str, *, run_after: datetime | None, error_code: str | None
    ) -> None:
        """Nhả khóa job và đặt trạng thái mới (done, queued hoặc failed)."""
        async with db_errors(), self._pool.connection() as conn:
            await conn.execute(_RELEASE_SQL, (status, run_after, error_code, job_id))

    async def last_error_code(self, job_id: str) -> str | None:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute("SELECT last_error_code FROM jobs WHERE id = %s::uuid", (job_id,))
            row = await cur.fetchone()
        return None if row is None else row[0]

    async def heartbeat(self, job_id: str, *, now: datetime) -> bool:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(_HEARTBEAT_SQL, (now, job_id))
            return cur.rowcount > 0

    async def requeue_stale(self, *, locked_before: datetime) -> int:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(_REQUEUE_STALE_SQL, (locked_before,))
            return cur.rowcount

    async def close(self) -> None:
        """Đóng pool đã được truyền vào (pool dùng chung thì đóng nhiều lần vẫn vô hại)."""
        await self._pool.close()
