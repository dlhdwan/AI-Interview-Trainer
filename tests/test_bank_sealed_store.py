"""Test hợp đồng cho SealedStore và kiểm tra adapter InMemorySealedStore."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from src.adapters.sealed_store import InMemorySealedStore, SealedStore
from src.schemas.sealed import (
    ProductThinkingRubric,
    RubricKey,
    RubricTrap,
    SealedRubric,
    TopicRubric,
)

BASE_NOW = datetime(2026, 12, 2, 10, 0, 0, tzinfo=UTC)


def make_sealed_session_id(prefix: str = "sealed") -> str:
    """Sinh session_id ngẫu nhiên hợp lệ theo SESSION_ID_PATTERN."""
    return f"{prefix}_{uuid4().hex[:12]}"


def make_sealed_rubric(
    session_id: str,
    *,
    truth: str = "Fit bộ tiền xử lý trên toàn bộ dữ liệu làm rò rỉ phân phối tập kiểm thử.",
    plan_id: str | None = "1" * 32,
) -> SealedRubric:
    """Tạo SealedRubric giả nhỏ hợp lệ theo validator của schema niêm phong."""
    return SealedRubric(
        session_id=session_id,
        plan_id=plan_id,
        topic_rubrics=[
            TopicRubric(
                topic_id="T1",
                core_technical_truth=truth,
                common_misconceptions_traps=[
                    RubricTrap(
                        trap_id="M1",
                        trap="Chuẩn hóa trước khi chia train/test giúp kết quả ổn định hơn.",
                        penalty=2.5,
                        critical=True,
                    )
                ],
                must_have_keys=[
                    RubricKey(
                        key_id="K1",
                        key="Tách tập huấn luyện và tập kiểm thử trước bước tiền xử lý.",
                        points=5.0,
                    ),
                    RubricKey(
                        key_id="K2",
                        key="Chỉ fit scaler trên tập train rồi transform sang validation/test.",
                        points=5.0,
                    ),
                ],
                provenance="generated",
                source_question_id=None,
            )
        ],
        product_thinking=ProductThinkingRubric(
            criteria=["Gắn chỉ số đánh giá mô hình với bài toán sản phẩm thực tế."]
        ),
    )


# --- Các hàm kiểm tra hợp đồng dùng chung cho InMemorySealedStore và PostgresSealedStore ---


async def check_sealed_put_get_and_overwrite(store: SealedStore) -> None:
    """Hai put_rubric khác plan_id trên cùng session_id không ghi đè nhau; get lấy đúng plan."""
    sid = make_sealed_session_id("put")
    pid_1 = uuid4().hex
    pid_2 = uuid4().hex
    rubric_v1 = make_sealed_rubric(sid, plan_id=pid_1)
    rubric_v2 = make_sealed_rubric(
        sid,
        truth="Rò rỉ dữ liệu khiến độ chính xác offline cao giả tạo so với môi trường thực.",
        plan_id=pid_2,
    )
    exp = BASE_NOW + timedelta(hours=24)

    await store.put_rubric(rubric_v1, expires_at=exp)
    await store.put_rubric(rubric_v2, expires_at=exp + timedelta(hours=1))

    assert await store.get_rubric(sid, plan_id=pid_1, now=BASE_NOW) == rubric_v1
    assert await store.get_rubric(sid, plan_id=pid_2, now=BASE_NOW) == rubric_v2
    assert await store.get_rubric(sid, plan_id=uuid4().hex, now=BASE_NOW) is None
    assert (
        await store.get_rubric(make_sealed_session_id("missing"), plan_id=pid_1, now=BASE_NOW)
        is None
    )


async def check_sealed_expiry_and_set_expiry(store: SealedStore) -> None:
    """Rubric hết hạn trả None; set_expiry gia hạn được và đọc lại bình thường."""
    sid = make_sealed_session_id("exp")
    pid = uuid4().hex
    rubric = make_sealed_rubric(sid, plan_id=pid)
    exp_short = BASE_NOW + timedelta(minutes=10)

    await store.put_rubric(rubric, expires_at=exp_short)
    assert await store.get_rubric(sid, plan_id=pid, now=exp_short - timedelta(seconds=1)) == rubric
    assert await store.get_rubric(sid, plan_id=pid, now=exp_short) is None
    assert await store.get_rubric(sid, plan_id=pid, now=exp_short + timedelta(seconds=1)) is None

    exp_extended = BASE_NOW + timedelta(hours=5)
    await store.set_expiry(sid, expires_at=exp_extended)
    assert await store.get_rubric(sid, plan_id=pid, now=exp_short + timedelta(minutes=30)) == rubric


async def check_sealed_delete_rubric(store: SealedStore) -> None:
    """delete_rubric theo only_plan_id chỉ xóa plan đó; không truyền thì xóa hết session_id."""
    sid = make_sealed_session_id("del")
    pid_1 = uuid4().hex
    pid_2 = uuid4().hex
    rubric_1 = make_sealed_rubric(sid, plan_id=pid_1)
    rubric_2 = make_sealed_rubric(
        sid,
        truth="Rubric của plan thắng cuộc phải còn nguyên khi plan thua tự dọn.",
        plan_id=pid_2,
    )
    exp = BASE_NOW + timedelta(hours=1)
    await store.put_rubric(rubric_1, expires_at=exp)
    await store.put_rubric(rubric_2, expires_at=exp)

    assert await store.delete_rubric(sid, only_plan_id=pid_1) is True
    assert await store.get_rubric(sid, plan_id=pid_1, now=BASE_NOW) is None
    assert await store.get_rubric(sid, plan_id=pid_2, now=BASE_NOW) == rubric_2
    assert await store.delete_rubric(sid, only_plan_id=pid_1) is False

    assert await store.delete_rubric(sid) is True
    assert await store.get_rubric(sid, plan_id=pid_2, now=BASE_NOW) is None
    assert await store.delete_rubric(sid) is False


async def check_sealed_list_session_ids(store: SealedStore) -> None:
    """list_session_ids trả đúng session_id đã lưu (không lặp khi nhiều plan) và theo limit."""
    ids = [make_sealed_session_id(f"list_{i}") for i in range(3)]
    exp = BASE_NOW + timedelta(hours=2)
    for sid in ids:
        await store.put_rubric(make_sealed_rubric(sid, plan_id=uuid4().hex), expires_at=exp)
    await store.put_rubric(make_sealed_rubric(ids[0], plan_id=uuid4().hex), expires_at=exp)

    all_ids = await store.list_session_ids(limit=20)
    assert set(ids).issubset(set(all_ids))
    assert len(all_ids) == len(set(all_ids))

    limited = await store.list_session_ids(limit=2)
    assert len(limited) == 2
    assert set(limited).issubset(set(all_ids))


async def check_sealed_purge_expired(store: SealedStore) -> None:
    """purge_expired chỉ xóa rubric hết hạn và giữ nguyên rubric còn hạn."""
    expired_sid = make_sealed_session_id("old")
    fresh_sid = make_sealed_session_id("new")
    exp_pid = uuid4().hex
    fresh_pid = uuid4().hex

    await store.put_rubric(
        make_sealed_rubric(expired_sid, plan_id=exp_pid),
        expires_at=BASE_NOW - timedelta(minutes=5),
    )
    await store.put_rubric(
        make_sealed_rubric(fresh_sid, plan_id=fresh_pid),
        expires_at=BASE_NOW + timedelta(hours=6),
    )

    purged = await store.purge_expired(now=BASE_NOW)
    assert purged is not None
    assert purged >= 1

    assert (
        await store.get_rubric(expired_sid, plan_id=exp_pid, now=BASE_NOW - timedelta(hours=1))
        is None
    )
    assert await store.get_rubric(fresh_sid, plan_id=fresh_pid, now=BASE_NOW) is not None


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
def test_in_memory_sealed_store_contract(contract_check: object) -> None:
    """Chạy toàn bộ bộ kiểm tra hợp đồng trên InMemorySealedStore."""
    store = InMemorySealedStore()

    async def _run() -> None:
        try:
            await contract_check(store)  # type: ignore[operator]
        finally:
            await store.close()

    asyncio.run(_run())


def test_in_memory_sealed_store_usable_across_multiple_asyncio_runs() -> None:
    """Cùng một InMemorySealedStore hoạt động bình thường qua nhiều asyncio.run liên tiếp."""
    store = InMemorySealedStore()
    sid = make_sealed_session_id("loop")
    rubric = make_sealed_rubric(sid)

    async def _put() -> None:
        await store.put_rubric(rubric, expires_at=BASE_NOW + timedelta(hours=2))

    async def _get() -> SealedRubric | None:
        return await store.get_rubric(
            sid, plan_id=rubric.plan_id, now=BASE_NOW + timedelta(minutes=1)
        )

    asyncio.run(_put())
    loaded = asyncio.run(_get())
    assert loaded == rubric
