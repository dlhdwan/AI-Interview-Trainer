"""Test hợp đồng trên PostgreSQL thật cho PostgresSealedStore."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

import pytest
from psycopg_pool import AsyncConnectionPool
from pydantic import SecretStr
from tests.test_bank_sealed_store import (
    check_sealed_delete_rubric,
    check_sealed_expiry_and_set_expiry,
    check_sealed_list_session_ids,
    check_sealed_purge_expired,
    check_sealed_put_get_and_overwrite,
)

from src.adapters.postgres_common import open_pool
from src.adapters.sealed_store import PostgresSealedStore

pytestmark = pytest.mark.db


def _require_worker_sealed_url() -> SecretStr:
    """Đọc URL kết nối database sealed của evaluator_app hoặc bỏ qua nếu chưa đặt."""
    raw = os.environ.get("TEST_DB_WORKER_SEALED_URL", "").strip()
    if not raw:
        pytest.skip("Chưa đặt biến môi trường TEST_DB_WORKER_SEALED_URL.")
    return SecretStr(raw)


def _run_db(coro: Coroutine[Any, Any, Any]) -> Any:
    """Chạy coroutine trên Windows bằng SelectorEventLoop theo yêu cầu của psycopg async."""
    if sys.platform == "win32":
        return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)
    return asyncio.run(coro)


async def _clean_rubrics(pool: AsyncConnectionPool) -> None:
    """Xóa toàn bộ dữ liệu test trong bảng rubrics của database sealed."""
    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute("DELETE FROM rubrics")


async def _with_postgres_sealed_store(
    action: Callable[[PostgresSealedStore], Awaitable[Any]],
) -> Any:
    """Mở pool database sealed, dọn dữ liệu trước/sau test và truyền PostgresSealedStore."""
    url = _require_worker_sealed_url()
    pool = await open_pool(url, min_size=1, max_size=3)
    store = PostgresSealedStore(pool)
    try:
        await _clean_rubrics(pool)
        return await action(store)
    finally:
        await _clean_rubrics(pool)
        await store.close()
        await pool.close()


@pytest.mark.parametrize(
    "contract_check",
    [
        check_sealed_put_get_and_overwrite,
        check_sealed_expiry_and_set_expiry,
        check_sealed_delete_rubric,
        check_sealed_list_session_ids,
        check_sealed_purge_expired,
    ],
)
def test_postgres_sealed_store_contract(contract_check: object) -> None:
    """Tái chạy toàn bộ hợp đồng SealedStore trên PostgreSQL thật."""

    async def _run(store: PostgresSealedStore) -> None:
        await contract_check(store)  # type: ignore[operator]

    _run_db(_with_postgres_sealed_store(_run))
