"""Adapter PostgreSQL cho `SessionStore` (database `interview`).

- Chống ghi chồng bằng khóa lạc quan: `UPDATE ... WHERE session_id = %s AND version = %s`. Không
  giữ transaction trong lúc gọi LLM/STT (nơi gọi đọc, xử lý xong mới ghi một lần).
- `state.turns` được tách ra bảng `turns` (mỗi lượt một dòng); phần còn lại của state nằm ở
  `sessions.state` và được ghép lại khi đọc.
- Đổi trạng thái và thêm job nằm trong cùng một transaction.
- Chỉ truyền tham số, không nối chuỗi vào SQL. Dữ liệu lưu đã được ẩn PII từ trước.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, NoReturn

import psycopg.errors
from psycopg import AsyncCursor
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from src.adapters.postgres_common import db_errors, insert_job
from src.core.errors import (
    SessionConflictError,
    SessionNotFoundError,
    StorageError,
    WaitingRoomFullError,
)
from src.ports.session_store import (
    ACTIVE_STATUSES,
    FeedbackRecord,
    RuntimeConfig,
    SessionRecord,
    SessionStatus,
    SessionStore,
)
from src.ports.task_queue import JobRequest
from src.schemas.public import IsolatedInterviewSessionState, PublicInterviewPlan
from src.schemas.report import EvaluationReport

# Khóa advisory để nhiều worker không quét dọn trùng nhau.
_PURGE_LOCK_KEY = 7_301_001
# Khóa advisory (theo transaction) tuần tự hóa "đếm phiên đang hoạt động rồi chèn phiên mới".
_CAPACITY_LOCK_KEY = 7_301_003
_ACTIVE_COUNT_SQL = (
    "SELECT count(*) FROM sessions WHERE status = ANY(%s) AND last_activity_at >= %s"
)

# Job do store tạo khi xóa phiên không có mốc `now`: chạy ngay lập tức.
_RUN_IMMEDIATELY = datetime(1970, 1, 1, tzinfo=UTC)

_SESSION_COLUMNS = """
    session_id, status, token_hash, technical_language, hr_language, consent_at, candidate_input,
    plan, state, failure_code, feedback_submitted, version, answer_attempts, stt_seconds_used,
    llm_api_key_enc, created_at, last_activity_at, expires_at
"""

_INSERT_SESSION_SQL = """
INSERT INTO sessions (session_id, status, token_hash, technical_language, hr_language,
                      consent_at, candidate_input, plan, state, failure_code, feedback_submitted,
                      version, llm_api_key_enc, created_at, last_activity_at, expires_at)
VALUES (%(session_id)s, %(status)s, %(token_hash)s, %(technical_language)s, %(hr_language)s,
        %(consent_at)s, %(candidate_input)s, %(plan)s, %(state)s, %(failure_code)s,
        %(feedback_submitted)s, %(version)s, %(llm_api_key_enc)s, %(created_at)s,
        %(last_activity_at)s, %(expires_at)s)
"""

_UPDATE_SESSION_SQL = f"""
UPDATE sessions
   SET status = COALESCE(%(status)s, status),
       plan = COALESCE(%(plan)s::jsonb, plan),
       state = COALESCE(%(state)s::jsonb, state),
       failure_code = COALESCE(%(failure_code)s, failure_code),
       version = version + 1,
       last_activity_at = %(now)s,
       expires_at = %(expires_at)s
 WHERE session_id = %(session_id)s AND version = %(expected_version)s
RETURNING {_SESSION_COLUMNS}
"""

_UPSERT_TURN_SQL = """
INSERT INTO turns (session_id, turn_id, seq, stage, kind, data, expires_at)
VALUES (%s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (session_id, turn_id) DO UPDATE
   SET seq = EXCLUDED.seq, stage = EXCLUDED.stage, kind = EXCLUDED.kind,
       data = EXCLUDED.data, expires_at = EXCLUDED.expires_at
"""


def _json(value: Any) -> Jsonb | None:
    """Bọc model Pydantic thành `Jsonb` (hoặc `None`)."""
    return None if value is None else Jsonb(value.model_dump(mode="json"))


def _state_without_turns(state: IsolatedInterviewSessionState | None) -> Jsonb | None:
    """Phần state lưu ở `sessions.state`: mọi trường trừ `turns`."""
    if state is None:
        return None
    return Jsonb(state.model_dump(mode="json", exclude={"turns"}))


class PostgresSessionStore(SessionStore):
    """Kho phiên trên PostgreSQL. Dùng chung pool với `PostgresTaskQueue` được."""

    def __init__(
        self,
        pool: AsyncConnectionPool,
        *,
        job_max_attempts: int,
        job_ttl: timedelta,
    ) -> None:
        self._pool = pool
        self._job_max_attempts = job_max_attempts
        self._job_ttl = job_ttl

    # --- helper nội bộ ---

    async def _write_turns(
        self,
        cur: AsyncCursor[Any],
        state: IsolatedInterviewSessionState,
        *,
        expires_at: datetime,
    ) -> None:
        """Upsert toàn bộ lượt của state và xóa lượt không còn trong state."""
        session_id = state.session_id
        params = [
            (
                session_id,
                turn.turn_id,
                seq,
                turn.stage,
                turn.kind,
                Jsonb(turn.model_dump(mode="json")),
                expires_at,
            )
            for seq, turn in enumerate(state.turns)
        ]
        if params:
            await cur.executemany(_UPSERT_TURN_SQL, params)
        await cur.execute(
            "DELETE FROM turns WHERE session_id = %s AND turn_id <> ALL(%s)",
            (session_id, [turn.turn_id for turn in state.turns]),
        )

    async def _read_turns(self, cur: AsyncCursor[Any], session_id: str) -> list[dict[str, Any]]:
        await cur.execute(
            "SELECT data FROM turns WHERE session_id = %s ORDER BY seq", (session_id,)
        )
        return [row["data"] for row in await cur.fetchall()]

    async def _build_record(self, cur: AsyncCursor[Any], row: dict[str, Any]) -> SessionRecord:
        """Ghép dòng `sessions` với các dòng `turns` thành `SessionRecord`."""
        state = row["state"]
        if state is not None:
            state = {**state, "turns": await self._read_turns(cur, row["session_id"])}
        return SessionRecord.model_validate(
            {
                "session_id": row["session_id"],
                "status": row["status"],
                "token_hash": row["token_hash"],
                "technical_language": row["technical_language"],
                "hr_language": row["hr_language"],
                "consent_at": row["consent_at"],
                "candidate": row["candidate_input"],
                "plan": row["plan"],
                "state": state,
                "failure_code": row["failure_code"],
                "feedback_submitted": row["feedback_submitted"],
                "version": row["version"],
                "answer_attempts": row["answer_attempts"],
                "stt_seconds_used": row["stt_seconds_used"],
                "llm_api_key_enc": row["llm_api_key_enc"],
                "created_at": row["created_at"],
                "last_activity_at": row["last_activity_at"],
                "expires_at": row["expires_at"],
            }
        )

    async def _raise_write_failure(self, cur: AsyncCursor[Any], session_id: str) -> NoReturn:
        """Phân biệt 'phiên không còn' với 'lệch version' sau khi UPDATE không khớp dòng nào."""
        await cur.execute("SELECT 1 FROM sessions WHERE session_id = %s", (session_id,))
        if await cur.fetchone() is None:
            raise SessionNotFoundError("Không tìm thấy phiên.")
        raise SessionConflictError("Phiên vừa được cập nhật ở nơi khác.", code="concurrent_update")

    async def _enqueue(
        self, cur: AsyncCursor[Any], job: JobRequest | None, *, now: datetime
    ) -> None:
        if job is not None:
            await insert_job(
                cur,
                job,
                max_attempts=self._job_max_attempts,
                run_after=now,
                expires_at=now + self._job_ttl,
            )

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
        params = {
            "session_id": record.session_id,
            "status": record.status,
            "token_hash": record.token_hash,
            "technical_language": record.technical_language,
            "hr_language": record.hr_language,
            "consent_at": record.consent_at,
            "candidate_input": _json(record.candidate),
            "plan": _json(record.plan),
            "state": _state_without_turns(record.state),
            "failure_code": record.failure_code,
            "feedback_submitted": record.feedback_submitted,
            "version": record.version,
            "llm_api_key_enc": record.llm_api_key_enc,
            "created_at": record.created_at,
            "last_activity_at": record.last_activity_at,
            "expires_at": record.expires_at,
        }
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            if max_active_sessions is not None:
                # Khóa tới hết transaction: các request tạo phiên đồng thời xếp hàng qua đây.
                await cur.execute("SELECT pg_advisory_xact_lock(%s)", (_CAPACITY_LOCK_KEY,))
                await cur.execute(_ACTIVE_COUNT_SQL, (sorted(ACTIVE_STATUSES), active_since))
                row = await cur.fetchone()
                if row is not None and int(row[0]) >= max_active_sessions:
                    raise WaitingRoomFullError("Hệ thống đang đầy, vui lòng thử lại sau ít phút.")
            try:
                await cur.execute(_INSERT_SESSION_SQL, params)
            except psycopg.errors.UniqueViolation as exc:
                raise SessionConflictError("Phiên đã tồn tại.") from exc
            if record.state is not None:
                await self._write_turns(cur, record.state, expires_at=record.expires_at)
            await self._enqueue(cur, job, now=record.created_at)

    async def get(self, session_id: str, *, now: datetime) -> SessionRecord | None:
        async with (
            db_errors(),
            self._pool.connection() as conn,
            conn.cursor(row_factory=dict_row) as cur,
        ):
            await cur.execute(
                f"SELECT {_SESSION_COLUMNS} FROM sessions "
                "WHERE session_id = %s AND expires_at > %s",
                (session_id, now),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            return await self._build_record(cur, row)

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
        params = {
            "session_id": session_id,
            "expected_version": expected_version,
            "now": now,
            "expires_at": expires_at,
            "status": status,
            "plan": _json(plan),
            "state": _state_without_turns(state),
            "failure_code": failure_code,
        }
        async with (
            db_errors(),
            self._pool.connection() as conn,
            conn.cursor(row_factory=dict_row) as cur,
        ):
            await cur.execute(_UPDATE_SESSION_SQL, params)
            row = await cur.fetchone()
            if row is None:
                await self._raise_write_failure(cur, session_id)
            if state is not None:
                await self._write_turns(cur, state, expires_at=expires_at)
            else:
                await cur.execute(
                    "UPDATE turns SET expires_at = %s WHERE session_id = %s",
                    (expires_at, session_id),
                )
            await cur.execute(
                "UPDATE reports SET expires_at = %s WHERE session_id = %s",
                (expires_at, session_id),
            )
            await self._enqueue(cur, job, now=now)
            return await self._build_record(cur, row)

    async def mark_failed(
        self, session_id: str, *, from_status: SessionStatus, failure_code: str, now: datetime
    ) -> bool:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "UPDATE sessions SET status = 'failed', failure_code = %s, "
                "llm_api_key_enc = NULL, version = version + 1, last_activity_at = %s "
                "WHERE session_id = %s AND status = %s",
                (failure_code, now, session_id, from_status),
            )
            return cur.rowcount > 0

    async def complete_with_report(
        self,
        session_id: str,
        report: EvaluationReport,
        *,
        expected_version: int,
        now: datetime,
        expires_at: datetime,
    ) -> None:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "UPDATE sessions SET status = 'done', llm_api_key_enc = NULL, "
                "version = version + 1, last_activity_at = %s, expires_at = %s "
                "WHERE session_id = %s AND version = %s",
                (now, expires_at, session_id, expected_version),
            )
            if cur.rowcount == 0:
                await self._raise_write_failure(cur, session_id)
            await cur.execute(
                "INSERT INTO reports (session_id, report, created_at, expires_at) "
                "VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (session_id) DO UPDATE "
                "SET report = EXCLUDED.report, expires_at = EXCLUDED.expires_at",
                (session_id, _json(report), now, expires_at),
            )
            await cur.execute(
                "UPDATE turns SET expires_at = %s WHERE session_id = %s",
                (expires_at, session_id),
            )

    async def get_report(self, session_id: str, *, now: datetime) -> EvaluationReport | None:
        async with (
            db_errors(),
            self._pool.connection() as conn,
            conn.cursor(row_factory=dict_row) as cur,
        ):
            await cur.execute(
                "SELECT report FROM reports WHERE session_id = %s AND expires_at > %s",
                (session_id, now),
            )
            row = await cur.fetchone()
        return None if row is None else EvaluationReport.model_validate(row["report"])

    async def delete(self, session_id: str, *, job: JobRequest | None) -> bool:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute("DELETE FROM sessions WHERE session_id = %s", (session_id,))
            existed = cur.rowcount > 0
            if job is not None:
                await insert_job(
                    cur,
                    job,
                    max_attempts=self._job_max_attempts,
                    run_after=_RUN_IMMEDIATELY,
                    expires_at=datetime.now(UTC) + self._job_ttl,
                )
            return existed

    async def count_active(self, *, active_since: datetime) -> int:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(_ACTIVE_COUNT_SQL, (sorted(ACTIVE_STATUSES), active_since))
            row = await cur.fetchone()
        return 0 if row is None else int(row[0])

    async def increment_rate_limit(self, bucket: str, *, expires_at: datetime) -> int:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "INSERT INTO rate_limits (bucket, count, expires_at) VALUES (%s, 1, %s) "
                "ON CONFLICT (bucket) DO UPDATE SET count = rate_limits.count + 1 "
                "RETURNING count",
                (bucket, expires_at),
            )
            row = await cur.fetchone()
        if row is None:
            raise StorageError("Không cập nhật được bộ đếm giới hạn tốc độ.")
        return int(row[0])

    async def release_rate_limit(self, bucket: str) -> None:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "UPDATE rate_limits SET count = GREATEST(count - 1, 0) WHERE bucket = %s",
                (bucket,),
            )

    async def count_answer_attempt(self, session_id: str) -> int:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "UPDATE sessions SET answer_attempts = answer_attempts + 1 "
                "WHERE session_id = %s RETURNING answer_attempts",
                (session_id,),
            )
            row = await cur.fetchone()
        if row is None:
            raise SessionNotFoundError("Không tìm thấy phiên.")
        return int(row[0])

    async def reserve_stt_seconds(self, session_id: str, *, seconds: float, budget: float) -> bool:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            # Một câu UPDATE có điều kiện: hai request đồng thời không cùng lọt qua ngân sách.
            await cur.execute(
                "UPDATE sessions SET stt_seconds_used = stt_seconds_used + %s "
                "WHERE session_id = %s AND stt_seconds_used + %s <= %s",
                (seconds, session_id, seconds, budget),
            )
            if cur.rowcount > 0:
                return True
            await cur.execute("SELECT 1 FROM sessions WHERE session_id = %s", (session_id,))
            if await cur.fetchone() is None:
                raise SessionNotFoundError("Không tìm thấy phiên.")
            return False

    async def get_runtime_config(self) -> RuntimeConfig | None:
        async with (
            db_errors(),
            self._pool.connection() as conn,
            conn.cursor(row_factory=dict_row) as cur,
        ):
            await cur.execute(
                "SELECT accept_new_sessions, max_active_sessions, llm_fallback_enabled "
                "FROM runtime_config WHERE id = 1"
            )
            row = await cur.fetchone()
        return None if row is None else RuntimeConfig.model_validate(row)

    async def add_feedback(
        self,
        session_id: str,
        feedback: FeedbackRecord,
        *,
        expected_version: int,
        now: datetime,
    ) -> None:
        async with (
            db_errors(),
            self._pool.connection() as conn,
            conn.cursor(row_factory=dict_row) as cur,
        ):
            await cur.execute(
                "SELECT version, feedback_submitted FROM sessions WHERE session_id = %s FOR UPDATE",
                (session_id,),
            )
            row = await cur.fetchone()
            if row is None:
                raise SessionNotFoundError("Không tìm thấy phiên.")
            if row["version"] != expected_version:
                raise SessionConflictError(
                    "Phiên vừa được cập nhật ở nơi khác.", code="concurrent_update"
                )
            if row["feedback_submitted"]:
                raise SessionConflictError(
                    "Phiên này đã gửi phản hồi rồi.", code="feedback_already_sent"
                )
            await cur.execute(
                "INSERT INTO feedback (rating, comment, versions, created_at, expires_at) "
                "VALUES (%s, %s, %s, %s, %s)",
                (
                    feedback.rating,
                    feedback.comment,
                    Jsonb(feedback.versions),
                    feedback.created_at,
                    feedback.expires_at,
                ),
            )
            await cur.execute(
                "UPDATE sessions SET feedback_submitted = true, version = version + 1, "
                "last_activity_at = %s WHERE session_id = %s",
                (now, session_id),
            )

    async def purge_expired(self, *, now: datetime) -> int | None:
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute("SELECT pg_try_advisory_xact_lock(%s)", (_PURGE_LOCK_KEY,))
            locked = await cur.fetchone()
            if locked is None or not locked[0]:
                return None
            removed = 0
            # Báo cáo và lượt hết hạn riêng lẻ trước; phiên hết hạn kéo theo phần còn lại (CASCADE).
            for table in ("reports", "turns", "sessions", "jobs", "rate_limits", "feedback"):
                await cur.execute(_PURGE_SQL[table], (now,))
                removed += cur.rowcount
            return removed

    async def existing_session_ids(self, session_ids: Sequence[str]) -> set[str]:
        if not session_ids:
            return set()
        async with db_errors(), self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "SELECT session_id FROM sessions WHERE session_id = ANY(%s)",
                (list(session_ids),),
            )
            return {row[0] for row in await cur.fetchall()}

    async def close(self) -> None:
        """Đóng pool đã được truyền vào (pool dùng chung thì đóng nhiều lần vẫn vô hại)."""
        await self._pool.close()


# Câu DELETE cố định cho từng bảng có TTL (không ghép tên bảng từ dữ liệu ngoài).
_PURGE_SQL: dict[str, str] = {
    "reports": "DELETE FROM reports WHERE expires_at < %s",
    "turns": "DELETE FROM turns WHERE expires_at < %s",
    "sessions": "DELETE FROM sessions WHERE expires_at < %s",
    "jobs": "DELETE FROM jobs WHERE expires_at < %s",
    "rate_limits": "DELETE FROM rate_limits WHERE expires_at < %s",
    "feedback": "DELETE FROM feedback WHERE expires_at < %s",
}
