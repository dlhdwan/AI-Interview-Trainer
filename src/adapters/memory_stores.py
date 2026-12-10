"""Adapter giả trong bộ nhớ cho `SessionStore` và `TaskQueue`.

CHỈ DÙNG CHO TEST, KHÔNG DÙNG CHO SẢN PHẨM: dữ liệu mất khi tiến trình tắt và không chia sẻ được
giữa các tiến trình. Bản sản phẩm dùng `PostgresSessionStore` và `PostgresTaskQueue`.

Cách làm cho giống PostgreSQL:
- Mỗi bản ghi lưu dạng `model_dump(mode="json")` rồi validate lại khi đọc, để lỗi serialize
  (kiểu không JSON hóa được, schema lệch) lộ ra trong test thay vì ở môi trường thật.
- Khóa bằng `threading.Lock` (không dùng `asyncio.Lock`) vì test e2e chạy `TestClient` (event
  loop riêng) xen với `asyncio.run` của worker; mọi lời gọi ở đây đồng bộ, không `await` trong khóa.
- Thứ tự khóa luôn là khóa của store phiên rồi mới tới khóa của hàng đợi, nên không bị deadlock.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from src.core.errors import SessionConflictError, SessionNotFoundError, WaitingRoomFullError
from src.ports.session_store import (
    ACTIVE_STATUSES,
    FeedbackRecord,
    RuntimeConfig,
    SessionRecord,
    SessionStatus,
    SessionStore,
)
from src.ports.task_queue import Job, JobKind, JobRequest, JobStatus, TaskQueue
from src.schemas.public import IsolatedInterviewSessionState, PublicInterviewPlan
from src.schemas.report import EvaluationReport

# Job do store tạo ra khi xóa phiên không có mốc `now`: chạy ngay lập tức.
_RUN_IMMEDIATELY = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass
class _JobRow:
    """Một dòng của bảng jobs giả."""

    job_id: str
    kind: JobKind
    session_id: str
    dedupe_key: str
    status: JobStatus
    attempts: int
    max_attempts: int
    run_after: datetime
    expires_at: datetime
    seq: int
    locked_at: datetime | None = None
    locked_by: str | None = None
    last_error_code: str | None = None


class InMemoryTaskQueue(TaskQueue):
    """Hàng đợi job trong bộ nhớ (chỉ để test). Cài đặt `TaskQueue`."""

    def __init__(self, *, max_attempts: int) -> None:
        self._max_attempts = max_attempts
        self._lock = threading.Lock()
        self._jobs: dict[str, _JobRow] = {}
        self._by_key: dict[str, str] = {}
        self._seq = 0

    def _insert(self, job: JobRequest, *, run_after: datetime, expires_at: datetime) -> bool:
        """Thêm job nếu chưa có `dedupe_key`. Dùng chung cho `enqueue` và `InMemorySessionStore`."""
        with self._lock:
            if job.dedupe_key in self._by_key:
                return False
            self._seq += 1
            row = _JobRow(
                job_id=str(uuid4()),
                kind=job.kind,
                session_id=job.session_id,
                dedupe_key=job.dedupe_key,
                status="queued",
                attempts=0,
                max_attempts=self._max_attempts,
                run_after=run_after,
                expires_at=expires_at,
                seq=self._seq,
            )
            self._jobs[row.job_id] = row
            self._by_key[row.dedupe_key] = row.job_id
            return True

    def _purge_expired(self, now: datetime) -> int:
        """Xóa job có `expires_at < now`. Dùng cho `InMemorySessionStore.purge_expired`."""
        with self._lock:
            expired = [row for row in self._jobs.values() if row.expires_at < now]
            for row in expired:
                del self._jobs[row.job_id]
                del self._by_key[row.dedupe_key]
            return len(expired)

    async def enqueue(self, job: JobRequest, *, now: datetime, expires_at: datetime) -> bool:
        return self._insert(job, run_after=now, expires_at=expires_at)

    async def claim(self, *, worker_id: str, now: datetime) -> Job | None:
        with self._lock:
            due = [
                row
                for row in self._jobs.values()
                if row.status == "queued" and row.run_after <= now
            ]
            if not due:
                return None
            row = min(due, key=lambda item: (item.run_after, item.seq))
            row.status = "running"
            row.attempts += 1
            row.locked_at = now
            row.locked_by = worker_id
            return Job(
                job_id=row.job_id,
                kind=row.kind,
                session_id=row.session_id,
                attempts=row.attempts,
                max_attempts=row.max_attempts,
            )

    async def complete(self, job_id: str) -> None:
        with self._lock:
            self._finish(job_id, "done", error_code=None)

    async def retry_later(self, job_id: str, *, run_after: datetime, error_code: str) -> None:
        with self._lock:
            row = self._finish(job_id, "queued", error_code=error_code)
            if row is not None:
                row.run_after = run_after

    async def fail(self, job_id: str, *, error_code: str) -> None:
        with self._lock:
            self._finish(job_id, "failed", error_code=error_code)

    def _finish(self, job_id: str, status: JobStatus, *, error_code: str | None) -> _JobRow | None:
        """Đổi trạng thái job (gọi khi đang giữ khóa). Job không tồn tại thì bỏ qua."""
        row = self._jobs.get(job_id)
        if row is None:
            return None
        row.status = status
        row.locked_at = None
        row.locked_by = None
        if error_code is not None:
            row.last_error_code = error_code
        return row

    async def last_error_code(self, job_id: str) -> str | None:
        with self._lock:
            row = self._jobs.get(job_id)
            return None if row is None else row.last_error_code

    async def heartbeat(self, job_id: str, *, now: datetime) -> bool:
        with self._lock:
            row = self._jobs.get(job_id)
            if row is None or row.status != "running":
                return False
            row.locked_at = now
            return True

    async def requeue_stale(self, *, locked_before: datetime) -> int:
        with self._lock:
            stale = [
                row
                for row in self._jobs.values()
                if row.status == "running"
                and row.locked_at is not None
                and row.locked_at < locked_before
            ]
            for row in stale:
                self._finish(row.job_id, "queued", error_code=None)
            return len(stale)

    async def close(self) -> None:
        return None


class InMemorySessionStore(SessionStore):
    """Kho phiên trong bộ nhớ (chỉ để test). Cài đặt `SessionStore`."""

    def __init__(
        self,
        queue: InMemoryTaskQueue,
        *,
        job_ttl: timedelta,
        runtime_config: RuntimeConfig | None = None,
    ) -> None:
        self._queue = queue
        self._job_ttl = job_ttl
        self._runtime_config = runtime_config
        self._lock = threading.Lock()
        self._sessions: dict[str, dict[str, Any]] = {}
        self._reports: dict[str, tuple[dict[str, Any], datetime]] = {}
        self._rate_limits: dict[str, tuple[int, datetime]] = {}
        self._feedback: list[tuple[dict[str, Any], datetime]] = []

    # --- helper nội bộ (luôn gọi khi đang giữ khóa) ---

    def _load(self, session_id: str) -> SessionRecord | None:
        stored = self._sessions.get(session_id)
        return None if stored is None else SessionRecord.model_validate(stored)

    def _save(self, record: SessionRecord) -> SessionRecord:
        """Ghi bản JSON và trả về bản đã validate lại từ JSON đó."""
        stored = record.model_dump(mode="json")
        self._sessions[record.session_id] = stored
        return SessionRecord.model_validate(stored)

    def _require(self, session_id: str, expected_version: int) -> SessionRecord:
        """Lấy phiên và kiểm khóa lạc quan; lỗi thì raise, không ghi gì."""
        current = self._load(session_id)
        if current is None:
            raise SessionNotFoundError("Không tìm thấy phiên.")
        if current.version != expected_version:
            raise SessionConflictError(
                "Phiên vừa được cập nhật ở nơi khác.", code="concurrent_update"
            )
        return current

    def _add_job(self, job: JobRequest | None, *, now: datetime) -> None:
        if job is not None:
            self._queue._insert(job, run_after=now, expires_at=now + self._job_ttl)

    # --- SessionStore ---

    async def create(
        self,
        record: SessionRecord,
        *,
        job: JobRequest,
        max_active_sessions: int | None = None,
        active_since: datetime | None = None,
    ) -> None:
        if max_active_sessions is not None and active_since is None:
            raise ValueError("Cần `active_since` khi truyền `max_active_sessions`.")
        with self._lock:
            if max_active_sessions is not None and active_since is not None:
                # Đếm và chèn trong cùng một khóa, như transaction có khóa của PostgreSQL.
                active = sum(
                    1 for item in self._sessions.values() if self._is_active(item, active_since)
                )
                if active >= max_active_sessions:
                    raise WaitingRoomFullError("Hệ thống đang đầy, vui lòng thử lại sau ít phút.")
            if record.session_id in self._sessions:
                raise SessionConflictError("Phiên đã tồn tại.")
            self._save(record)
            self._add_job(job, now=record.created_at)

    async def get(self, session_id: str, *, now: datetime) -> SessionRecord | None:
        with self._lock:
            record = self._load(session_id)
        if record is None or record.expires_at <= now:
            return None
        return record

    async def update(
        self,
        session_id: str,
        *,
        expected_version: int,
        now: datetime,
        expires_at: datetime,
        status: SessionStatus | None = None,
        plan: PublicInterviewPlan | None = None,
        state: IsolatedInterviewSessionState | None = None,
        failure_code: str | None = None,
        job: JobRequest | None = None,
    ) -> SessionRecord:
        with self._lock:
            current = self._require(session_id, expected_version)
            changes: dict[str, Any] = {
                "version": current.version + 1,
                "last_activity_at": now,
                "expires_at": expires_at,
            }
            if status is not None:
                changes["status"] = status
            if plan is not None:
                changes["plan"] = plan
            if state is not None:
                changes["state"] = state
            if failure_code is not None:
                changes["failure_code"] = failure_code
            saved = self._save(current.model_copy(update=changes))
            self._add_job(job, now=now)
            return saved

    async def mark_failed(
        self, session_id: str, *, from_status: SessionStatus, failure_code: str, now: datetime
    ) -> bool:
        with self._lock:
            current = self._load(session_id)
            if current is None or current.status != from_status:
                return False
            self._save(
                current.model_copy(
                    update={
                        "status": "failed",
                        "failure_code": failure_code,
                        "llm_api_key_enc": None,
                        "version": current.version + 1,
                        "last_activity_at": now,
                    }
                )
            )
            return True

    async def complete_with_report(
        self,
        session_id: str,
        report: EvaluationReport,
        *,
        expected_version: int,
        now: datetime,
        expires_at: datetime,
    ) -> None:
        with self._lock:
            current = self._require(session_id, expected_version)
            self._save(
                current.model_copy(
                    update={
                        "status": "done",
                        "llm_api_key_enc": None,
                        "version": current.version + 1,
                        "last_activity_at": now,
                        "expires_at": expires_at,
                    }
                )
            )
            self._reports[session_id] = (report.model_dump(mode="json"), expires_at)

    async def get_report(self, session_id: str, *, now: datetime) -> EvaluationReport | None:
        with self._lock:
            stored = self._reports.get(session_id)
        if stored is None or stored[1] <= now:
            return None
        return EvaluationReport.model_validate(stored[0])

    async def delete(self, session_id: str, *, job: JobRequest | None) -> bool:
        with self._lock:
            existed = self._sessions.pop(session_id, None) is not None
            self._reports.pop(session_id, None)
            if job is not None:
                now = datetime.now(UTC)
                self._queue._insert(job, run_after=_RUN_IMMEDIATELY, expires_at=now + self._job_ttl)
            return existed

    @staticmethod
    def _is_active(stored: dict[str, Any], active_since: datetime) -> bool:
        record = SessionRecord.model_validate(stored)
        return record.status in ACTIVE_STATUSES and record.last_activity_at >= active_since

    async def count_active(self, *, active_since: datetime) -> int:
        with self._lock:
            return sum(1 for item in self._sessions.values() if self._is_active(item, active_since))

    async def count_answer_attempt(self, session_id: str) -> int:
        with self._lock:
            current = self._load(session_id)
            if current is None:
                raise SessionNotFoundError("Không tìm thấy phiên.")
            count = current.answer_attempts + 1
            self._save(current.model_copy(update={"answer_attempts": count}))
            return count

    async def reserve_stt_seconds(self, session_id: str, *, seconds: float, budget: float) -> bool:
        with self._lock:
            current = self._load(session_id)
            if current is None:
                raise SessionNotFoundError("Không tìm thấy phiên.")
            total = current.stt_seconds_used + seconds
            if total > budget:
                return False
            self._save(current.model_copy(update={"stt_seconds_used": total}))
            return True

    async def increment_rate_limit(self, bucket: str, *, expires_at: datetime) -> int:
        with self._lock:
            count = self._rate_limits.get(bucket, (0, expires_at))[0] + 1
            self._rate_limits[bucket] = (count, expires_at)
            return count

    async def release_rate_limit(self, bucket: str) -> None:
        with self._lock:
            current = self._rate_limits.get(bucket)
            if current is not None:
                self._rate_limits[bucket] = (max(current[0] - 1, 0), current[1])

    async def get_runtime_config(self) -> RuntimeConfig | None:
        return self._runtime_config

    async def add_feedback(
        self,
        session_id: str,
        feedback: FeedbackRecord,
        *,
        expected_version: int,
        now: datetime,
    ) -> None:
        with self._lock:
            current = self._require(session_id, expected_version)
            if current.feedback_submitted:
                raise SessionConflictError(
                    "Phiên này đã gửi phản hồi rồi.", code="feedback_already_sent"
                )
            self._save(
                current.model_copy(
                    update={
                        "feedback_submitted": True,
                        "version": current.version + 1,
                        "last_activity_at": now,
                    }
                )
            )
            self._feedback.append((feedback.model_dump(mode="json"), feedback.expires_at))

    async def purge_expired(self, *, now: datetime) -> int | None:
        with self._lock:
            removed = 0
            for sid, (_, report_expires) in list(self._reports.items()):
                if report_expires < now:
                    del self._reports[sid]
                    removed += 1
            for sid, stored in list(self._sessions.items()):
                if SessionRecord.model_validate(stored).expires_at < now:
                    del self._sessions[sid]
                    self._reports.pop(sid, None)
                    removed += 1
            for bucket, (_, bucket_expires) in list(self._rate_limits.items()):
                if bucket_expires < now:
                    del self._rate_limits[bucket]
                    removed += 1
            kept = [item for item in self._feedback if item[1] >= now]
            removed += len(self._feedback) - len(kept)
            self._feedback = kept
            removed += self._queue._purge_expired(now)
            return removed

    async def existing_session_ids(self, session_ids: Sequence[str]) -> set[str]:
        with self._lock:
            return {sid for sid in session_ids if sid in self._sessions}

    async def close(self) -> None:
        return None
