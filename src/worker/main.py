"""Vòng chạy của dịch vụ `evaluator`: lấy job, chạy song song, dọn định kỳ. Không mở cổng HTTP."""

import asyncio
import logging
import signal
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from src.adapters.embedding_factory import build_embedding_client
from src.adapters.llm_factory import build_llm_client
from src.adapters.postgres_common import open_pool
from src.adapters.postgres_session_store import PostgresSessionStore
from src.adapters.postgres_task_queue import PostgresTaskQueue
from src.adapters.sealed_store import PostgresSealedStore
from src.adapters.task_notifier_factory import build_task_notifier
from src.agent1_evaluator.bank_validation import load_probing_bank
from src.agent1_evaluator.retriever import load_retriever
from src.core.config import Settings, get_settings
from src.core.errors import AppError, ConfigurationError
from src.core.logging import configure_logging
from src.ports.embedding import EmbeddingClient
from src.ports.task_queue import Job
from src.schemas.public import ProbingPatternBank
from src.worker.handlers import WorkerDeps, run_job

logger = logging.getLogger(__name__)

_ORPHAN_SCAN_LIMIT: Final = 1000
_REQUEUE_INTERVAL_SECONDS: Final = 60.0
_LIVENESS_INTERVAL_SECONDS: Final = 10.0


@dataclass(frozen=True)
class SweepStats:
    """Số liệu một lần dọn dẹp (`None` là không giành được khóa dọn của worker khác)."""

    sessions_purged: int | None
    rubrics_purged: int | None
    orphans_deleted: int
    stale_requeued: int


async def process_one(deps: WorkerDeps) -> bool:
    """Lấy một job đến hạn và chạy; trả `False` nếu hàng đợi rỗng."""
    job = await deps.queue.claim(worker_id=deps.worker_id, now=deps.clock())
    if job is None:
        return False
    await run_job(job, deps)
    return True


async def drain(deps: WorkerDeps, *, max_jobs: int = 100) -> int:
    """Chạy tuần tự các job đến hạn tới khi hàng đợi rỗng (dùng cho test); trả số job đã chạy."""
    processed = 0
    while processed < max_jobs and await process_one(deps):
        processed += 1
    return processed


async def _delete_orphan_rubrics(deps: WorkerDeps) -> int:
    """Xóa rubric không còn phiên tương ứng ở database phiên."""
    session_ids = await deps.sealed.list_session_ids(limit=_ORPHAN_SCAN_LIMIT)
    if not session_ids:
        return 0
    alive = await deps.sessions.existing_session_ids(session_ids)
    deleted = 0
    for session_id in session_ids:
        if session_id not in alive and await deps.sealed.delete_rubric(session_id):
            deleted += 1
    return deleted


async def sweep(deps: WorkerDeps) -> SweepStats:
    """Dọn dữ liệu hết hạn ở cả hai database, rubric mồ côi và đặt lại job `running` bị treo."""
    now = deps.clock()
    sessions_purged = await deps.sessions.purge_expired(now=now)
    rubrics_purged = await deps.sealed.purge_expired(now=now)
    orphans = await _delete_orphan_rubrics(deps)
    stale = await deps.queue.requeue_stale(
        locked_before=now - timedelta(seconds=deps.settings.worker_job_stale_seconds)
    )
    stats = SweepStats(
        sessions_purged=sessions_purged,
        rubrics_purged=rubrics_purged,
        orphans_deleted=orphans,
        stale_requeued=stale,
    )
    logger.info(
        "sweep: sessions=%s rubrics=%s orphans=%d stale=%d",
        stats.sessions_purged,
        stats.rubrics_purged,
        stats.orphans_deleted,
        stats.stale_requeued,
        extra={"event": "sweep"},
    )
    return stats


async def _safe_sweep(deps: WorkerDeps) -> None:
    """Chạy `sweep`; lỗi kho lưu trữ chỉ được ghi lại để vòng chính không dừng."""
    try:
        await sweep(deps)
    except AppError as exc:
        logger.error("sweep_failed", extra={"event": "sweep_failed", "error_code": exc.code})


async def _safe_requeue(deps: WorkerDeps) -> None:
    """Đặt lại job bị treo; lỗi kho lưu trữ chỉ được ghi lại."""
    try:
        cutoff = deps.clock() - timedelta(seconds=deps.settings.worker_job_stale_seconds)
        await deps.queue.requeue_stale(locked_before=cutoff)
    except AppError as exc:
        logger.error("requeue_failed", extra={"event": "requeue_failed", "error_code": exc.code})


async def _run_one(job: Job, deps: WorkerDeps, semaphore: asyncio.Semaphore) -> None:
    """Chạy một job đã claim; luôn trả chỗ trong semaphore, lỗi không làm sập vòng chính."""
    try:
        await run_job(job, deps)
    except Exception as exc:  # ranh giới tác vụ nền: chỉ ghi tên lớp lỗi, không ghi nội dung
        logger.error(
            "job_crashed",
            extra={
                "event": "job_crashed",
                "job_id": job.job_id,
                "job_kind": job.kind,
                "error_code": type(exc).__name__,
            },
        )
    finally:
        semaphore.release()


async def _sleep_or_stop(stop: asyncio.Event, seconds: float) -> None:
    """Ngủ tối đa `seconds` giây, dậy sớm nếu có tín hiệu dừng."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        return


async def _liveness_loop(path: Path, stop: asyncio.Event) -> None:
    """Chạm `path` định kỳ; vòng sự kiện bị kẹt thì file cũ đi và healthcheck báo lỗi."""
    while not stop.is_set():
        try:
            path.touch()
        except OSError as exc:
            logger.warning(
                "liveness_touch_failed",
                extra={"event": "liveness_touch_failed", "error_code": type(exc).__name__},
            )
        await _sleep_or_stop(stop, _LIVENESS_INTERVAL_SECONDS)


async def _claim_next(deps: WorkerDeps) -> Job | None:
    """Claim một job; lỗi kho lưu trữ chỉ được ghi lại và coi như hàng đợi rỗng."""
    try:
        return await deps.queue.claim(worker_id=deps.worker_id, now=deps.clock())
    except AppError as exc:
        logger.error("claim_failed", extra={"event": "claim_failed", "error_code": exc.code})
        return None


async def run_worker(deps: WorkerDeps, *, stop: asyncio.Event) -> None:
    """Vòng chính: giới hạn job song song, dọn khi khởi động rồi mỗi `purge_interval_seconds`.

    Khi `stop` được đặt, vòng lặp ngừng lấy job mới và chờ các job đang chạy xong.
    """
    settings = deps.settings
    semaphore = asyncio.Semaphore(settings.worker_concurrency)
    running: set[asyncio.Task[None]] = set()
    next_sweep = 0.0
    next_requeue = time.monotonic() + _REQUEUE_INTERVAL_SECONDS
    try:
        while not stop.is_set():
            current = time.monotonic()
            if current >= next_sweep:
                await _safe_sweep(deps)
                next_sweep = time.monotonic() + settings.purge_interval_seconds
                next_requeue = time.monotonic() + _REQUEUE_INTERVAL_SECONDS
            elif current >= next_requeue:
                await _safe_requeue(deps)
                next_requeue = time.monotonic() + _REQUEUE_INTERVAL_SECONDS
            await semaphore.acquire()
            job = await _claim_next(deps)
            if job is None:
                semaphore.release()
                await _sleep_or_stop(stop, settings.worker_poll_seconds)
                continue
            task = asyncio.create_task(_run_one(job, deps, semaphore))
            running.add(task)
            task.add_done_callback(running.discard)
    finally:
        if running:
            await asyncio.gather(*running, return_exceptions=True)


def load_probing_patterns(settings: Settings) -> ProbingPatternBank | None:
    """Nạp `project_probing_patterns.json`; không có file thì cảnh báo và chạy tiếp với `None`.

    File có nhưng hỏng thì raise `BankValidationError` (worker không khởi động, lỗi rõ ràng).
    """
    path = settings.probing_patterns_path
    if not path.is_file():
        logger.warning(
            "probing_patterns_missing",
            extra={"event": "probing_patterns_missing", "error_code": "file_not_found"},
        )
        return None
    return load_probing_bank(path)


async def warm_up_embedder(embedder: EmbeddingClient) -> None:
    """Nạp model embedding ngay lúc khởi động (ở thread riêng) để lỗi tải model lộ sớm.

    Lỗi thì raise: worker thoát với thông báo rõ thay vì chết ở job đầu tiên.
    """
    await asyncio.to_thread(embedder.embed_queries, ["warm-up"])
    logger.info("embedder_warm", extra={"event": "embedder_warm"})


async def build_worker_deps(settings: Settings) -> WorkerDeps:
    """Dựng phụ thuộc thật: hai pool (phiên và sealed), LLM, embedding và retriever."""
    if settings.session_database_url is None or settings.sealed_database_url is None:
        raise ConfigurationError("Worker cần cả SESSION_DATABASE_URL và SEALED_DATABASE_URL.")
    session_pool = await open_pool(
        settings.session_database_url,
        min_size=settings.db_pool_min_size,
        max_size=settings.db_pool_max_size,
    )
    try:
        sealed_pool = await open_pool(
            settings.sealed_database_url,
            min_size=settings.db_pool_min_size,
            max_size=settings.db_pool_max_size,
        )
    except Exception:
        await session_pool.close()
        raise
    ttl = timedelta(hours=settings.session_ttl_hours)
    sessions = PostgresSessionStore(
        session_pool, job_max_attempts=settings.worker_max_attempts, job_ttl=ttl
    )
    queue = PostgresTaskQueue(session_pool, max_attempts=settings.worker_max_attempts)
    sealed = PostgresSealedStore(sealed_pool)
    try:
        has_server_llm = settings.llm_api_key is not None and bool(
            settings.llm_api_key.get_secret_value()
        )
        llm = None if settings.byok_enabled and not has_server_llm else build_llm_client(settings)
        embedder = build_embedding_client(settings)
        retriever = load_retriever(settings, embedder, check_stale=True)
        probing_patterns = load_probing_patterns(settings)
        await warm_up_embedder(embedder)
        notifier = build_task_notifier(settings)
    except Exception:
        await sessions.close()
        await sealed.close()
        raise
    return WorkerDeps(
        settings=settings,
        sessions=sessions,
        queue=queue,
        sealed=sealed,
        llm=llm,
        retriever=retriever,
        embedder=embedder,
        clock=lambda: datetime.now(UTC),
        worker_id=f"worker-{uuid.uuid4().hex[:8]}",
        probing_patterns=probing_patterns,
        bank_version=retriever.bank_version,
        notifier=notifier,
    )


def _install_stop_handlers(stop: asyncio.Event) -> None:
    """Đặt `stop` khi nhận SIGTERM/SIGINT (Windows không hỗ trợ `add_signal_handler`)."""
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_args: loop.call_soon_threadsafe(stop.set))


async def _serve(settings: Settings) -> None:
    """Dựng phụ thuộc, chạy vòng chính tới khi có tín hiệu dừng rồi đóng kết nối."""
    stop = asyncio.Event()
    _install_stop_handlers(stop)
    deps = await build_worker_deps(settings)
    logger.info("worker_started", extra={"event": "worker_started"})
    liveness: asyncio.Task[None] | None = None
    if settings.worker_liveness_file is not None:
        liveness = asyncio.create_task(_liveness_loop(settings.worker_liveness_file, stop))
    try:
        await run_worker(deps, stop=stop)
    finally:
        if liveness is not None:
            stop.set()
            await liveness
        await deps.notifier.close()
        await deps.sessions.close()
        await deps.sealed.close()
        logger.info("worker_stopped", extra={"event": "worker_stopped"})


def main() -> None:
    """Điểm vào của dịch vụ (`python -m src.worker.main`)."""
    settings = get_settings()
    configure_logging(settings.log_level)
    # psycopg async không chạy trên event loop mặc định (Proactor) của Windows.
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    try:
        asyncio.run(_serve(settings), loop_factory=factory)
    except AppError as exc:
        # Lỗi lúc khởi động (cấu hình, DB, index RAG, model embedding): thoát rõ ràng, mã khác 0.
        logger.error(
            "worker_startup_failed",
            extra={"event": "worker_startup_failed", "error_code": exc.code},
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
