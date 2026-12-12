"""Kiểm thử Cloud Tasks notifier, worker HTTP app, cấu hình TASK_DISPATCHER và ranh giới API."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from tests.test_bank_worker import (
    _FakeClock,
    _make_worker_deps,
    _planning_record,
    _worker_settings,
)
from tests.test_store_contract import DEFAULT_TTL, make_session_id

import src.worker.http_app as worker_http_app  # noqa: TID251
from scripts._fake_interview import SAMPLE_JD
from src.adapters.cloud_tasks_notifier import (
    CloudTasksNotifier,
    MetadataServerTokenProvider,
    format_schedule_time,
)
from src.adapters.fake_llm import FakeLLM
from src.adapters.memory_stores import InMemorySessionStore, InMemoryTaskQueue
from src.adapters.noop_task_notifier import NoopTaskNotifier
from src.adapters.safe_notify import notify_safely
from src.adapters.task_notifier_factory import build_task_notifier
from src.agent2_interviewer.interviewer import Interviewer
from src.api.deps import ApiDeps
from src.api.main import create_app
from src.core.config import PROJECT_ROOT, Settings
from src.core.errors import ExternalProviderError
from src.intake.cv_extractor import CvExtraction
from src.interview_flow import FlowLimits
from src.ports.llm import LLMMessage
from src.ports.task_queue import JobRequest
from src.worker.handlers import run_job  # noqa: TID251
from src.worker.http_app import create_worker_app  # noqa: TID251

PROJECT_ID = "example-project-id"
LOCATION = "asia-east1"
QUEUE_NAME = "interview-evaluator-drain"
EVALUATOR_URL = "https://evaluator-123456.asia-east1.run.app"
OIDC_SA = "tasks-invoker@example-project-id.iam.gserviceaccount.com"
FAKE_TOKEN = "fake-oidc-token"
EXPECTED_TASKS_URL = (
    f"https://cloudtasks.googleapis.com/v2/projects/{PROJECT_ID}"
    f"/locations/{LOCATION}/queues/{QUEUE_NAME}/tasks"
)
ALLOWED_ORIGIN = "http://localhost:8080"
_SAMPLE_CV_TEXT = (
    "Technical Projects: Built an internal document Q&A pipeline using PyTorch, FAISS, "
    "BM25 and FastAPI with strict train/test separation and evaluation metrics."
)
_SAMPLE_JD = (
    "Tuyển dụng thực tập sinh AI/ML: nắm vững kiểm soát data leakage, PyTorch và pipeline RAG."
)


class _SpyTaskQueue(InMemoryTaskQueue):
    """Hàng đợi ghi nhận thời điểm job được chèn để kiểm tra thứ tự gọi notifier."""

    def __init__(self, *, max_attempts: int) -> None:
        super().__init__(max_attempts=max_attempts)
        self.enqueued: list[tuple[str, str]] = []

    def _insert(self, job: JobRequest, *, run_after: datetime, expires_at: datetime) -> bool:
        inserted = super()._insert(job, run_after=run_after, expires_at=expires_at)
        if inserted:
            self.enqueued.append((job.kind, job.session_id))
        return inserted


class _OrderCheckingFailingNotifier:
    """Notifier giả kiểm tra job đã vào queue trước khi raise lỗi mạng/HTTP."""

    def __init__(self, queue: _SpyTaskQueue) -> None:
        self._queue = queue
        self.calls: list[JobRequest] = []

    async def notify(self, job: JobRequest, *, not_before: datetime | None = None) -> None:
        assert (job.kind, job.session_id) in self._queue.enqueued
        self.calls.append(job)
        raise ExternalProviderError("Cloud Tasks lỗi.", code="tasks_notify_error")

    async def close(self) -> None:
        return None


class _RecordingFailingNotifier:
    """Notifier giả ghi lại tham số gọi (kể cả not_before) rồi luôn raise lỗi."""

    def __init__(self) -> None:
        self.calls: list[tuple[JobRequest, datetime | None]] = []

    async def notify(self, job: JobRequest, *, not_before: datetime | None = None) -> None:
        self.calls.append((job, not_before))
        raise ExternalProviderError("Notifier lỗi.", code="tasks_notify_error")

    async def close(self) -> None:
        return None


class _TransientErrorLLM:
    """LLM giả luôn trả lỗi tạm thời 503 để ép worker đặt lại retry.

    Nhận mọi tham số từ khóa của cổng `LLMClient` (system, schema, role...) để lỗi ném ra luôn là
    lỗi nhà cung cấp, không phải `TypeError` do lệch chữ ký.
    """

    @staticmethod
    def _unavailable() -> ExternalProviderError:
        err = ExternalProviderError("Nhà cung cấp tạm lỗi.", code="llm_unavailable")
        err.provider_status = 503
        return err

    async def generate_text(self, messages: list[LLMMessage], **kwargs: Any) -> Any:
        raise self._unavailable()

    async def generate_structured(self, messages: list[LLMMessage], **kwargs: Any) -> Any:
        raise self._unavailable()


def _make_pdf_bytes(text: str) -> bytes:
    """Tạo file PDF hợp lệ có lớp văn bản hoàn toàn trong bộ nhớ."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def _build_notifier(
    handler: Any, *, token: str = FAKE_TOKEN
) -> tuple[CloudTasksNotifier, httpx.AsyncClient]:
    """Tạo CloudTasksNotifier gắn MockTransport và token provider giả."""
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def _fake_token() -> str:
        return token

    notifier = CloudTasksNotifier(
        project=PROJECT_ID,
        location=LOCATION,
        queue=QUEUE_NAME,
        evaluator_url=f"{EVALUATOR_URL}/",
        oidc_service_account=OIDC_SA,
        client=client,
        token_provider=_fake_token,
    )
    return notifier, client


def test_cloud_tasks_notifier_sends_empty_oidc_task_without_sensitive_data() -> None:
    """CloudTasksNotifier gửi đúng URL, Bearer token, OIDC, payload {} và không rò dữ liệu."""
    recorded: list[httpx.Request] = []
    sid = make_session_id("ctask")

    def _handler(request: httpx.Request) -> httpx.Response:
        recorded.append(request)
        return httpx.Response(200, json={"name": "tasks/1"})

    async def _run() -> None:
        notifier, _ = _build_notifier(_handler)
        try:
            await notifier.notify(JobRequest(kind="plan", session_id=sid))
        finally:
            await notifier.close()

    asyncio.run(_run())

    assert len(recorded) == 1
    req = recorded[0]
    assert req.method == "POST"
    assert str(req.url) == EXPECTED_TASKS_URL
    assert req.headers["authorization"] == f"Bearer {FAKE_TOKEN}"

    raw_body = req.content.decode("utf-8")
    payload = json.loads(raw_body)
    task = payload["task"]
    assert "scheduleTime" not in task

    http_req = task["httpRequest"]
    assert http_req["httpMethod"] == "POST"
    assert http_req["url"] == f"{EVALUATOR_URL}/internal/tasks/drain"
    assert http_req["oidcToken"] == {
        "serviceAccountEmail": OIDC_SA,
        "audience": EVALUATOR_URL,
    }
    decoded_inner = json.loads(base64.b64decode(http_req["body"]).decode("utf-8"))
    assert decoded_inner == {}

    for forbidden in (
        sid,
        SAMPLE_JD[:25],
        "cv_canary",
        "must_have_keys",
        "common_misconceptions_traps",
        "core_technical_truth",
        "red_flags",
    ):
        assert forbidden not in raw_body


def test_cloud_tasks_notifier_formats_schedule_time_rfc3339_rounded_up() -> None:
    """format_schedule_time ra RFC3339 Z làm tròn lên giây; notify không giữ scheduleTime cũ."""
    vn_tz = timezone(timedelta(hours=7))
    assert (
        format_schedule_time(datetime(2026, 12, 10, 17, 0, 5, 123456, tzinfo=vn_tz))
        == "2026-12-10T10:00:06Z"
    )
    assert (
        format_schedule_time(datetime(2026, 12, 10, 10, 0, 5, 0, tzinfo=UTC))
        == "2026-12-10T10:00:05Z"
    )
    assert format_schedule_time(datetime(2026, 12, 10, 10, 0, 5, 1)) == "2026-12-10T10:00:06Z"

    payloads: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={})

    async def _run() -> None:
        notifier, _ = _build_notifier(_handler)
        job = JobRequest(kind="plan", session_id=make_session_id("sched"))
        try:
            await notifier.notify(
                job,
                not_before=datetime(2026, 12, 10, 17, 0, 5, 123456, tzinfo=vn_tz),
            )
            await notifier.notify(job, not_before=None)
        finally:
            await notifier.close()

    asyncio.run(_run())

    assert len(payloads) == 2
    assert payloads[0]["task"]["scheduleTime"] == "2026-12-10T10:00:06Z"
    assert "scheduleTime" not in payloads[1]["task"]


def test_metadata_token_provider_caches_token_across_notifies_until_expiry() -> None:
    """Hai lần notify liên tiếp chỉ gọi metadata server 1 lần; hết hạn trừ biên mới làm mới."""
    now = [1000.0]
    token_calls = 0
    auth_headers: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls
        if request.url.host == "metadata.google.internal":
            assert request.headers.get("metadata-flavor") == "Google"
            token_calls += 1
            return httpx.Response(
                200,
                json={"access_token": f"{FAKE_TOKEN}-{token_calls}", "expires_in": 3600},
            )
        auth_headers.append(request.headers["authorization"])
        return httpx.Response(200, json={})

    async def _run() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        provider = MetadataServerTokenProvider(client, clock=lambda: now[0])
        notifier = CloudTasksNotifier(
            project=PROJECT_ID,
            location=LOCATION,
            queue=QUEUE_NAME,
            evaluator_url=EVALUATOR_URL,
            oidc_service_account=OIDC_SA,
            client=client,
            token_provider=provider,
        )
        job = JobRequest(kind="plan", session_id=make_session_id("tok"))
        try:
            await notifier.notify(job)
            now[0] = 2000.0
            await notifier.notify(job)
            now[0] = 1000.0 + 3541.0  # vượt ngưỡng 3600 - 60 giây dự phòng
            await notifier.notify(job)
        finally:
            await notifier.close()

    asyncio.run(_run())

    assert token_calls == 2
    assert auth_headers == [
        f"Bearer {FAKE_TOKEN}-1",
        f"Bearer {FAKE_TOKEN}-1",
        f"Bearer {FAKE_TOKEN}-2",
    ]


@pytest.mark.parametrize("status_code", [403, 500])
def test_cloud_tasks_notifier_raises_external_provider_error_on_http_failure(
    status_code: int,
) -> None:
    """MockTransport trả 403/500 thì notify raise ExternalProviderError kèm provider_status."""

    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, text="error")

    async def _run() -> None:
        notifier, _ = _build_notifier(_handler)
        try:
            with pytest.raises(ExternalProviderError) as exc_info:
                await notifier.notify(JobRequest(kind="plan", session_id=make_session_id("err")))
        finally:
            await notifier.close()
        assert exc_info.value.provider_status == status_code
        assert exc_info.value.code == "tasks_notify_error"

    asyncio.run(_run())


def test_notify_safely_catches_error_and_logs_warning_without_token_or_session_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """notify_safely nuốt lỗi notifier, ghi warning nhưng không lộ token hay session_id."""
    sid = make_session_id("safelog")

    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text=f"bad {FAKE_TOKEN} {sid}")

    async def _run() -> None:
        notifier, _ = _build_notifier(_handler)
        try:
            await notify_safely(notifier, JobRequest(kind="plan", session_id=sid))
        finally:
            await notifier.close()

    with caplog.at_level(logging.WARNING, logger="src.adapters.safe_notify"):
        asyncio.run(_run())

    warnings = [rec for rec in caplog.records if rec.levelno == logging.WARNING]
    assert len(warnings) == 1
    rec = warnings[0]
    assert rec.getMessage() == "task_notify_failed"
    assert getattr(rec, "job_kind", None) == "plan"
    assert getattr(rec, "status", None) == 500
    assert getattr(rec, "error_code", None) == "tasks_notify_error"

    assert FAKE_TOKEN not in caplog.text
    assert sid not in caplog.text
    for val in rec.__dict__.values():
        text = str(val)
        assert FAKE_TOKEN not in text
        assert sid not in text


def test_api_create_session_succeeds_when_notifier_fails_and_notifies_after_enqueue() -> None:
    """Notifier lỗi không làm hỏng POST /sessions; job đã vào queue trước khi gọi notifier."""
    cfg = Settings(
        _env_file=None,
        allowed_origins=[ALLOWED_ORIGIN],
        cookie_secure=False,
        rate_limit_ip_salt=SecretStr("x" * 16),
        embedding_provider="fake",
        sessions_per_ip_per_hour=20,
    )
    clk = _FakeClock()
    queue = _SpyTaskQueue(max_attempts=cfg.worker_max_attempts)
    store = InMemorySessionStore(queue, job_ttl=DEFAULT_TTL)
    fake_llm = FakeLLM(
        structured_responses={
            CvExtraction: [
                CvExtraction(
                    projects=["Hệ thống hỏi đáp tài liệu nội bộ dùng PyTorch và RAG."],
                    skills=["PyTorch", "RAG"],
                )
            ]
        }
    )
    notifier = _OrderCheckingFailingNotifier(queue)
    deps = ApiDeps(
        settings=cfg,
        sessions=store,
        llm=fake_llm,
        stt=None,
        interviewer=Interviewer(fake_llm, limits=FlowLimits.from_settings(cfg), settings=cfg),
        clock=clk,
        notifier=notifier,
    )
    app = create_app(deps)
    cv_pdf = _make_pdf_bytes(_SAMPLE_CV_TEXT)

    with TestClient(app) as client:
        res = client.post(
            "/api/v1/sessions",
            data={"jd": _SAMPLE_JD, "technical_language": "vi", "consent": "true"},
            files={"cv": ("cv.pdf", cv_pdf, "application/pdf")},
            headers={"Origin": ALLOWED_ORIGIN},
        )

    assert res.status_code == 202
    body = res.json()
    assert body["status"] == "planning"
    sid = body["session_id"]

    assert notifier.calls == [JobRequest(kind="plan", session_id=sid)]
    claimed = asyncio.run(queue.claim(worker_id="w1", now=clk()))
    assert claimed is not None
    assert claimed.kind == "plan"
    assert claimed.session_id == sid


def test_worker_retry_notifies_with_run_after_and_ignores_notifier_error() -> None:
    """Lỗi tạm thời ở worker gọi notifier với not_before=run_after; notifier lỗi vẫn retry đúng."""
    clk = _FakeClock()
    cfg = _worker_settings(worker_max_attempts=3, worker_backoff_base_seconds=15)
    notifier = _RecordingFailingNotifier()
    base_deps = _make_worker_deps(llm=_TransientErrorLLM(), clock=clk, settings=cfg)
    deps = replace(base_deps, notifier=notifier)
    sid = make_session_id("wretry")

    async def _run() -> tuple[Any, Any, Any]:
        await deps.sessions.create(_planning_record(sid, clk()), job=JobRequest("plan", sid))
        first_job = await deps.queue.claim(worker_id=deps.worker_id, now=clk())
        assert first_job is not None
        await run_job(first_job, deps)

        too_early = await deps.queue.claim(
            worker_id=deps.worker_id, now=clk() + timedelta(seconds=14)
        )
        due_job = await deps.queue.claim(
            worker_id=deps.worker_id, now=clk() + timedelta(seconds=15)
        )
        rec = await deps.sessions.get(sid, now=clk())
        return too_early, due_job, rec

    too_early, due_job, rec = asyncio.run(_run())

    expected_run_after = clk() + timedelta(seconds=15)
    assert notifier.calls == [(JobRequest(kind="plan", session_id=sid), expected_run_after)]
    assert too_early is None
    assert due_job is not None
    assert due_job.attempts == 2
    assert asyncio.run(deps.queue.last_error_code(due_job.job_id)) == "llm_unavailable"
    assert rec is not None and rec.status == "planning"


def test_worker_http_app_healthz_drain_sweep_ignores_body_and_disables_docs() -> None:
    """http_app phục vụ /healthz, /internal/tasks/drain, /internal/sweep và tắt /docs."""
    deps = _make_worker_deps()
    sid = make_session_id("whttp")
    asyncio.run(
        deps.sessions.create(_planning_record(sid, deps.clock()), job=JobRequest("plan", sid))
    )
    app = create_worker_app(deps=deps)

    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404

        drain_res = client.post(
            "/internal/tasks/drain",
            json={"jd": SAMPLE_JD, "cv": "CV nhạy cảm giả cần bỏ qua"},
        )
        assert drain_res.status_code == 200
        assert drain_res.json()["processed"] >= 1

        sweep_res = client.post(
            "/internal/sweep",
            json={"jd": "dữ liệu thừa cần bỏ qua"},
        )
        assert sweep_res.status_code == 200
        sweep_body = sweep_res.json()
        for key in (
            "sessions_purged",
            "rubrics_purged",
            "orphans_deleted",
            "stale_requeued",
            "processed",
        ):
            assert key in sweep_body
            assert isinstance(sweep_body[key], int)

    record = asyncio.run(deps.sessions.get(sid, now=deps.clock()))
    assert record is not None
    assert record.status == "ready"


def test_worker_http_app_production_requires_bearer_except_healthz() -> None:
    """Ở production, /internal/* đòi Authorization: Bearer; /healthz vẫn 200 không cần header."""
    prod_cfg = Settings(
        _env_file=None,
        app_env="production",
        embedding_provider="unconfigured",
        llm_provider="unconfigured",
        stt_provider="unconfigured",
        cookie_secure=True,
        rate_limit_ip_salt=SecretStr("x" * 16),
        allowed_origins=[f"https://{PROJECT_ID}.web.app"],
    )
    deps = _make_worker_deps(settings=prod_cfg)
    app = create_worker_app(deps=deps)

    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.post("/internal/tasks/drain").status_code == 401
        assert client.post("/internal/sweep").status_code == 401
        assert (
            client.post("/internal/tasks/drain", headers={"Authorization": "Basic abc"}).status_code
            == 401
        )
        assert (
            client.post("/internal/tasks/drain", headers={"Authorization": "Bearer   "}).status_code
            == 401
        )

        auth = {"Authorization": f"Bearer {FAKE_TOKEN}"}
        assert client.post("/internal/tasks/drain", headers=auth).status_code == 200
        assert client.post("/internal/sweep", headers=auth).status_code == 200


def test_worker_http_app_unexpected_error_returns_generic_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lỗi bất ngờ trong /internal/tasks/drain trả 500 body chung, không lộ chi tiết exception."""

    async def _raise_boom(*_args: Any, **_kwargs: Any) -> int:
        raise RuntimeError("chi-tiet-noi-bo-khong-duoc-lo")

    monkeypatch.setattr(worker_http_app, "drain", _raise_boom)
    app = create_worker_app(deps=_make_worker_deps())

    with TestClient(app, raise_server_exceptions=False) as client:
        res = client.post("/internal/tasks/drain")

    assert res.status_code == 500
    assert res.json() == {"error": "internal_error"}
    assert "chi-tiet-noi-bo-khong-duoc-lo" not in res.text
    assert "RuntimeError" not in res.text


def _valid_cloud_tasks_kwargs(**overrides: Any) -> dict[str, Any]:
    """Tham số Settings hợp lệ cho chế độ task_dispatcher='cloud_tasks'."""
    params: dict[str, Any] = {
        "_env_file": None,
        "task_dispatcher": "cloud_tasks",
        "cloud_tasks_project": PROJECT_ID,
        "cloud_tasks_location": LOCATION,
        "cloud_tasks_queue": QUEUE_NAME,
        "evaluator_internal_url": f"{EVALUATOR_URL}/",
        "cloud_tasks_oidc_service_account": OIDC_SA,
    }
    params.update(overrides)
    return params


def test_settings_task_dispatcher_validation_and_factory() -> None:
    """Kiểm tra mặc định task_dispatcher='none', validator cloud_tasks và build_task_notifier."""
    default_cfg = Settings(_env_file=None)
    assert default_cfg.task_dispatcher == "none"
    assert isinstance(build_task_notifier(default_cfg), NoopTaskNotifier)

    valid_cfg = Settings(**_valid_cloud_tasks_kwargs())
    assert valid_cfg.evaluator_internal_url == EVALUATOR_URL
    notifier = build_task_notifier(valid_cfg)
    assert isinstance(notifier, CloudTasksNotifier)
    asyncio.run(notifier.close())

    with pytest.raises(ValidationError):
        Settings(**_valid_cloud_tasks_kwargs(evaluator_internal_url="http://evaluator.local"))
    with pytest.raises(ValidationError):
        Settings(**_valid_cloud_tasks_kwargs(cloud_tasks_project="example-project/bad"))
    with pytest.raises(ValidationError):
        Settings(**_valid_cloud_tasks_kwargs(cloud_tasks_oidc_service_account="not-an-email"))


@pytest.mark.parametrize(
    "missing_field",
    [
        "cloud_tasks_project",
        "cloud_tasks_queue",
        "evaluator_internal_url",
        "cloud_tasks_oidc_service_account",
    ],
)
@pytest.mark.parametrize("blank_value", [None, ""])
def test_settings_cloud_tasks_rejects_missing_required_fields(
    missing_field: str, blank_value: str | None
) -> None:
    """Thiếu hoặc rỗng bất kỳ trường bắt buộc nào của cloud_tasks đều raise ValidationError."""
    with pytest.raises(ValidationError):
        Settings(**_valid_cloud_tasks_kwargs(**{missing_field: blank_value}))


def test_api_main_does_not_import_worker_http_app_in_clean_subprocess() -> None:
    """Import src.api.main trong tiến trình sạch không được kéo theo src.worker (gồm http_app)."""
    script = (
        "import importlib, sys; "
        "importlib.import_module('src.api.main'); "
        "leaked = [m for m in sys.modules if m == 'src.worker' or m.startswith('src.worker.')]; "
        "assert not leaked, leaked"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
