"""Xử lý job của worker: lập kế hoạch, chấm điểm, xóa rubric và quyết định thử lại hay thất bại.

Worker là nơi duy nhất cầm rubric niêm phong. Rubric chỉ đi vào `SealedStore`; vào database phiên
chỉ có phần công khai (`PublicInterviewPlan`, báo cáo). Log chỉ có ID, loại job, số lần thử và số
liệu kỹ thuật, không bao giờ ghi `str(exc)`, JD, transcript hay rubric.
"""

import asyncio
import contextlib
import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final

from src.adapters.llm_factory import build_llm_client
from src.adapters.noop_task_notifier import NoopTaskNotifier
from src.adapters.safe_notify import notify_safely
from src.adapters.sealed_store import SealedStore
from src.agent1_evaluator.evaluator import evaluate_session
from src.agent1_evaluator.planner import BankSearcher, build_interview_plan
from src.core.config import Settings
from src.core.errors import (
    AppError,
    ExternalProviderError,
    LLMOutputError,
    SessionConflictError,
    SessionNotFoundError,
    StorageError,
)
from src.core.key_crypto import decrypt_user_secret
from src.ports.embedding import EmbeddingClient
from src.ports.llm import LLMClient
from src.ports.session_store import SessionRecord, SessionStatus, SessionStore
from src.ports.task_notifier import TaskNotifier
from src.ports.task_queue import Job, JobKind, JobRequest, TaskQueue
from src.schemas.public import ProbingPatternBank, Transcript

logger = logging.getLogger(__name__)

_RUBRIC_GRACE: Final = timedelta(hours=1)
_FAILURE_CODE_RE: Final = re.compile(r"^[a-z_]{1,64}$")
_INTERNAL_ERROR: Final = "internal_error"
_FROM_STATUS: Final[dict[JobKind, SessionStatus]] = {"plan": "planning", "score": "scoring"}
_HEARTBEAT_DIVISOR: Final = 3  # nhịp heartbeat = worker_job_stale_seconds / 3


@dataclass(frozen=True)
class WorkerDeps:
    """Mọi thứ worker cần; test tiêm bản giả, chạy thật dựng bằng `build_worker_deps`."""

    settings: Settings
    sessions: SessionStore
    queue: TaskQueue
    sealed: SealedStore
    llm: LLMClient | None
    retriever: BankSearcher
    embedder: EmbeddingClient | None
    clock: Callable[[], datetime]
    worker_id: str
    # Khuôn mẫu hỏi xoáy dự án (file không có thì `None`) và phiên bản kho câu hỏi ghi vào báo cáo.
    probing_patterns: ProbingPatternBank | None = None
    bank_version: str | None = None
    # Đánh thức chính `evaluator` khi job được đặt lại chạy sau (backoff); mặc định không làm gì.
    notifier: TaskNotifier = field(default_factory=NoopTaskNotifier)


class PermanentJobError(AppError):
    """Lỗi không thử lại (thiếu rubric, chưa có câu trả lời...); `code` là mã lỗi của phiên."""

    default_code = "job_failed"
    default_http_status = 500


def is_transient(exc: BaseException) -> bool:
    """Lỗi tạm thời đáng thử lại: nhà cung cấp AI, kho lưu trữ hoặc hết thời gian chờ.

    Nhà cung cấp trả 4xx (trừ 429) là lỗi của request (schema, khóa, model sai): thử lại vô ích.
    """
    if isinstance(exc, ExternalProviderError):
        status = exc.provider_status
        if status is not None and 400 <= status < 500 and status != 429:
            return False
    return isinstance(exc, ExternalProviderError | StorageError | TimeoutError)


def _failure_code(exc: BaseException) -> str:
    """Mã lỗi an toàn để lưu: mã của `AppError` nếu đúng mẫu, ngược lại `internal_error`."""
    if isinstance(exc, AppError) and _FAILURE_CODE_RE.fullmatch(exc.code):
        return exc.code
    return _INTERNAL_ERROR


def _resolve_worker_llm(record: SessionRecord, deps: WorkerDeps) -> LLMClient:
    """Chọn `LLMClient` cho job: giải mã khóa BYOK của phiên nếu có, ngược lại dùng khóa server."""
    if record.llm_api_key_enc is not None:
        master = deps.settings.byok_encryption_key
        if master is None:
            raise PermanentJobError(
                "Thiếu BYOK_ENCRYPTION_KEY để giải mã khóa API.", code="byok_key_missing"
            )
        user_key = decrypt_user_secret(
            record.llm_api_key_enc, master_key=master, session_id=record.session_id
        )
        return build_llm_client(deps.settings, api_key=user_key)
    if deps.llm is not None:
        return deps.llm
    raise PermanentJobError("Phiên thiếu khóa API LLM để xử lý.", code="llm_api_key_missing")


async def handle_plan(session_id: str, deps: WorkerDeps) -> None:
    """Lập kế hoạch cho phiên `planning`: rubric vào sealed, kế hoạch công khai vào phiên.

    Rubric và kế hoạch của một lần chạy mang chung `plan_id`. Job bị lấy lại có thể khiến hai
    lần chạy cùng lúc; lần chạy thua chỉ được xóa rubric mang `plan_id` của chính nó.
    """
    settings = deps.settings
    record = await deps.sessions.get(session_id, now=deps.clock())
    if record is None or record.status != "planning":
        return
    llm = _resolve_worker_llm(record, deps)
    result = await build_interview_plan(
        session_id,
        record.candidate,
        llm=llm,
        retriever=deps.retriever,
        settings=settings,
        embedder=deps.embedder,
        probing_patterns=deps.probing_patterns,
    )
    plan_id = uuid.uuid4().hex
    rubric = result.rubric.model_copy(update={"plan_id": plan_id})
    plan = result.plan.model_copy(update={"plan_id": plan_id})

    now = deps.clock()
    # Đọc lại trước khi ghi rubric: lần chạy khác đã xong thì không đè rubric của nó.
    latest = await deps.sessions.get(session_id, now=now)
    if latest is None:
        raise SessionNotFoundError("Phiên đã bị xóa khi đang lập kế hoạch.")
    if latest.status != "planning":
        return
    ttl = timedelta(hours=settings.session_ttl_hours)
    extra_time = (
        timedelta(minutes=settings.interview_time_limit_minutes)
        if settings.interview_time_limit_minutes is not None
        else timedelta(0)
    )
    rubric_expiry = now + ttl + extra_time + _RUBRIC_GRACE
    await deps.sealed.put_rubric(rubric, expires_at=rubric_expiry)
    try:
        fresh = await deps.sessions.get(session_id, now=now)
        if fresh is None:
            raise SessionNotFoundError("Phiên đã bị xóa khi đang lập kế hoạch.")
        if fresh.status != "planning":
            await deps.sealed.delete_rubric(session_id, only_plan_id=plan_id)
            return
        await deps.sessions.update(
            session_id,
            expected_version=fresh.version,
            now=now,
            expires_at=now + ttl,
            status="ready",
            plan=plan,
        )
    except (SessionNotFoundError, SessionConflictError):
        await deps.sealed.delete_rubric(session_id, only_plan_id=plan_id)
        raise
    await _drop_other_plans(session_id, plan_id, deps)


async def _drop_other_plans(session_id: str, plan_id: str, deps: WorkerDeps) -> None:
    """Thắng cuộc: xóa rubric của các lần lập kế hoạch khác (lần thua cuộc đã tự xóa dòng của nó).

    Lỗi dọn dẹp không làm hỏng job (phiên đã `ready`); dòng thừa sẽ hết hạn theo `expires_at`.
    """
    try:
        await deps.sealed.delete_other_plans(session_id, keep_plan_id=plan_id)
    except AppError as exc:
        logger.warning(
            "rubric_cleanup_failed",
            extra={
                "event": "rubric_cleanup_failed",
                "session_id": session_id,
                "error_code": exc.code,
            },
        )


async def handle_score(session_id: str, deps: WorkerDeps) -> None:
    """Chấm phiên `scoring` bằng rubric, ghi báo cáo; thiếu rubric hay câu trả lời thì lỗi hẳn."""
    settings = deps.settings
    record = await deps.sessions.get(session_id, now=deps.clock())
    if record is None or record.status != "scoring":
        return
    if record.plan is None or record.state is None:
        raise PermanentJobError("Phiên thiếu kế hoạch hoặc state.", code="state_missing")
    rubric = await deps.sealed.get_rubric(session_id, now=deps.clock(), plan_id=record.plan.plan_id)
    if rubric is None:
        raise PermanentJobError("Không còn rubric cho phiên này.", code="rubric_missing")
    if rubric.plan_id != record.plan.plan_id:
        raise PermanentJobError("Rubric không khớp kế hoạch của phiên.", code="rubric_mismatch")
    answered = [turn for turn in record.state.turns if turn.answer_raw is not None]
    if not answered:
        raise PermanentJobError("Phiên chưa có câu trả lời nào.", code="no_answers")
    transcript = Transcript(
        session_id=session_id, technical_language=record.state.technical_language, turns=answered
    )
    llm = _resolve_worker_llm(record, deps)
    result = await evaluate_session(
        rubric,
        transcript,
        record.plan,
        llm,
        settings=settings,
        bank_version=deps.bank_version,
    )

    now = deps.clock()
    expires_at = now + timedelta(hours=settings.session_ttl_hours)
    fresh = await deps.sessions.get(session_id, now=now)
    if fresh is None or fresh.status != "scoring":
        return
    await deps.sessions.complete_with_report(
        session_id,
        result.report,
        expected_version=fresh.version,
        now=now,
        expires_at=expires_at,
    )
    await deps.sealed.set_expiry(session_id, expires_at=expires_at)


async def handle_purge(session_id: str, deps: WorkerDeps) -> None:
    """Xóa rubric của phiên đã bị xóa; gọi lại nhiều lần vẫn an toàn."""
    await deps.sealed.delete_rubric(session_id)


async def _dispatch(job: Job, deps: WorkerDeps) -> None:
    """Chuyển job tới hàm xử lý đúng loại."""
    if job.kind == "plan":
        await handle_plan(job.session_id, deps)
    elif job.kind == "score":
        await handle_score(job.session_id, deps)
    else:
        await handle_purge(job.session_id, deps)


def _log(event: str, job: Job, started: float, *, error_code: str | None = None) -> None:
    """Một dòng log mỗi job: chỉ ID, loại job, số lần thử, mã lỗi và độ trễ."""
    extra: dict[str, object] = {
        "event": event,
        "job_id": job.job_id,
        "job_kind": job.kind,
        "attempt": job.attempts,
        "session_id": job.session_id,
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }
    if error_code is not None:
        extra["error_code"] = error_code
    level = logging.ERROR if event == "job_failed" else logging.INFO
    logger.log(level, event, extra=extra)


def _is_score_output_error(job: Job, exc: BaseException) -> bool:
    """Job `score` gặp LLMOutputError (đầu ra LLM sai schema sau khi đã thử lại ở tầng LLM)."""
    return job.kind == "score" and isinstance(exc, LLMOutputError)


def _may_retry(job: Job, exc: Exception) -> bool:
    """Có thử lại job này không: lỗi tạm thời, còn lượt, và trần riêng cho `score`.

    Mỗi lượt chấm lại tốn nhiều lời gọi LLM mà lỗi sai schema (gồm `llm_blocked`) thường lặp lại.
    Job `score` gặp LLMOutputError chỉ được thử lại khi đây là lượt chạy đầu tiên
    (`attempts == 1`); từ lượt hai trở đi thì thất bại, bất kể lỗi ở lượt trước là gì (chuỗi
    `timeout` rồi LLMOutputError cũng thất bại ngay ở lượt hai). Các job và lỗi khác giữ nguyên.
    """
    if not is_transient(exc) or job.attempts >= job.max_attempts:
        return False
    if _is_score_output_error(job, exc):
        return job.attempts == 1
    return True


async def _record_failure(job: Job, deps: WorkerDeps, exc: Exception, started: float) -> None:
    """Thử lại với backoff nếu lỗi tạm thời còn lượt; hết lượt hoặc lỗi vĩnh viễn thì thất bại."""
    code = _failure_code(exc)
    now = deps.clock()
    if _may_retry(job, exc):
        base = deps.settings.worker_backoff_base_seconds
        # Lần thử lại duy nhất do sai schema chờ một nhịp cơ sở; lỗi khác lùi theo cấp số mũ.
        delay = base if _is_score_output_error(job, exc) else base * 2 ** (job.attempts - 1)
        run_after = now + timedelta(seconds=delay)
        await deps.queue.retry_later(job.job_id, run_after=run_after, error_code=code)
        _log("job_retry", job, started, error_code=code)
        # Cloud Tasks không biết job có `run_after` ở tương lai: hẹn một lần đánh thức đúng giờ.
        await notify_safely(
            deps.notifier,
            JobRequest(kind=job.kind, session_id=job.session_id),
            not_before=run_after,
        )
        return
    await deps.queue.fail(job.job_id, error_code=code)
    from_status = _FROM_STATUS.get(job.kind)
    if from_status is not None:
        await deps.sessions.mark_failed(
            job.session_id, from_status=from_status, failure_code=code, now=now
        )
    _log("job_failed", job, started, error_code=code)


async def _stop_heartbeat(task: asyncio.Task[None]) -> None:
    """Dừng tác vụ heartbeat và chờ nó kết thúc."""
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def _heartbeat(job: Job, deps: WorkerDeps) -> None:
    """Gia hạn `locked_at` của job định kỳ để job chạy lâu không bị coi là treo và bị lấy lại."""
    interval = deps.settings.worker_job_stale_seconds / _HEARTBEAT_DIVISOR
    while True:
        await asyncio.sleep(interval)
        try:
            await deps.queue.heartbeat(job.job_id, now=deps.clock())
        except AppError as exc:  # lỗi tạm thời của kho lưu trữ: thử lại ở nhịp sau
            logger.warning(
                "heartbeat_failed",
                extra={"event": "heartbeat_failed", "job_id": job.job_id, "error_code": exc.code},
            )


async def run_job(job: Job, deps: WorkerDeps) -> None:
    """Chạy một job đã claim rồi đánh dấu xong, thử lại hoặc thất bại (kèm đổi trạng thái phiên).

    Trong lúc chạy, một tác vụ nền gia hạn `locked_at` của job; tác vụ này dừng khi job xong.
    """
    started = time.perf_counter()
    beat = asyncio.create_task(_heartbeat(job, deps))
    failure: Exception | None = None
    try:
        await _dispatch(job, deps)
    except Exception as exc:  # ranh giới của job: mọi lỗi đều thành thử lại hoặc thất bại
        failure = exc
    finally:
        await _stop_heartbeat(beat)
    if isinstance(failure, SessionNotFoundError):
        # Phiên đã bị xóa: không còn gì để làm, coi như job xong.
        await deps.queue.complete(job.job_id)
        _log("job_done", job, started, error_code=SessionNotFoundError.default_code)
    elif failure is not None:
        await _record_failure(job, deps, failure, started)
    else:
        await deps.queue.complete(job.job_id)
        _log("job_done", job, started)
