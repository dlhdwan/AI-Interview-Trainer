"""Kiểm thử worker Agent 1 (plan, score, purge, retry/fail, sweep và log cô lập)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Sequence
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, SecretStr
from tests.test_bank_sealed_store import make_sealed_rubric
from tests.test_store_contract import BASE_NOW, DEFAULT_TTL, make_public_plan, make_session_id

import src.worker.handlers as worker_handlers
import src.worker.main as worker_main
from scripts._fake_interview import (
    SAMPLE_JD,
    SAMPLE_PITCH,
    SAMPLE_SKILLS,
    build_fake_llm,
    fake_settings,
)
from src.adapters.fake_embedding import FakeEmbeddingClient
from src.adapters.fake_llm import FakeLLM
from src.adapters.memory_stores import InMemorySessionStore, InMemoryTaskQueue
from src.adapters.sealed_store import InMemorySealedStore
from src.agent1_evaluator.bank_index import build_index
from src.agent1_evaluator.planning_schemas import NeedsExtraction, TopicRubricDraft
from src.agent1_evaluator.retriever import BankRetriever
from src.core.config import PROJECT_ROOT, Settings
from src.core.errors import (
    ExternalProviderError,
    LLMOutputError,
    SessionConflictError,
    SessionNotFoundError,
    StorageError,
)
from src.core.logging import configure_logging
from src.ports.llm import LLMMessage, LLMRole, LLMStructuredResult, LLMTextResult
from src.ports.session_store import SessionRecord, SessionStatus
from src.ports.task_queue import JobRequest
from src.schemas.public import (
    CandidateInput,
    InterviewTurn,
    IsolatedInterviewSessionState,
    ProbingPatternBank,
    PublicInterviewPlan,
)
from src.schemas.report import EvaluationReport
from src.schemas.sealed import SealedRubric
from src.worker.handlers import (
    PermanentJobError,
    WorkerDeps,
    handle_plan,
    handle_purge,
    handle_score,
    is_transient,
    run_job,
)
from src.worker.main import SweepStats, drain, process_one, sweep


class _FakeClock:
    """Đồng hồ giả điều khiển bằng tay cho worker test."""

    def __init__(self, current: datetime = BASE_NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: Any) -> datetime:
        """Tăng đồng hồ thêm khoảng thời gian chỉ định."""
        self.current = self.current + timedelta(**kwargs)
        return self.current


class _DeleteMidPlanStore(InMemorySessionStore):
    """Giả lập phiên bị xóa đúng lúc worker đang update kết quả lập kế hoạch."""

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
        await self.delete(session_id, job=None)
        raise SessionNotFoundError("Phiên đã bị xóa giữa chừng.")


def _worker_settings(**overrides: Any) -> Settings:
    """Tạo Settings giả dùng cho worker."""
    base = Settings(
        _env_file=None,
        ip_hash_salt=SecretStr("x" * 16),
        worker_max_attempts=3,
        worker_backoff_base_seconds=10,
        worker_job_stale_seconds=600,
    )
    cfg = fake_settings(base)
    if overrides:
        cfg = cfg.model_copy(update=overrides)
    return cfg


def _sample_candidate() -> CandidateInput:
    """CandidateInput giả khớp với kịch bản build_fake_llm()."""
    return CandidateInput(
        jd_text=SAMPLE_JD,
        project_pitch=SAMPLE_PITCH,
        skills=[item.strip() for item in SAMPLE_SKILLS.split(",")],
        cv_projects=[],
        technical_language="vi",
    )


def _planning_record(sid: str, now: datetime) -> SessionRecord:
    """SessionRecord trạng thái planning dùng CandidateInput mẫu."""
    return SessionRecord(
        session_id=sid,
        status="planning",
        token_hash="a" * 64,
        technical_language="vi",
        consent_at=now,
        candidate=_sample_candidate(),
        created_at=now,
        last_activity_at=now,
        expires_at=now + DEFAULT_TTL,
    )


def _make_worker_deps(
    *,
    llm: FakeLLM | None = None,
    store: InMemorySessionStore | None = None,
    queue: InMemoryTaskQueue | None = None,
    sealed: InMemorySealedStore | None = None,
    clock: _FakeClock | None = None,
    settings: Settings | None = None,
) -> WorkerDeps:
    """Khởi tạo WorkerDeps dùng toàn bộ adapter trong RAM."""
    cfg = settings or _worker_settings()
    clk = clock or _FakeClock()
    q = queue or InMemoryTaskQueue(max_attempts=cfg.worker_max_attempts)
    s = store or InMemorySessionStore(q, job_ttl=DEFAULT_TTL)
    sd = sealed or InMemorySealedStore()
    fake_llm = llm or build_fake_llm()
    retriever = BankRetriever(None, FakeEmbeddingClient())
    return WorkerDeps(
        settings=cfg,
        sessions=s,
        queue=q,
        sealed=sd,
        llm=fake_llm,
        retriever=retriever,
        embedder=FakeEmbeddingClient(),
        clock=clk,
        worker_id="worker-test-1",
    )


def _extract_rubric_secrets(rubric: SealedRubric) -> list[str]:
    """Thu thập toàn bộ văn bản bí mật của rubric (keys, traps, truth, product_thinking)."""
    secrets: list[str] = []
    for topic in rubric.topic_rubrics:
        secrets.append(topic.core_technical_truth)
        secrets.extend(item.key for item in topic.must_have_keys)
        secrets.extend(item.trap for item in topic.common_misconceptions_traps)
    secrets.extend(rubric.product_thinking.criteria)
    return secrets


def test_handle_plan_sets_ready_saves_rubric_and_keeps_session_store_clean() -> None:
    """handle_plan chuyển phiên sang ready, lưu rubric vào sealed và không rò sang store phiên."""
    deps = _make_worker_deps()
    sid = make_session_id("wplan")

    async def _run() -> tuple[SessionRecord | None, SealedRubric | None]:
        await deps.sessions.create(_planning_record(sid, deps.clock()), job=JobRequest("plan", sid))
        await handle_plan(sid, deps)
        rec = await deps.sessions.get(sid, now=deps.clock())
        assert rec is not None and rec.plan is not None
        rub = await deps.sealed.get_rubric(sid, plan_id=rec.plan.plan_id, now=deps.clock())
        return rec, rub

    record, rubric = asyncio.run(_run())
    assert record is not None
    assert record.status == "ready"
    assert record.plan is not None
    assert rubric is not None

    dumped_record = record.model_dump_json()
    for secret_text in _extract_rubric_secrets(rubric):
        assert secret_text not in dumped_record


def test_handle_plan_skips_non_planning_without_llm_calls() -> None:
    """handle_plan bỏ qua nếu phiên đã ready hoặc không tồn tại, không gọi FakeLLM."""
    llm = build_fake_llm()
    deps = _make_worker_deps(llm=llm)
    sid = make_session_id("skip")

    async def _run() -> None:
        ready_rec = _planning_record(sid, deps.clock()).model_copy(
            update={"status": "ready", "plan": make_public_plan()}
        )
        await deps.sessions.create(ready_rec, job=JobRequest("plan", sid))
        await handle_plan(sid, deps)
        await handle_plan(make_session_id("missing"), deps)

    asyncio.run(_run())
    assert len(llm.calls) == 0


def test_handle_plan_cleans_up_rubric_if_session_deleted_mid_plan() -> None:
    """Nếu phiên bị xóa khi update kết quả lập kế hoạch, rubric vừa lưu phải bị xóa ngay."""
    cfg = _worker_settings()
    queue = InMemoryTaskQueue(max_attempts=cfg.worker_max_attempts)
    store = _DeleteMidPlanStore(queue, job_ttl=DEFAULT_TTL)
    deps = _make_worker_deps(store=store, queue=queue, settings=cfg)
    sid = make_session_id("delmid")

    async def _run() -> list[str]:
        await store.create(_planning_record(sid, deps.clock()), job=JobRequest("plan", sid))
        with pytest.raises(SessionNotFoundError):
            await handle_plan(sid, deps)
        return await deps.sealed.list_session_ids(limit=10)

    assert sid not in asyncio.run(_run())


def test_handle_score_writes_report_and_resets_rubric_expiry() -> None:
    """handle_score ghi EvaluationReport, chuyển done và đặt lại hạn rubric theo session_ttl."""
    clk = _FakeClock()
    deps = _make_worker_deps(clock=clk)
    sid = make_session_id("wscore")

    async def _prepare_and_score() -> tuple[SessionRecord | None, EvaluationReport | None]:
        await deps.sessions.create(_planning_record(sid, clk()), job=JobRequest("plan", sid))
        await handle_plan(sid, deps)
        ready = await deps.sessions.get(sid, now=clk())
        assert ready is not None and ready.plan is not None

        state = IsolatedInterviewSessionState.from_plan(sid, ready.plan).model_copy(
            update={
                "started_at": clk(),
                "current_stage": "technical",
                "turns": [
                    InterviewTurn(
                        turn_id="turn_1",
                        stage="technical",
                        topic_id=ready.plan.topics[0].topic_id,
                        kind="main",
                        main_question_index=1,
                        question="Câu hỏi kỹ thuật mẫu?",
                        answer_raw="Em tách riêng tập huấn luyện và kiểm thử trước khi chuẩn hóa.",
                        asked_at=clk(),
                        answered_at=clk() + timedelta(seconds=10),
                    )
                ],
            }
        )
        await deps.sessions.update(
            sid,
            expected_version=ready.version,
            now=clk(),
            expires_at=clk() + DEFAULT_TTL,
            status="scoring",
            state=state,
        )
        clk.advance(hours=2)
        await handle_score(sid, deps)
        done_rec = await deps.sessions.get(sid, now=clk())
        report = await deps.sessions.get_report(sid, now=clk())
        return done_rec, report

    done_rec, report = asyncio.run(_prepare_and_score())
    assert done_rec is not None
    assert done_rec.status == "done"
    assert done_rec.plan is not None
    assert report is not None
    assert report.session_id == sid

    # Hạn cũ lúc plan là BASE_NOW + 25h30m; sau khi đặt lại (BASE_NOW + 2h + 24h) phải tới +26h.
    before_new_exp = BASE_NOW + timedelta(hours=25, minutes=45)
    at_new_exp = BASE_NOW + timedelta(hours=26)
    pid = done_rec.plan.plan_id
    assert asyncio.run(deps.sealed.get_rubric(sid, plan_id=pid, now=before_new_exp)) is not None
    assert asyncio.run(deps.sealed.get_rubric(sid, plan_id=pid, now=at_new_exp)) is None


def test_handle_score_missing_rubric_marks_failed_permanently() -> None:
    """Thiếu rubric khi scoring thì đặt phiên failed/rubric_missing và không thử lại job."""
    llm = build_fake_llm()
    clk = _FakeClock()
    deps = _make_worker_deps(llm=llm, clock=clk)
    sid = make_session_id("norub")
    plan = make_public_plan()

    async def _run() -> tuple[bool, SessionRecord | None, Any]:
        state = IsolatedInterviewSessionState.from_plan(sid, plan).model_copy(
            update={
                "started_at": clk(),
                "turns": [
                    InterviewTurn(
                        turn_id="turn_1",
                        stage="technical",
                        topic_id="T1",
                        kind="main",
                        main_question_index=1,
                        question="Câu hỏi mẫu?",
                        answer_raw="Trả lời mẫu đầy đủ.",
                        asked_at=clk(),
                        answered_at=clk() + timedelta(seconds=5),
                    )
                ],
            }
        )
        rec = _planning_record(sid, clk()).model_copy(
            update={"status": "scoring", "plan": plan, "state": state}
        )
        await deps.sessions.create(rec, job=JobRequest("score", sid))
        processed = await process_one(deps)
        loaded = await deps.sessions.get(sid, now=clk())
        clk.advance(hours=1)
        next_claim = await deps.queue.claim(worker_id="w2", now=clk())
        return processed, loaded, next_claim

    processed, loaded, next_claim = asyncio.run(_run())
    assert processed is True
    assert loaded is not None
    assert loaded.status == "failed"
    assert loaded.failure_code == "rubric_missing"
    assert next_claim is None
    assert len(llm.calls) == 0


def test_handle_score_no_answers_marks_failed_without_llm_call() -> None:
    """Phiên scoring có 0 lượt trả lời thì failed/no_answers và không gọi FakeLLM."""
    llm = build_fake_llm()
    deps = _make_worker_deps(llm=llm)
    sid = make_session_id("noans")
    pid = "b" * 32
    plan = make_public_plan().model_copy(update={"plan_id": pid})

    async def _run() -> tuple[SessionRecord | None, Any]:
        state = IsolatedInterviewSessionState.from_plan(sid, plan)
        rec = _planning_record(sid, deps.clock()).model_copy(
            update={"status": "scoring", "plan": plan, "state": state}
        )
        await deps.sessions.create(rec, job=JobRequest("score", sid))
        await deps.sealed.put_rubric(
            make_sealed_rubric(sid, plan_id=pid), expires_at=deps.clock() + timedelta(hours=25)
        )
        await process_one(deps)
        loaded = await deps.sessions.get(sid, now=deps.clock())
        next_claim = await deps.queue.claim(worker_id="w2", now=deps.clock() + timedelta(hours=1))
        return loaded, next_claim

    loaded, next_claim = asyncio.run(_run())
    assert loaded is not None
    assert loaded.status == "failed"
    assert loaded.failure_code == "no_answers"
    assert next_claim is None
    assert len(llm.calls) == 0


def test_run_job_retries_transient_with_exponential_backoff_then_fails() -> None:
    """Lỗi tạm thời retry với backoff 10s rồi 20s; hết 3 lần thì fail job và mark_failed phiên."""
    clk = _FakeClock()
    failing_llm = FakeLLM(
        structured_responses={
            NeedsExtraction: [
                ExternalProviderError("upstream error 1"),
                ExternalProviderError("upstream error 2"),
                ExternalProviderError("upstream error 3"),
            ]
        }
    )
    deps = _make_worker_deps(llm=failing_llm, clock=clk)
    sid = make_session_id("retry")

    async def _run() -> None:
        await deps.sessions.create(_planning_record(sid, clk()), job=JobRequest("plan", sid))

        # Lần 1: backoff = 10 * 2^0 = 10s.
        j1 = await deps.queue.claim(worker_id="w1", now=clk())
        assert j1 is not None and j1.attempts == 1
        await run_job(j1, deps)
        assert await deps.queue.claim(worker_id="w1", now=clk() + timedelta(seconds=9)) is None
        rec1 = await deps.sessions.get(sid, now=clk())
        assert rec1 is not None and rec1.status == "planning"

        # Lần 2 ở +10s: backoff = 10 * 2^1 = 20s.
        clk.advance(seconds=10)
        j2 = await deps.queue.claim(worker_id="w1", now=clk())
        assert j2 is not None and j2.attempts == 2
        await run_job(j2, deps)
        assert await deps.queue.claim(worker_id="w1", now=clk() + timedelta(seconds=19)) is None

        # Lần 3 ở +20s: hết attempts -> fail cả job lẫn phiên.
        clk.advance(seconds=20)
        j3 = await deps.queue.claim(worker_id="w1", now=clk())
        assert j3 is not None and j3.attempts == 3
        await run_job(j3, deps)
        assert await deps.queue.claim(worker_id="w1", now=clk() + timedelta(hours=1)) is None

        rec_final = await deps.sessions.get(sid, now=clk())
        assert rec_final is not None
        assert rec_final.status == "failed"
        assert rec_final.failure_code is not None

    asyncio.run(_run())


def test_run_job_value_error_fails_immediately_and_is_transient_classification() -> None:
    """ValueError fail ngay lần đầu với internal_error; is_transient phân loại đúng các lỗi."""
    assert is_transient(ExternalProviderError("x")) is True
    assert is_transient(LLMOutputError("x")) is True
    assert is_transient(StorageError("x")) is True
    assert is_transient(TimeoutError("x")) is True
    assert is_transient(ValueError("x")) is False
    assert is_transient(PermanentJobError("bad", code="rubric_missing")) is False

    llm = FakeLLM(structured_responses={NeedsExtraction: [ValueError("bad internal value")]})
    deps = _make_worker_deps(llm=llm)
    sid = make_session_id("valerr")

    async def _run() -> tuple[SessionRecord | None, Any]:
        await deps.sessions.create(_planning_record(sid, deps.clock()), job=JobRequest("plan", sid))
        job = await deps.queue.claim(worker_id="w1", now=deps.clock())
        assert job is not None
        await run_job(job, deps)
        loaded = await deps.sessions.get(sid, now=deps.clock())
        rem = await deps.queue.claim(worker_id="w1", now=deps.clock() + timedelta(hours=1))
        return loaded, rem

    loaded, rem = asyncio.run(_run())
    assert loaded is not None
    assert loaded.status == "failed"
    assert loaded.failure_code == "internal_error"
    assert rem is None


def test_handle_purge_is_idempotent() -> None:
    """handle_purge xóa rubric trong sealed store và gọi lại lần 2 không lỗi."""
    deps = _make_worker_deps()
    sid = make_session_id("purge")
    rubric = make_sealed_rubric(sid)

    async def _run() -> SealedRubric | None:
        await deps.sealed.put_rubric(rubric, expires_at=deps.clock() + timedelta(hours=5))
        await handle_purge(sid, deps)
        await handle_purge(sid, deps)
        return await deps.sealed.get_rubric(sid, plan_id=rubric.plan_id, now=deps.clock())

    assert asyncio.run(_run()) is None


def test_sweep_purges_expired_orphans_and_requeues_stale_jobs() -> None:
    """sweep xóa phiên hết hạn, rubric hết hạn, rubric mồ côi và đặt lại job running quá hạn."""
    clk = _FakeClock()
    deps = _make_worker_deps(clock=clk)

    sid_expired = make_session_id("sw_exp")
    sid_alive = make_session_id("sw_ok")
    sid_orphan = make_session_id("sw_orp")
    sid_rub_exp = make_session_id("sw_rexp")
    sid_stale = make_session_id("sw_stale")
    sid_fresh_run = make_session_id("sw_fresh")

    async def _run() -> SweepStats:
        await deps.sessions.create(
            _planning_record(sid_expired, clk() - timedelta(hours=2)).model_copy(
                update={"expires_at": clk() - timedelta(minutes=5)}
            ),
            job=JobRequest("plan", sid_expired),
        )
        await deps.sessions.create(
            _planning_record(sid_alive, clk()).model_copy(
                update={"expires_at": clk() + timedelta(hours=10)}
            ),
            job=JobRequest("plan", sid_alive),
        )
        rub_alive = make_sealed_rubric(sid_alive)
        rub_orphan = make_sealed_rubric(sid_orphan)
        rub_exp = make_sealed_rubric(sid_rub_exp)
        await deps.sealed.put_rubric(rub_alive, expires_at=clk() + timedelta(hours=10))
        await deps.sealed.put_rubric(rub_orphan, expires_at=clk() + timedelta(hours=10))
        await deps.sealed.put_rubric(rub_exp, expires_at=clk() - timedelta(minutes=5))

        # Tạo 1 job stale (locked từ 20 phút trước) và 1 job mới claim (1 phút trước).
        # run_after đặt sớm hơn job plan có sẵn (clk-2h) vì claim lấy theo run_after tăng dần.
        await deps.queue.enqueue(
            JobRequest("score", sid_stale),
            now=clk() - timedelta(hours=3),
            expires_at=clk() + timedelta(hours=5),
        )
        stale_job = await deps.queue.claim(worker_id="w-old", now=clk() - timedelta(minutes=20))
        assert stale_job is not None
        assert stale_job.session_id == sid_stale

        await deps.queue.enqueue(
            JobRequest("score", sid_fresh_run),
            now=clk() - timedelta(hours=3) + timedelta(minutes=1),
            expires_at=clk() + timedelta(hours=5),
        )
        fresh_job = await deps.queue.claim(worker_id="w-now", now=clk() - timedelta(minutes=1))
        assert fresh_job is not None
        assert fresh_job.session_id == sid_fresh_run

        stats = await sweep(deps)

        assert await deps.sessions.get(sid_alive, now=clk()) is not None
        assert (
            await deps.sealed.get_rubric(sid_alive, plan_id=rub_alive.plan_id, now=clk())
            is not None
        )
        assert (
            await deps.sealed.get_rubric(sid_orphan, plan_id=rub_orphan.plan_id, now=clk()) is None
        )
        assert await deps.sealed.get_rubric(sid_rub_exp, plan_id=rub_exp.plan_id, now=clk()) is None
        assert await deps.sessions.existing_session_ids([sid_expired, sid_alive]) == {sid_alive}

        # Chỉ job stale được đưa lại về hàng đợi.
        reclaimed_ids: list[str] = []
        while (claimed := await deps.queue.claim(worker_id="w-check", now=clk())) is not None:
            reclaimed_ids.append(claimed.session_id)
        assert sid_stale in reclaimed_ids
        assert sid_fresh_run not in reclaimed_ids
        return stats

    stats = asyncio.run(_run())
    assert stats.sessions_purged is not None and stats.sessions_purged >= 1
    assert stats.rubrics_purged is not None and stats.rubrics_purged >= 1
    assert stats.orphans_deleted >= 1
    assert stats.stale_requeued == 1


def test_worker_logs_exclude_rubric_jd_transcript_and_exception_text() -> None:
    """Log JSON của worker không chứa rubric, JD, transcript hay thông điệp lỗi chi tiết."""
    stream = StringIO()
    configure_logging(level="INFO", stream=stream)

    deps = _make_worker_deps()
    sid = make_session_id("wlog")
    transcript_canary = "TRANSCRIPT_CANARY_LOG_TEXT"

    async def _run() -> None:
        await deps.sessions.create(_planning_record(sid, deps.clock()), job=JobRequest("plan", sid))
        await drain(deps)
        ready = await deps.sessions.get(sid, now=deps.clock())
        assert ready is not None and ready.plan is not None
        rubric = await deps.sealed.get_rubric(sid, plan_id=ready.plan.plan_id, now=deps.clock())
        assert rubric is not None
        state = IsolatedInterviewSessionState.from_plan(sid, ready.plan).model_copy(
            update={
                "started_at": deps.clock(),
                "current_stage": "technical",
                "turns": [
                    InterviewTurn(
                        turn_id="turn_1",
                        stage="technical",
                        topic_id=ready.plan.topics[0].topic_id,
                        kind="main",
                        main_question_index=1,
                        question="Câu hỏi kỹ thuật mẫu?",
                        answer_raw=f"Câu trả lời {transcript_canary}.",
                        asked_at=deps.clock(),
                        answered_at=deps.clock() + timedelta(seconds=10),
                    )
                ],
            }
        )
        await deps.sessions.update(
            sid,
            expected_version=ready.version,
            now=deps.clock(),
            expires_at=deps.clock() + DEFAULT_TTL,
            status="scoring",
            state=state,
            job=JobRequest("score", sid),
        )
        await drain(deps)

        # Chạy một job thất bại với exception chứa chuỗi canary để kiểm không log str(exc).
        err_sid = make_session_id("wlog_err")
        err_llm = FakeLLM(
            structured_responses={NeedsExtraction: [ValueError("EXCEPTION_CANARY_DO_NOT_LOG")]}
        )
        err_deps = _make_worker_deps(llm=err_llm)
        await err_deps.sessions.create(
            _planning_record(err_sid, err_deps.clock()), job=JobRequest("plan", err_sid)
        )
        await drain(err_deps)

        logs = stream.getvalue()
        assert logs.strip() != ""
        assert SAMPLE_JD not in logs
        assert SAMPLE_PITCH not in logs
        assert transcript_canary not in logs
        assert "EXCEPTION_CANARY_DO_NOT_LOG" not in logs
        for secret_text in _extract_rubric_secrets(rubric):
            assert secret_text not in logs

    asyncio.run(_run())


class _TaggedGateLLM:
    """Bọc FakeLLM để gắn nhãn rubric theo worker và tạm dừng lần gọi đầu nếu cần tạo race."""

    def __init__(
        self,
        inner: FakeLLM,
        *,
        tag: str,
        entered: asyncio.Event | None = None,
        resume: asyncio.Event | None = None,
    ) -> None:
        self._inner = inner
        self._tag = tag
        self._entered = entered
        self._resume = resume
        self._paused_once = False

    @property
    def provider(self) -> str:
        """Ủy quyền tên provider của FakeLLM bên trong."""
        return self._inner.provider

    async def generate_text(
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        max_output_tokens: int | None = None,
    ) -> LLMTextResult:
        """Ủy quyền gọi generate_text tới FakeLLM bên trong."""
        return await self._inner.generate_text(
            role=role,
            system=system,
            messages=messages,
            max_output_tokens=max_output_tokens,
        )

    async def generate_structured[T: BaseModel](
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        output_type: type[T],
        max_output_tokens: int | None = None,
    ) -> LLMStructuredResult[T]:
        """Tạm dừng ở lần gọi đầu (nếu có event) và gắn tag vào TopicRubricDraft."""
        if self._entered is not None and self._resume is not None and not self._paused_once:
            self._paused_once = True
            self._entered.set()
            await self._resume.wait()
        result = await self._inner.generate_structured(
            role=role,
            system=system,
            messages=messages,
            output_type=output_type,
            max_output_tokens=max_output_tokens,
        )
        if isinstance(result.parsed, TopicRubricDraft):
            tagged = result.parsed.model_copy(
                update={"core_technical_truth": f"{result.parsed.core_technical_truth} {self._tag}"}
            )
            return LLMStructuredResult(
                parsed=tagged,  # type: ignore[arg-type]
                model_id=result.model_id,
                usage=result.usage,
            )
        return result


def _extract_session_plan_id(record: SessionRecord) -> str | None:
    """Lấy plan_id gắn với phiên (kiểm trên SessionRecord trước, rồi trên PublicInterviewPlan)."""
    rec_plan_id = getattr(record, "plan_id", None)
    if isinstance(rec_plan_id, str) and rec_plan_id:
        return rec_plan_id
    if record.plan is not None:
        nested_id = getattr(record.plan, "plan_id", None)
        if isinstance(nested_id, str) and nested_id:
            return nested_id
    return None


def _extract_rubric_plan_id(rubric: SealedRubric) -> str | None:
    """Lấy plan_id lưu cùng SealedRubric nếu có."""
    rub_plan_id = getattr(rubric, "plan_id", None)
    if isinstance(rub_plan_id, str) and rub_plan_id:
        return rub_plan_id
    return None


def test_overlapping_plan_jobs_preserve_matching_rubric_and_score_succeeds() -> None:
    """Hai job plan chạy chồng nhau không làm mất/lệch rubric; chấm điểm sau đó thành công."""
    cfg = _worker_settings()
    clk = _FakeClock()
    queue = InMemoryTaskQueue(max_attempts=cfg.worker_max_attempts)
    store = InMemorySessionStore(queue, job_ttl=DEFAULT_TTL)
    sealed = InMemorySealedStore()
    retriever = BankRetriever(None, FakeEmbeddingClient())
    embedder = FakeEmbeddingClient()

    w1_entered = asyncio.Event()
    w2_done = asyncio.Event()

    deps_w1 = WorkerDeps(
        settings=cfg,
        sessions=store,
        queue=queue,
        sealed=sealed,
        llm=_TaggedGateLLM(build_fake_llm(), tag="[W1]", entered=w1_entered, resume=w2_done),
        retriever=retriever,
        embedder=embedder,
        clock=clk,
        worker_id="worker-race-1",
    )
    deps_w2 = WorkerDeps(
        settings=cfg,
        sessions=store,
        queue=queue,
        sealed=sealed,
        llm=_TaggedGateLLM(build_fake_llm(), tag="[W2]"),
        retriever=retriever,
        embedder=embedder,
        clock=clk,
        worker_id="worker-race-2",
    )
    deps_score = _make_worker_deps(
        llm=build_fake_llm(), store=store, queue=queue, sealed=sealed, clock=clk, settings=cfg
    )
    sid = make_session_id("race_plan")

    async def _run() -> None:
        await store.create(_planning_record(sid, clk()), job=JobRequest("plan", sid))

        w1_task = asyncio.create_task(handle_plan(sid, deps_w1))
        await w1_entered.wait()

        # W2 chạy trọn vẹn trước khi W1 tiếp tục hoàn tất.
        await handle_plan(sid, deps_w2)
        rec_w2 = await store.get(sid, now=clk())
        assert rec_w2 is not None and rec_w2.status == "ready"
        assert rec_w2.plan is not None
        rub_w2 = await sealed.get_rubric(sid, plan_id=rec_w2.plan.plan_id, now=clk())
        assert rub_w2 is not None

        w2_done.set()
        await w1_task

        rec_final = await store.get(sid, now=clk())
        assert rec_final is not None
        assert rec_final.status == "ready"
        assert rec_final.plan is not None

        rub_final = await sealed.get_rubric(sid, plan_id=rec_final.plan.plan_id, now=clk())
        assert rub_final is not None
        assert all("[W2]" in topic.core_technical_truth for topic in rub_final.topic_rubrics)
        assert all("[W1]" not in topic.core_technical_truth for topic in rub_final.topic_rubrics)

        session_plan_id = _extract_session_plan_id(rec_final)
        rubric_plan_id = _extract_rubric_plan_id(rub_final)
        assert session_plan_id is not None
        assert rubric_plan_id == session_plan_id

        dumped_record = rec_final.model_dump_json()
        for secret_text in _extract_rubric_secrets(rub_final):
            assert secret_text not in dumped_record

        state = IsolatedInterviewSessionState.from_plan(sid, rec_final.plan).model_copy(
            update={
                "started_at": clk(),
                "current_stage": "technical",
                "turns": [
                    InterviewTurn(
                        turn_id="turn_1",
                        stage="technical",
                        topic_id=rec_final.plan.topics[0].topic_id,
                        kind="main",
                        main_question_index=1,
                        question="Câu hỏi kỹ thuật mẫu?",
                        answer_raw="Em tách riêng tập huấn luyện và kiểm thử trước khi chuẩn hóa.",
                        asked_at=clk(),
                        answered_at=clk() + timedelta(seconds=10),
                    )
                ],
            }
        )
        await store.update(
            sid,
            expected_version=rec_final.version,
            now=clk(),
            expires_at=clk() + DEFAULT_TTL,
            status="scoring",
            state=state,
            job=JobRequest("score", sid),
        )
        await handle_score(sid, deps_score)

        done_rec = await store.get(sid, now=clk())
        assert done_rec is not None
        assert done_rec.status == "done"
        assert done_rec.failure_code is None
        report = await store.get_report(sid, now=clk())
        assert report is not None
        assert report.session_id == sid

    asyncio.run(_run())


class _RaceCoordinator:
    """Điều phối thứ tự chạy P1/U1/P2/U2 theo kịch bản xen kẽ, tránh deadlock khi thoát sớm."""

    def __init__(self, order: tuple[str, ...]) -> None:
        self._order = list(order)
        self._index = 0
        self._cond = asyncio.Condition()
        self.plan_ids: dict[str, str] = {}

    async def wait_turn(self, step: str) -> None:
        """Chờ tới lượt của `step` trong danh sách thứ tự."""
        async with self._cond:
            await asyncio.wait_for(
                self._cond.wait_for(
                    lambda: self._index >= len(self._order) or self._order[self._index] == step
                ),
                timeout=5.0,
            )

    async def finish_step(self, step: str) -> None:
        """Đánh dấu `step` đã xong và đánh thức tác vụ kế tiếp."""
        async with self._cond:
            if self._index < len(self._order) and self._order[self._index] == step:
                self._index += 1
            self._cond.notify_all()

    async def skip_worker_steps(self, worker_num: str) -> None:
        """Bỏ qua các bước còn lại của worker nếu worker đó thoát sớm trước khi chạy tới."""
        targets = {f"P{worker_num}", f"U{worker_num}"}
        async with self._cond:
            while self._index < len(self._order) and self._order[self._index] in targets:
                self._index += 1
            self._order = [
                item
                for idx, item in enumerate(self._order)
                if idx < self._index or item not in targets
            ]
            self._cond.notify_all()


class _CoordinatedSealedProxy:
    """Bọc InMemorySealedStore để điều phối điểm put_rubric P1/P2 theo thứ tự test."""

    def __init__(self, inner: InMemorySealedStore, coord: _RaceCoordinator, wnum: str) -> None:
        self._inner = inner
        self._coord = coord
        self._wnum = wnum

    async def put_rubric(self, rubric: SealedRubric, *, expires_at: datetime) -> None:
        step = f"P{self._wnum}"
        if rubric.plan_id is not None:
            self._coord.plan_ids[self._wnum] = rubric.plan_id
        await self._coord.wait_turn(step)
        try:
            await self._inner.put_rubric(rubric, expires_at=expires_at)
        finally:
            await self._coord.finish_step(step)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _CoordinatedSessionProxy:
    """Bọc InMemorySessionStore để điều phối điểm update U1/U2 theo thứ tự test."""

    def __init__(self, inner: InMemorySessionStore, coord: _RaceCoordinator, wnum: str) -> None:
        self._inner = inner
        self._coord = coord
        self._wnum = wnum

    async def update(self, *args: Any, **kwargs: Any) -> SessionRecord:
        step = f"U{self._wnum}"
        await self._coord.wait_turn(step)
        try:
            return await self._inner.update(*args, **kwargs)
        finally:
            await self._coord.finish_step(step)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@pytest.mark.parametrize(
    "order",
    [
        ("P1", "U1", "P2", "U2"),
        ("P2", "U2", "P1", "U1"),
        ("P1", "P2", "U1", "U2"),
        ("P1", "P2", "U2", "U1"),
        ("P2", "P1", "U1", "U2"),
        ("P2", "P1", "U2", "U1"),
    ],
)
def test_plan_race_all_interleavings_preserve_matching_rubric(order: tuple[str, ...]) -> None:
    """Mọi thứ tự xen kẽ hai job plan đều giữ phiên ready có rubric khớp và xóa rubric thua."""
    cfg = _worker_settings()
    clk = _FakeClock()
    queue = InMemoryTaskQueue(max_attempts=cfg.worker_max_attempts)
    store = InMemorySessionStore(queue, job_ttl=DEFAULT_TTL)
    sealed = InMemorySealedStore()
    retriever = BankRetriever(None, FakeEmbeddingClient())
    embedder = FakeEmbeddingClient()
    coord = _RaceCoordinator(order)

    def _make_racer(wnum: str) -> WorkerDeps:
        return WorkerDeps(
            settings=cfg,
            sessions=_CoordinatedSessionProxy(store, coord, wnum),  # type: ignore[arg-type]
            queue=queue,
            sealed=_CoordinatedSealedProxy(sealed, coord, wnum),  # type: ignore[arg-type]
            llm=_TaggedGateLLM(build_fake_llm(), tag=f"[W{wnum}]"),
            retriever=retriever,
            embedder=embedder,
            clock=clk,
            worker_id=f"racer-{wnum}",
        )

    deps_w1 = _make_racer("1")
    deps_w2 = _make_racer("2")
    deps_score = _make_worker_deps(
        llm=build_fake_llm(), store=store, queue=queue, sealed=sealed, clock=clk, settings=cfg
    )
    sid = make_session_id("race_all")

    async def _run_racer(wnum: str, racer_deps: WorkerDeps) -> None:
        try:
            await handle_plan(sid, racer_deps)
        except SessionConflictError:
            pass
        finally:
            await coord.skip_worker_steps(wnum)

    async def _run() -> None:
        await store.create(_planning_record(sid, clk()), job=JobRequest("plan", sid))
        await asyncio.gather(_run_racer("1", deps_w1), _run_racer("2", deps_w2))

        rec_final = await store.get(sid, now=clk())
        assert rec_final is not None
        assert rec_final.status == "ready"
        assert rec_final.plan is not None
        winner_pid = rec_final.plan.plan_id
        assert winner_pid is not None

        rub_final = await sealed.get_rubric(sid, plan_id=winner_pid, now=clk())
        assert rub_final is not None
        assert rub_final.plan_id == winner_pid

        for pid in coord.plan_ids.values():
            if pid != winner_pid:
                assert await sealed.get_rubric(sid, plan_id=pid, now=clk()) is None

        state = IsolatedInterviewSessionState.from_plan(sid, rec_final.plan).model_copy(
            update={
                "started_at": clk(),
                "current_stage": "technical",
                "turns": [
                    InterviewTurn(
                        turn_id="turn_1",
                        stage="technical",
                        topic_id=rec_final.plan.topics[0].topic_id,
                        kind="main",
                        main_question_index=1,
                        question="Câu hỏi kỹ thuật mẫu?",
                        answer_raw="Em tách riêng tập huấn luyện và kiểm thử trước khi chuẩn hóa.",
                        asked_at=clk(),
                        answered_at=clk() + timedelta(seconds=10),
                    )
                ],
            }
        )
        await store.update(
            sid,
            expected_version=rec_final.version,
            now=clk(),
            expires_at=clk() + DEFAULT_TTL,
            status="scoring",
            state=state,
        )
        await handle_score(sid, deps_score)
        done_rec = await store.get(sid, now=clk())
        assert done_rec is not None and done_rec.status == "done"
        assert await store.get_report(sid, now=clk()) is not None

    asyncio.run(_run())


def _patch_worker_infra(
    monkeypatch: pytest.MonkeyPatch,
    *,
    store: InMemorySessionStore,
    queue: InMemoryTaskQueue,
    sealed: InMemorySealedStore,
    llm: FakeLLM,
) -> None:
    """Thay các adapter Postgres và LLM trong src.worker.main bằng bản InMemory cho test."""

    class _DummyPool:
        async def close(self) -> None:
            return None

    async def _fake_open_pool(*_args: Any, **_kwargs: Any) -> _DummyPool:
        return _DummyPool()

    monkeypatch.setattr(worker_main, "open_pool", _fake_open_pool)
    monkeypatch.setattr(worker_main, "PostgresSessionStore", lambda *_a, **_kw: store)
    monkeypatch.setattr(worker_main, "PostgresTaskQueue", lambda *_a, **_kw: queue)
    monkeypatch.setattr(worker_main, "PostgresSealedStore", lambda *_a, **_kw: sealed)
    monkeypatch.setattr(worker_main, "build_llm_client", lambda *_a, **_kw: llm)


def _write_minimal_concept_bank(path: Path) -> None:
    """Ghi một file concept_questions.json tối thiểu hợp lệ để dựng index RAG test."""
    payload = {
        "schema_version": 1,
        "questions": [
            {
                "id": "q_leakage_test_01",
                "topic": "ML_Fundamentals",
                "difficulty_tier": "fundamental",
                "question": "Data leakage là gì và vì sao làm sai lệch đánh giá mô hình?",
                "core_technical_truth": (
                    "Rò rỉ dữ liệu xảy ra khi thông tin tập kiểm thử tham gia bước huấn luyện."
                ),
                "must_have_keys": [
                    {
                        "key": "Tách tập huấn luyện và tập kiểm thử trước khi fit bộ tiền xử lý.",
                        "points": 10.0,
                    }
                ],
                "red_flags": [],
                "review_status": "draft",
            }
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def test_worker_passes_probing_patterns_and_non_unknown_bank_version(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Worker nạp project_probing_patterns.json và truyền bank_version khác 'unknown'."""
    bank_dir = tmp_path / "interview_bank"
    vector_dir = tmp_path / "vector_db"
    bank_dir.mkdir(parents=True)
    src_patterns = PROJECT_ROOT / "data" / "interview_bank" / "project_probing_patterns.json"
    (bank_dir / "project_probing_patterns.json").write_text(
        src_patterns.read_text(encoding="utf-8"), encoding="utf-8"
    )
    _write_minimal_concept_bank(bank_dir / "concept_questions.json")

    cfg = _worker_settings(
        embedding_provider="fake",
        interview_bank_dir=bank_dir,
        vector_db_dir=vector_dir,
        session_database_url=SecretStr("postgresql://worker_app:x@127.0.0.1:5432/interview"),
        sealed_database_url=SecretStr("postgresql://worker_app:x@127.0.0.1:5432/sealed"),
    )
    build_index(cfg, FakeEmbeddingClient(), include_notes=False)

    queue = InMemoryTaskQueue(max_attempts=cfg.worker_max_attempts)
    store = InMemorySessionStore(queue, job_ttl=DEFAULT_TTL)
    sealed = InMemorySealedStore()
    llm = build_fake_llm()
    _patch_worker_infra(monkeypatch, store=store, queue=queue, sealed=sealed, llm=llm)

    captured: dict[str, Any] = {}
    orig_build_plan = worker_handlers.build_interview_plan
    orig_eval = worker_handlers.evaluate_session

    async def _spy_plan(*args: Any, **kwargs: Any) -> Any:
        captured["probing_patterns"] = kwargs.get("probing_patterns")
        return await orig_build_plan(*args, **kwargs)

    async def _spy_eval(*args: Any, **kwargs: Any) -> Any:
        captured["bank_version"] = kwargs.get("bank_version")
        return await orig_eval(*args, **kwargs)

    monkeypatch.setattr(worker_handlers, "build_interview_plan", _spy_plan)
    monkeypatch.setattr(worker_handlers, "evaluate_session", _spy_eval)

    async def _run() -> EvaluationReport | None:
        deps = await worker_main.build_worker_deps(cfg)
        sid = make_session_id("probing")
        await store.create(_planning_record(sid, deps.clock()), job=JobRequest("plan", sid))
        await handle_plan(sid, deps)

        ready = await store.get(sid, now=deps.clock())
        assert ready is not None and ready.plan is not None
        state = IsolatedInterviewSessionState.from_plan(sid, ready.plan).model_copy(
            update={
                "started_at": deps.clock(),
                "current_stage": "technical",
                "turns": [
                    InterviewTurn(
                        turn_id="turn_1",
                        stage="technical",
                        topic_id=ready.plan.topics[0].topic_id,
                        kind="main",
                        main_question_index=1,
                        question="Câu hỏi kỹ thuật mẫu?",
                        answer_raw="Em tách riêng tập huấn luyện và kiểm thử trước khi chuẩn hóa.",
                        asked_at=deps.clock(),
                        answered_at=deps.clock() + timedelta(seconds=10),
                    )
                ],
            }
        )
        await store.update(
            sid,
            expected_version=ready.version,
            now=deps.clock(),
            expires_at=deps.clock() + DEFAULT_TTL,
            status="scoring",
            state=state,
        )
        await handle_score(sid, deps)
        return await store.get_report(sid, now=deps.clock())

    report = asyncio.run(_run())
    assert isinstance(captured.get("probing_patterns"), ProbingPatternBank)
    assert len(captured["probing_patterns"].patterns) > 0
    assert captured.get("bank_version") not in (None, "", "unknown")
    assert report is not None
    assert report.versions.bank_version not in ("", "unknown")


def test_worker_warns_and_continues_when_probing_patterns_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Thiếu file project_probing_patterns.json thì log cảnh báo và chạy tiếp với None."""
    missing_bank = tmp_path / "missing_bank"
    vector_dir = tmp_path / "empty_vector_db"
    cfg = _worker_settings(
        embedding_provider="fake",
        interview_bank_dir=missing_bank,
        vector_db_dir=vector_dir,
        session_database_url=SecretStr("postgresql://worker_app:x@127.0.0.1:5432/interview"),
        sealed_database_url=SecretStr("postgresql://worker_app:x@127.0.0.1:5432/sealed"),
    )
    queue = InMemoryTaskQueue(max_attempts=cfg.worker_max_attempts)
    store = InMemorySessionStore(queue, job_ttl=DEFAULT_TTL)
    sealed = InMemorySealedStore()
    _patch_worker_infra(monkeypatch, store=store, queue=queue, sealed=sealed, llm=build_fake_llm())

    captured: dict[str, Any] = {}
    orig_build_plan = worker_handlers.build_interview_plan

    async def _spy_plan(*args: Any, **kwargs: Any) -> Any:
        captured["probing_patterns"] = kwargs.get("probing_patterns")
        return await orig_build_plan(*args, **kwargs)

    monkeypatch.setattr(worker_handlers, "build_interview_plan", _spy_plan)

    async def _run() -> SessionRecord | None:
        deps = await worker_main.build_worker_deps(cfg)
        sid = make_session_id("noprobe")
        await store.create(_planning_record(sid, deps.clock()), job=JobRequest("plan", sid))
        await handle_plan(sid, deps)
        return await store.get(sid, now=deps.clock())

    with caplog.at_level(logging.WARNING):
        rec = asyncio.run(_run())

    assert rec is not None and rec.status == "ready"
    assert "probing_patterns" in captured and captured["probing_patterns"] is None
    assert any(record.levelno >= logging.WARNING for record in caplog.records)


def _create_scoring_session_sync(
    deps: WorkerDeps,
    sid: str,
) -> None:
    """Dựng phiên đang ở trạng thái scoring kèm rubric khớp plan_id và 1 lượt đã trả lời."""

    async def _setup() -> None:
        await deps.sessions.create(_planning_record(sid, deps.clock()), job=JobRequest("plan", sid))
        await handle_plan(sid, deps)
        ready = await deps.sessions.get(sid, now=deps.clock())
        assert ready is not None and ready.plan is not None
        state = IsolatedInterviewSessionState.from_plan(sid, ready.plan).model_copy(
            update={
                "started_at": deps.clock(),
                "current_stage": "technical",
                "turns": [
                    InterviewTurn(
                        turn_id="turn_1",
                        stage="technical",
                        topic_id=ready.plan.topics[0].topic_id,
                        kind="main",
                        main_question_index=1,
                        question="Câu hỏi kỹ thuật mẫu?",
                        answer_raw="Em tách riêng tập huấn luyện và kiểm thử trước khi chuẩn hóa.",
                        asked_at=deps.clock(),
                        answered_at=deps.clock() + timedelta(seconds=10),
                    )
                ],
            }
        )
        await deps.sessions.update(
            sid,
            expected_version=ready.version,
            now=deps.clock(),
            expires_at=deps.clock() + DEFAULT_TTL,
            status="scoring",
            state=state,
            job=JobRequest("score", sid),
        )
        # Dọn job plan cũ (handle_plan đã chạy trực tiếp ở trên). Không claim job score để
        # lượt chạy đầu của test có attempts == 1 như khi worker chạy thật.
        stale_plan = await deps.queue.claim(worker_id="prep", now=deps.clock())
        assert stale_plan is not None and stale_plan.kind == "plan"
        await deps.queue.complete(stale_plan.job_id)

    asyncio.run(_setup())


def test_score_job_retries_llm_output_error_once_and_succeeds_on_second_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Job score lỗi LLMOutputError lần đầu được thử lại 1 lần và thành công ở lần thứ hai."""
    clk = _FakeClock()
    deps = _make_worker_deps(clock=clk)
    sid = make_session_id("score_retry_ok")
    _create_scoring_session_sync(deps, sid)

    orig_eval = worker_handlers.evaluate_session
    calls = 0

    async def _flaky_eval(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise LLMOutputError("output json invalid")
        return await orig_eval(*args, **kwargs)

    monkeypatch.setattr(worker_handlers, "evaluate_session", _flaky_eval)

    async def _run() -> tuple[SessionRecord | None, EvaluationReport | None, Any]:
        j1 = await deps.queue.claim(worker_id="w1", now=clk())
        assert j1 is not None and j1.kind == "score"
        await run_job(j1, deps)

        mid = await deps.sessions.get(sid, now=clk())
        assert mid is not None and mid.status == "scoring"
        assert await deps.queue.claim(worker_id="w1", now=clk() + timedelta(seconds=9)) is None

        clk.advance(seconds=10)
        j2 = await deps.queue.claim(worker_id="w1", now=clk())
        assert j2 is not None and j2.kind == "score"
        await run_job(j2, deps)

        done_rec = await deps.sessions.get(sid, now=clk())
        report = await deps.sessions.get_report(sid, now=clk())
        rem = await deps.queue.claim(worker_id="w1", now=clk() + timedelta(hours=1))
        return done_rec, report, rem

    done_rec, report, rem = asyncio.run(_run())
    assert calls == 2
    assert done_rec is not None and done_rec.status == "done"
    assert report is not None and report.session_id == sid
    assert rem is None


@pytest.mark.parametrize("error_code", [LLMOutputError.default_code, "llm_blocked"])
def test_score_job_llm_output_error_fails_after_single_retry(
    monkeypatch: pytest.MonkeyPatch,
    error_code: str,
) -> None:
    """Job score lỗi LLMOutputError chỉ retry tối đa 1 lần dù worker_max_attempts=5."""
    clk = _FakeClock()
    cfg = _worker_settings(worker_max_attempts=5)
    deps = _make_worker_deps(clock=clk, settings=cfg)
    sid = make_session_id("score_retry_cap")
    _create_scoring_session_sync(deps, sid)

    calls = 0

    async def _always_bad_eval(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        raise LLMOutputError("output json always invalid", code=error_code)

    monkeypatch.setattr(worker_handlers, "evaluate_session", _always_bad_eval)

    async def _run() -> tuple[SessionRecord | None, Any]:
        j1 = await deps.queue.claim(worker_id="w1", now=clk())
        assert j1 is not None and j1.kind == "score"
        await run_job(j1, deps)

        clk.advance(seconds=10)
        j2 = await deps.queue.claim(worker_id="w1", now=clk())
        assert j2 is not None and j2.kind == "score"
        await run_job(j2, deps)

        final_rec = await deps.sessions.get(sid, now=clk())
        rem = await deps.queue.claim(worker_id="w1", now=clk() + timedelta(hours=1))
        return final_rec, rem

    final_rec, rem = asyncio.run(_run())
    assert calls == 2
    assert final_rec is not None and final_rec.status == "failed"
    assert final_rec.failure_code == error_code
    assert rem is None


def test_score_job_output_error_after_transient_error_is_not_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lượt 1 lỗi tạm thời (được thử lại), lượt 2 lỗi LLMOutputError thì thất bại ngay."""
    clk = _FakeClock()
    cfg = _worker_settings(worker_max_attempts=5)
    deps = _make_worker_deps(clock=clk, settings=cfg)
    sid = make_session_id("score_transient_then_output")
    _create_scoring_session_sync(deps, sid)

    calls = 0

    async def _eval(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ExternalProviderError("provider timeout", code="llm_timeout")
        raise LLMOutputError("output json invalid")

    monkeypatch.setattr(worker_handlers, "evaluate_session", _eval)

    async def _run() -> tuple[SessionRecord | None, Any]:
        j1 = await deps.queue.claim(worker_id="w1", now=clk())
        assert j1 is not None and j1.kind == "score" and j1.attempts == 1
        await run_job(j1, deps)

        clk.advance(minutes=10)
        j2 = await deps.queue.claim(worker_id="w1", now=clk())
        assert j2 is not None and j2.kind == "score" and j2.attempts == 2
        await run_job(j2, deps)

        final_rec = await deps.sessions.get(sid, now=clk())
        rem = await deps.queue.claim(worker_id="w1", now=clk() + timedelta(hours=1))
        return final_rec, rem

    final_rec, rem = asyncio.run(_run())
    assert calls == 2
    assert final_rec is not None and final_rec.status == "failed"
    assert final_rec.failure_code == LLMOutputError.default_code
    assert rem is None


def test_score_job_transient_error_on_second_attempt_is_still_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Trần 1 lần chỉ áp cho LLMOutputError: lỗi tạm thời khác ở lượt 2 vẫn được thử lại."""
    clk = _FakeClock()
    cfg = _worker_settings(worker_max_attempts=5)
    deps = _make_worker_deps(clock=clk, settings=cfg)
    sid = make_session_id("score_transient_twice")
    _create_scoring_session_sync(deps, sid)

    orig_eval = worker_handlers.evaluate_session
    calls = 0

    async def _eval(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise ExternalProviderError("provider timeout", code="llm_timeout")
        return await orig_eval(*args, **kwargs)

    monkeypatch.setattr(worker_handlers, "evaluate_session", _eval)

    async def _run() -> SessionRecord | None:
        for _ in range(3):
            job = await deps.queue.claim(worker_id="w1", now=clk())
            assert job is not None and job.kind == "score"
            await run_job(job, deps)
            clk.advance(minutes=10)
        return await deps.sessions.get(sid, now=clk())

    done_rec = asyncio.run(_run())
    assert calls == 3
    assert done_rec is not None and done_rec.status == "done"


def test_running_job_heartbeat_prevents_stale_requeue() -> None:
    """Job đang chạy giữ heartbeat gia hạn locked_at nên không bị requeue_stale thu hồi."""
    clk = _FakeClock()
    cfg = _worker_settings().model_copy(update={"worker_job_stale_seconds": 3})
    queue = InMemoryTaskQueue(max_attempts=cfg.worker_max_attempts)
    store = InMemorySessionStore(queue, job_ttl=DEFAULT_TTL)
    sealed = InMemorySealedStore()
    entered = asyncio.Event()
    release = asyncio.Event()
    gate_llm = _TaggedGateLLM(build_fake_llm(), tag="[HB]", entered=entered, resume=release)
    deps = WorkerDeps(
        settings=cfg,
        sessions=store,
        queue=queue,
        sealed=sealed,
        llm=gate_llm,
        retriever=BankRetriever(None, FakeEmbeddingClient()),
        embedder=FakeEmbeddingClient(),
        clock=clk,
        worker_id="worker-hb",
    )

    sid_active = make_session_id("hb_active")
    sid_abandoned = make_session_id("hb_dead")

    async def _run() -> None:
        await store.create(_planning_record(sid_active, clk()), job=JobRequest("plan", sid_active))
        await store.create(
            _planning_record(sid_abandoned, clk()), job=JobRequest("plan", sid_abandoned)
        )

        j_active = await queue.claim(worker_id="w-live", now=clk())
        j_abandoned = await queue.claim(worker_id="w-dead", now=clk())
        assert j_active is not None and j_active.session_id == sid_active
        assert j_abandoned is not None and j_abandoned.session_id == sid_abandoned

        task = asyncio.create_task(run_job(j_active, deps))
        await asyncio.wait_for(entered.wait(), timeout=5.0)

        # Đẩy đồng hồ +2s và chờ > 1s (stale/3) để heartbeat gia hạn locked_at của j_active.
        clk.advance(seconds=2)
        await asyncio.sleep(1.6)

        # Ở +4s, ngưỡng stale = t0 + 1s: j_abandoned (t0) bị thu hồi, j_active (t0 + 2s) giữ lại.
        clk.advance(seconds=2)
        requeued = await queue.requeue_stale(locked_before=clk() - timedelta(seconds=3))
        assert requeued == 1

        reclaimed = await queue.claim(worker_id="w-check", now=clk())
        assert reclaimed is not None
        assert reclaimed.session_id == sid_abandoned
        assert await queue.claim(worker_id="w-check", now=clk()) is None

        release.set()
        await asyncio.wait_for(task, timeout=5.0)
        active_rec = await store.get(sid_active, now=clk())
        assert active_rec is not None and active_rec.status == "ready"

    asyncio.run(_run())
