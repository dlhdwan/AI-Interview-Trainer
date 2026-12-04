"""Cổng và adapter của database `sealed`: nơi duy nhất lưu rubric niêm phong.

VÙNG NIÊM PHONG: chỉ `src/agent1_evaluator/`, `src/worker/` và các test `tests/test_bank_*.py`
được import module này (luật ruff TID251). `interviewer`, Agent 2 và `src/interview_flow.py`
tuyệt đối không import. Cổng `SealedStore` nằm ở đây (không nằm ở `src/ports/`) vì nó dùng kiểu
`SealedRubric`, mà `src/ports/` không được import `src.schemas.sealed`.

Không log nội dung rubric. Lỗi kho lưu trữ raise `StorageError` với thông báo chung.
"""

import threading
from datetime import datetime
from typing import Any, Protocol

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from src.adapters.postgres_common import db_errors
from src.schemas.sealed import SealedRubric

# Khóa advisory để nhiều worker không quét dọn trùng nhau.
_PURGE_LOCK_KEY = 7_301_002


class SealedStore(Protocol):
    """Cổng lưu rubric niêm phong theo phiên.

    Mỗi lần lập kế hoạch có một dòng riêng khóa bằng `(session_id, plan_id)` (`plan_id` là chuỗi
    rỗng khi rubric không có `plan_id`, tức dữ liệu cũ), nên hai worker lập kế hoạch cùng lúc
    không ghi đè rubric của nhau.
    """

    async def put_rubric(self, rubric: SealedRubric, *, expires_at: datetime) -> None:
        """Lưu rubric ở dòng `(session_id, plan_id)`; chỉ ghi đè dòng cùng `plan_id`."""
        ...

    async def get_rubric(
        self, session_id: str, *, now: datetime, plan_id: str | None = None
    ) -> SealedRubric | None:
        """Đọc rubric. Trả `None` nếu không có hoặc `expires_at <= now`.

        Có `plan_id` thì lấy đúng dòng của kế hoạch đó; không có thì lấy dòng mới nhất của phiên.
        """
        ...

    async def set_expiry(self, session_id: str, *, expires_at: datetime) -> None:
        """Đặt lại hạn của mọi rubric của phiên (không làm gì nếu không có rubric)."""
        ...

    async def delete_rubric(self, session_id: str, *, only_plan_id: str | None = None) -> bool:
        """Xóa rubric của phiên. Trả `True` nếu có xóa.

        Không có `only_plan_id` thì xóa mọi dòng của phiên (purge, xóa phiên). Có thì chỉ xóa
        dòng của kế hoạch đó (lần lập kế hoạch thua cuộc không được xóa rubric của lần thắng).
        """
        ...

    async def delete_other_plans(self, session_id: str, *, keep_plan_id: str) -> int:
        """Xóa mọi dòng của phiên trừ `keep_plan_id`. Trả số dòng đã xóa."""
        ...

    async def list_session_ids(self, *, limit: int) -> list[str]:
        """Liệt kê tối đa `limit` session_id đang có rubric (để quét rubric mồ côi)."""
        ...

    async def purge_expired(self, *, now: datetime) -> int | None:
        """Xóa rubric có `expires_at < now`. Trả số dòng, `None` nếu nơi khác đang dọn."""
        ...

    async def close(self) -> None:
        """Giải phóng tài nguyên của adapter."""
        ...


class PostgresSealedStore(SealedStore):
    """Rubric trên PostgreSQL, database `sealed` (chỉ role `evaluator_app` kết nối được)."""

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def put_rubric(self, rubric: SealedRubric, *, expires_at: datetime) -> None:
        async with db_errors(), self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO rubrics (session_id, plan_id, rubric, schema_version, expires_at) "
                "VALUES (%s, %s, %s, %s, %s) "
                "ON CONFLICT (session_id, plan_id) DO UPDATE SET rubric = EXCLUDED.rubric, "
                "schema_version = EXCLUDED.schema_version, expires_at = EXCLUDED.expires_at",
                (
                    rubric.session_id,
                    rubric.plan_id or "",
                    Jsonb(rubric.model_dump(mode="json")),
                    rubric.schema_version,
                    expires_at,
                ),
            )

    async def get_rubric(
        self, session_id: str, *, now: datetime, plan_id: str | None = None
    ) -> SealedRubric | None:
        async with (
            db_errors(),
            self._pool.connection() as conn,
            conn.cursor(row_factory=dict_row) as cur,
        ):
            if plan_id is None:
                await cur.execute(
                    "SELECT rubric FROM rubrics WHERE session_id = %s AND expires_at > %s "
                    "ORDER BY created_at DESC, plan_id DESC LIMIT 1",
                    (session_id, now),
                )
            else:
                await cur.execute(
                    "SELECT rubric FROM rubrics "
                    "WHERE session_id = %s AND plan_id = %s AND expires_at > %s",
                    (session_id, plan_id, now),
                )
            row = await cur.fetchone()
        return None if row is None else SealedRubric.model_validate(row["rubric"])

    async def set_expiry(self, session_id: str, *, expires_at: datetime) -> None:
        async with db_errors(), self._pool.connection() as conn:
            await conn.execute(
                "UPDATE rubrics SET expires_at = %s WHERE session_id = %s",
                (expires_at, session_id),
            )

    async def delete_rubric(self, session_id: str, *, only_plan_id: str | None = None) -> bool:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            if only_plan_id is None:
                await cur.execute("DELETE FROM rubrics WHERE session_id = %s", (session_id,))
            else:
                await cur.execute(
                    "DELETE FROM rubrics WHERE session_id = %s AND plan_id = %s",
                    (session_id, only_plan_id),
                )
            return cur.rowcount > 0

    async def delete_other_plans(self, session_id: str, *, keep_plan_id: str) -> int:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM rubrics WHERE session_id = %s AND plan_id <> %s",
                (session_id, keep_plan_id),
            )
            return cur.rowcount

    async def list_session_ids(self, *, limit: int) -> list[str]:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "SELECT session_id FROM rubrics GROUP BY session_id "
                "ORDER BY min(created_at), session_id LIMIT %s",
                (limit,),
            )
            return [row[0] for row in await cur.fetchall()]

    async def purge_expired(self, *, now: datetime) -> int | None:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute("SELECT pg_try_advisory_xact_lock(%s)", (_PURGE_LOCK_KEY,))
            locked = await cur.fetchone()
            if locked is None or not locked[0]:
                return None
            await cur.execute("DELETE FROM rubrics WHERE expires_at < %s", (now,))
            return cur.rowcount

    async def close(self) -> None:
        """Đóng pool đã được truyền vào."""
        await self._pool.close()


class InMemorySealedStore(SealedStore):
    """Kho rubric trong bộ nhớ, CHỈ DÙNG CHO TEST (không dùng cho sản phẩm).

    Lưu bản `model_dump(mode="json")` rồi validate lại khi đọc, giống PostgreSQL. Dùng
    `threading.Lock` (không dùng `asyncio.Lock`) để chạy được xen giữa nhiều event loop.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Khóa (session_id, plan_id) như PostgreSQL; số thứ tự thay cho `created_at` khi xếp
        # "mới nhất". Giá trị: (bản JSON, hạn, số thứ tự).
        self._items: dict[tuple[str, str], tuple[dict[str, Any], datetime, int]] = {}
        self._seq = 0

    async def put_rubric(self, rubric: SealedRubric, *, expires_at: datetime) -> None:
        key = (rubric.session_id, rubric.plan_id or "")
        with self._lock:
            existing = self._items.get(key)
            if existing is None:
                self._seq += 1
                seq = self._seq
            else:
                seq = existing[2]
            self._items[key] = (rubric.model_dump(mode="json"), expires_at, seq)

    async def get_rubric(
        self, session_id: str, *, now: datetime, plan_id: str | None = None
    ) -> SealedRubric | None:
        with self._lock:
            if plan_id is not None:
                item = self._items.get((session_id, plan_id))
            else:
                rows = [row for (sid, _), row in self._items.items() if sid == session_id]
                item = max(rows, key=lambda row: row[2]) if rows else None
        if item is None or item[1] <= now:
            return None
        return SealedRubric.model_validate(item[0])

    async def set_expiry(self, session_id: str, *, expires_at: datetime) -> None:
        with self._lock:
            for key, (data, _, seq) in list(self._items.items()):
                if key[0] == session_id:
                    self._items[key] = (data, expires_at, seq)

    async def delete_rubric(self, session_id: str, *, only_plan_id: str | None = None) -> bool:
        with self._lock:
            keys = [
                key
                for key in self._items
                if key[0] == session_id and (only_plan_id is None or key[1] == only_plan_id)
            ]
            for key in keys:
                del self._items[key]
            return bool(keys)

    async def delete_other_plans(self, session_id: str, *, keep_plan_id: str) -> int:
        with self._lock:
            keys = [key for key in self._items if key[0] == session_id and key[1] != keep_plan_id]
            for key in keys:
                del self._items[key]
            return len(keys)

    async def list_session_ids(self, *, limit: int) -> list[str]:
        with self._lock:
            ordered = sorted(self._items.items(), key=lambda item: item[1][2])
            return list(dict.fromkeys(key[0] for key, _ in ordered))[:limit]

    async def purge_expired(self, *, now: datetime) -> int | None:
        with self._lock:
            expired = [key for key, (_, exp, _) in self._items.items() if exp < now]
            for key in expired:
                del self._items[key]
            return len(expired)

    async def close(self) -> None:
        return None
