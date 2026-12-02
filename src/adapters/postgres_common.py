"""Tiện ích dùng chung cho các adapter PostgreSQL: mở pool, bọc lỗi driver, thêm job.

Lưu ý cho Windows: `psycopg` async không chạy trên event loop mặc định (Proactor). Nơi chạy
tiến trình phải dùng `asyncio.SelectorEventLoop` (ví dụ `asyncio.run(..., loop_factory=
asyncio.SelectorEventLoop)`). Trên Linux (container) không cần làm gì thêm.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

import psycopg
from psycopg import AsyncCursor
from psycopg_pool import AsyncConnectionPool
from pydantic import SecretStr

from src.core.errors import StorageError
from src.ports.task_queue import JobRequest

logger = logging.getLogger(__name__)

_STORAGE_MESSAGE = "Không truy cập được kho lưu trữ lúc này, vui lòng thử lại sau."
_POOL_OPEN_TIMEOUT_SECONDS = 10.0

_INSERT_JOB_SQL = """
INSERT INTO jobs (kind, session_id, dedupe_key, status, attempts, max_attempts, run_after,
                  expires_at)
VALUES (%s, %s, %s, 'queued', 0, %s, %s, %s)
ON CONFLICT (dedupe_key) DO NOTHING
"""


@asynccontextmanager
async def db_errors() -> AsyncIterator[None]:
    """Bọc mọi lỗi driver `psycopg.Error` thành `StorageError` với thông báo chung.

    Giữ lỗi gốc ở `__cause__` để debug, nhưng câu SQL, tham số và nội dung lỗi của driver không
    được đưa vào log hay thông báo gửi cho client (chỉ ghi tên lớp lỗi).
    """
    try:
        yield
    except psycopg.Error as exc:
        logger.error(
            "Lỗi kho lưu trữ.", extra={"event": "storage_error", "error_code": type(exc).__name__}
        )
        raise StorageError(_STORAGE_MESSAGE) from exc


async def open_pool(url: SecretStr, *, min_size: int, max_size: int) -> AsyncConnectionPool:
    """Mở pool kết nối async tới PostgreSQL và chờ kết nối đầu tiên thành công.

    Mọi kết nối dùng múi giờ UTC. Lỗi kết nối được bọc thành `StorageError`.
    """
    pool = AsyncConnectionPool(
        url.get_secret_value(),
        min_size=min_size,
        max_size=max_size,
        open=False,
        check=AsyncConnectionPool.check_connection,
        kwargs={"options": "-c timezone=UTC"},
    )
    try:
        async with db_errors():
            await pool.open(wait=True, timeout=_POOL_OPEN_TIMEOUT_SECONDS)
    except StorageError:
        await pool.close()
        raise
    return pool


async def insert_job(
    cur: AsyncCursor,
    job: JobRequest,
    *,
    max_attempts: int,
    run_after: datetime,
    expires_at: datetime,
) -> bool:
    """Thêm job vào bảng `jobs` bằng cursor đang mở (cùng transaction với nơi gọi).

    Trả `False` nếu đã có job cùng `dedupe_key` (không ghi gì).
    """
    await cur.execute(
        _INSERT_JOB_SQL,
        (job.kind, job.session_id, job.dedupe_key, max_attempts, run_after, expires_at),
    )
    return cur.rowcount > 0
