"""Kiểm thử vòng đời phiên phỏng vấn qua HTTP: tạo, xem, start, finish, report, feedback, xóa."""

from __future__ import annotations

import asyncio
import logging
import tempfile
from datetime import datetime, timedelta
from typing import Any

import pymupdf
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import SecretStr  # noqa: E402
from tests.test_store_contract import (  # noqa: E402
    BASE_NOW,
    DEFAULT_TTL,
    make_evaluation_report,
    make_public_plan,
)

from src.adapters.fake_llm import FakeLLM  # noqa: E402
from src.adapters.memory_stores import InMemorySessionStore, InMemoryTaskQueue  # noqa: E402
from src.agent2_interviewer.interviewer import Interviewer  # noqa: E402
from src.agent2_interviewer.schemas import ForcedQuestion, InterviewerDecision  # noqa: E402
from src.api.deps import ApiDeps  # noqa: E402
from src.api.main import create_app  # noqa: E402
from src.api.routes import sessions as sessions_route  # noqa: E402
from src.api.security import SESSION_COOKIE  # noqa: E402
from src.api.views import question_view  # noqa: E402
from src.core.config import Settings  # noqa: E402
from src.core.errors import ExternalProviderError, StorageError  # noqa: E402
from src.intake.cv_extractor import CvExtraction  # noqa: E402
from src.interview_flow import FlowLimits  # noqa: E402
from src.ports.session_store import FeedbackRecord, RuntimeConfig  # noqa: E402
from src.schemas.public import InterviewTurn, Language, Stage  # noqa: E402
from src.schemas.report import EvaluationReport  # noqa: E402

ALLOWED_ORIGIN = "http://localhost:8080"
_VALID_JD = (
    "Tuyển dụng thực tập sinh AI/ML: nắm vững kiểm soát data leakage, PyTorch và pipeline RAG."
)
_SAMPLE_CV_TEXT = (
    "Technical Projects: Built an internal document Q&A pipeline using PyTorch, FAISS, "
    "BM25 and FastAPI with strict train/test separation and evaluation metrics."
)


class _FakeClock:
    """Đồng hồ giả điều khiển tay cho các ca kiểm thời gian phiên."""

    def __init__(self, current: datetime = BASE_NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: Any) -> datetime:
        """Tăng đồng hồ thêm khoảng thời gian chỉ định."""
        self.current = self.current + timedelta(**kwargs)
        return self.current


class _SpySessionStore(InMemorySessionStore):
    """Lớp bọc InMemorySessionStore ghi lại FeedbackRecord đã lưu để kiểm tra ẩn PII."""

    def __init__(
        self,
        queue: InMemoryTaskQueue,
        *,
        job_ttl: timedelta,
        runtime_config: RuntimeConfig | None = None,
    ) -> None:
        super().__init__(queue, job_ttl=job_ttl, runtime_config=runtime_config)
        self.saved_feedbacks: list[FeedbackRecord] = []

    async def add_feedback(
        self,
        session_id: str,
        feedback: FeedbackRecord,
        *,
        expected_version: int,
        now: datetime,
    ) -> None:
        await super().add_feedback(session_id, feedback, expected_version=expected_version, now=now)
        self.saved_feedbacks.append(feedback)


def _make_settings(**overrides: Any) -> Settings:
    """Tạo Settings test chuẩn cho router sessions."""
    params: dict[str, Any] = {
        "_env_file": None,
        "allowed_origins": [ALLOWED_ORIGIN],
        "cookie_secure": False,
        "rate_limit_ip_salt": SecretStr("x" * 16),
        "embedding_provider": "fake",
        "sessions_per_ip_per_hour": 20,
    }
    params.update(overrides)
    return Settings(**params)


def _make_pdf_bytes(text: str) -> bytes:
    """Tạo file PDF hợp lệ có lớp văn bản hoàn toàn trong bộ nhớ."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


_VALID_CV_PDF: bytes = _make_pdf_bytes(_SAMPLE_CV_TEXT)


def _default_llm(count: int = 20) -> FakeLLM:
    """FakeLLM sẵn danh sách CvExtraction hợp lệ để dùng lại qua nhiều lượt POST /sessions."""
    return FakeLLM(
        structured_responses={
            CvExtraction: [
                CvExtraction(
                    projects=["Hệ thống phân loại đánh giá khách hàng bằng PyTorch và RAG."],
                    skills=["PyTorch", "RAG"],
                )
            ]
            * count
        }
    )


def _build_api(
    *,
    llm: FakeLLM | None = None,
    settings: Settings | None = None,
    runtime_config: RuntimeConfig | None = None,
) -> tuple[Any, _SpySessionStore, InMemoryTaskQueue, _FakeClock, Settings]:
    """Dựng app FastAPI kèm store/queue giả."""
    cfg = settings or _make_settings()
    clk = _FakeClock()
    queue = InMemoryTaskQueue(max_attempts=cfg.worker_max_attempts)
    store = _SpySessionStore(queue, job_ttl=DEFAULT_TTL, runtime_config=runtime_config)
    fake_llm = llm or _default_llm()
    interviewer = Interviewer(fake_llm, limits=FlowLimits.from_settings(cfg), settings=cfg)
    deps = ApiDeps(
        settings=cfg,
        sessions=store,
        llm=fake_llm,
        stt=None,
        interviewer=interviewer,
        clock=clk,
    )
    return create_app(deps), store, queue, clk, cfg


def _create_via_http(client: TestClient, *, jd: str = _VALID_JD) -> str:
    """Gọi POST /api/v1/sessions hợp lệ kèm JD và file CV PDF, trả về session_id."""
    res = client.post(
        "/api/v1/sessions",
        data={
            "jd": jd,
            "technical_language": "vi",
            "consent": "true",
        },
        files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
        headers={"Origin": ALLOWED_ORIGIN},
    )
    assert res.status_code == 202
    return str(res.json()["session_id"])


def test_create_session_redacts_pii_and_enqueues_plan() -> None:
    """Tạo phiên hợp lệ kèm CV PDF trả 202 planning, đặt cookie, ẩn PII và thêm job plan."""
    app, store, queue, clk, _ = _build_api()
    canary_email = "jd.canary@example.com"

    with TestClient(app) as client:
        res = client.post(
            "/api/v1/sessions",
            data={
                "jd": f"{_VALID_JD} Liên hệ: {canary_email}.",
                "technical_language": "vi",
                "consent": "true",
            },
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers={"Origin": ALLOWED_ORIGIN},
        )

    assert res.status_code == 202
    body = res.json()
    assert body["status"] == "planning"
    sid = body["session_id"]
    assert SESSION_COOKIE in res.headers.get("set-cookie", "")

    async def _inspect() -> tuple[Any, Any]:
        rec = await store.get(sid, now=clk())
        job = await queue.claim(worker_id="w1", now=clk())
        return rec, job

    record, job = asyncio.run(_inspect())
    assert record is not None
    assert canary_email not in record.candidate.jd_text
    assert "[EMAIL]" in record.candidate.jd_text
    assert len(record.candidate.cv_projects) == 1
    assert job is not None
    assert job.kind == "plan"
    assert job.session_id == sid


@pytest.mark.parametrize("consent_value", [None, "false", "yes", ""])
def test_create_session_requires_consent_true(consent_value: str | None) -> None:
    """Thiếu consent hoặc consent khác 'true' phải trả 422 consent_required."""
    app, _, _, _, _ = _build_api()
    form: dict[str, str] = {
        "jd": _VALID_JD,
        "technical_language": "vi",
    }
    if consent_value is not None:
        form["consent"] = consent_value

    with TestClient(app) as client:
        res = client.post(
            "/api/v1/sessions",
            data=form,
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers={"Origin": ALLOWED_ORIGIN},
        )
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "consent_required"


def test_create_session_rejects_short_jd_and_unsupported_cv() -> None:
    """JD quá ngắn trả lỗi intake 400; CV sai định dạng trả lỗi 422 cv_unsupported_format."""
    app, _, _, _, _ = _build_api()
    with TestClient(app) as client:
        res_short = client.post(
            "/api/v1/sessions",
            data={
                "jd": "Quá ngắn",
                "consent": "true",
            },
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert res_short.status_code == 400
        assert res_short.json()["error"]["code"] == "jd_too_short"

        res_bad_cv = client.post(
            "/api/v1/sessions",
            data={
                "jd": _VALID_JD,
                "consent": "true",
            },
            files={"cv": ("fake.pdf", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "application/pdf")},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert res_bad_cv.status_code == 422
        assert res_bad_cv.json()["error"]["code"] == "cv_unsupported_format"


def test_create_session_missing_cv_returns_422_cv_required() -> None:
    """POST /api/v1/sessions không đính kèm file CV phải trả 422 mã cv_required."""
    app, _, _, _, _ = _build_api()
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/sessions",
            data={
                "jd": _VALID_JD,
                "technical_language": "vi",
                "consent": "true",
            },
            headers={"Origin": ALLOWED_ORIGIN},
        )
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "cv_required"


@pytest.mark.parametrize("legacy_field", ["project_pitch", "skills"])
def test_create_session_rejects_legacy_pitch_and_skills_fields(legacy_field: str) -> None:
    """Gửi trường cũ project_pitch hoặc skills trong form multipart trả 400 multipart_invalid."""
    app, _, _, _, _ = _build_api()
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/sessions",
            data={
                "jd": _VALID_JD,
                legacy_field: "Giá trị cũ không còn được phép",
                "technical_language": "vi",
                "consent": "true",
            },
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers={"Origin": ALLOWED_ORIGIN},
        )
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "multipart_invalid"


def test_create_session_cv_with_zero_projects_returns_422_cv_no_projects() -> None:
    """CV hợp lệ nhưng LLM trích ra 0 dự án phải trả 422 mã cv_no_projects."""
    llm = FakeLLM(
        structured_responses={CvExtraction: [CvExtraction(projects=[], skills=["PyTorch", "RAG"])]}
    )
    app, _, _, _, _ = _build_api(llm=llm)
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/sessions",
            data={
                "jd": _VALID_JD,
                "technical_language": "vi",
                "consent": "true",
            },
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers={"Origin": ALLOWED_ORIGIN},
        )
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "cv_no_projects"


def test_create_session_with_valid_cv_reads_bytes_in_ram_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Upload CV PDF hợp lệ xử lý hoàn toàn trong RAM (không tạo file tạm) và trích dự án."""

    def _forbid_temp(*args: object, **kwargs: object) -> object:
        raise AssertionError("Không được tạo file tạm khi xử lý CV upload.")

    monkeypatch.setattr(tempfile, "SpooledTemporaryFile", _forbid_temp)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", _forbid_temp)
    monkeypatch.setattr(tempfile, "TemporaryFile", _forbid_temp)

    llm = FakeLLM(
        structured_responses={
            CvExtraction: [
                CvExtraction(
                    projects=["Xây dựng hệ thống hỏi đáp tài liệu nội bộ bằng FastAPI và RAG."],
                    skills=["FastAPI"],
                )
            ]
        }
    )
    app, store, _, clk, _ = _build_api(llm=llm)
    pdf_bytes = _make_pdf_bytes(
        "Technical Project: Built an internal document Q&A pipeline using FastAPI, PyTorch, "
        "BM25 and dense vector retrieval with strict train/test separation."
    )

    with TestClient(app) as client:
        res = client.post(
            "/api/v1/sessions",
            data={
                "jd": _VALID_JD,
                "technical_language": "vi",
                "consent": "true",
            },
            files={"cv": ("resume.pdf", pdf_bytes, "application/pdf")},
            headers={"Origin": ALLOWED_ORIGIN},
        )
    assert res.status_code == 202
    sid = res.json()["session_id"]

    rec = asyncio.run(store.get(sid, now=clk()))
    assert rec is not None
    assert len(rec.candidate.cv_projects) == 1
    assert "FastAPI" in rec.candidate.skills


def test_get_session_hides_plan_and_probe_hints() -> None:
    """GET /sessions/{id} không chứa plan, topics, probe_hints hay nội dung gợi ý hỏi xoáy."""
    app, store, _, clk, _ = _build_api()
    probe_canary = "PROBE_HINT_CANARY_MUST_NOT_APPEAR"
    plan = make_public_plan()
    updated_topics = [
        plan.topics[0].model_copy(update={"probe_hints": [probe_canary]}),
        *plan.topics[1:],
    ]
    plan_with_canary = plan.model_copy(update={"topics": updated_topics})

    with TestClient(app) as client:
        sid = _create_via_http(client)
        r_plan = client.get(f"/api/v1/sessions/{sid}")
        assert r_plan.status_code == 200
        d_plan = r_plan.json()
        assert d_plan["status"] == "planning"
        assert d_plan["current_question"] is None
        assert d_plan["stage"] is None
        assert d_plan["stage_index"] is None

        async def _set_ready() -> None:
            rec = await store.get(sid, now=clk())
            assert rec is not None
            await store.update(
                sid,
                expected_version=rec.version,
                now=clk(),
                expires_at=clk() + DEFAULT_TTL,
                status="ready",
                plan=plan_with_canary,
            )

        asyncio.run(_set_ready())
        r_ready = client.get(f"/api/v1/sessions/{sid}")

    assert r_ready.status_code == 200
    d_ready = r_ready.json()
    assert d_ready["status"] == "ready"
    forbidden_keys = {
        "plan",
        "topics",
        "probe_hints",
        "jd_requirements",
        "candidate",
        "topic_progress",
        "assessment",
    }
    assert forbidden_keys.isdisjoint(set(d_ready.keys()))
    assert probe_canary not in r_ready.text


def test_start_session_conflict_when_planning_and_idempotent_when_ready() -> None:
    """start khi planning trả 409; khi ready trả câu seed giai đoạn 1 và idempotent ở lần 2."""
    app, store, _, clk, _ = _build_api()
    plan = make_public_plan()

    with TestClient(app) as client:
        sid = _create_via_http(client)
        r_conflict = client.post(
            f"/api/v1/sessions/{sid}/start", headers={"Origin": ALLOWED_ORIGIN}
        )
        assert r_conflict.status_code == 409
        assert r_conflict.json()["error"]["code"] == "session_conflict"

        async def _set_ready() -> None:
            rec = await store.get(sid, now=clk())
            assert rec is not None
            await store.update(
                sid,
                expected_version=rec.version,
                now=clk(),
                expires_at=clk() + DEFAULT_TTL,
                status="ready",
                plan=plan,
            )

        asyncio.run(_set_ready())

        r_start_1 = client.post(f"/api/v1/sessions/{sid}/start", headers={"Origin": ALLOWED_ORIGIN})
        r_start_2 = client.post(f"/api/v1/sessions/{sid}/start", headers={"Origin": ALLOWED_ORIGIN})

    assert r_start_1.status_code == 200
    q1 = r_start_1.json()
    assert q1["stage"] == "intro_project"
    assert q1["stage_index"] == 1
    assert q1["language"] == "en"
    assert q1["question"] == plan.stage_plan.goal_for("intro_project").seed_question

    assert r_start_2.status_code == 200
    assert r_start_2.json() == q1


def test_finish_session_enqueues_score_and_is_idempotent() -> None:
    """finish chuyển interviewing sang scoring kèm đúng 1 job score và idempotent khi gọi lại."""
    app, store, queue, clk, _ = _build_api()
    plan = make_public_plan()

    with TestClient(app) as client:
        sid = _create_via_http(client)
        r_not_ready = client.post(
            f"/api/v1/sessions/{sid}/finish", headers={"Origin": ALLOWED_ORIGIN}
        )
        assert r_not_ready.status_code == 409

        async def _make_ready_and_clear_plan_job() -> None:
            rec = await store.get(sid, now=clk())
            assert rec is not None
            await store.update(
                sid,
                expected_version=rec.version,
                now=clk(),
                expires_at=clk() + DEFAULT_TTL,
                status="ready",
                plan=plan,
            )
            claimed = await queue.claim(worker_id="w1", now=clk())
            if claimed is not None:
                await queue.complete(claimed.job_id)

        asyncio.run(_make_ready_and_clear_plan_job())
        assert (
            client.post(
                f"/api/v1/sessions/{sid}/start", headers={"Origin": ALLOWED_ORIGIN}
            ).status_code
            == 200
        )

        r_fin_1 = client.post(f"/api/v1/sessions/{sid}/finish", headers={"Origin": ALLOWED_ORIGIN})
        r_fin_2 = client.post(f"/api/v1/sessions/{sid}/finish", headers={"Origin": ALLOWED_ORIGIN})

    assert r_fin_1.status_code == 202
    assert r_fin_1.json() == {"session_id": sid, "status": "scoring"}
    assert r_fin_2.status_code == 202
    assert r_fin_2.json() == {"session_id": sid, "status": "scoring"}

    async def _claim_all() -> list[Any]:
        jobs = []
        while (j := await queue.claim(worker_id="w1", now=clk())) is not None:
            jobs.append(j)
        return jobs

    jobs = asyncio.run(_claim_all())
    assert len(jobs) == 1
    assert jobs[0].kind == "score"
    assert jobs[0].session_id == sid


def test_get_session_transitions_to_scoring_only_after_time_limit_plus_grace() -> None:
    """Phiên interviewing chỉ tự chuyển sang scoring khi vượt quá time_limit + answer_grace."""
    app, store, queue, clk, cfg = _build_api(
        settings=_make_settings(interview_time_limit_minutes=30)
    )
    assert cfg.interview_time_limit_minutes == 30
    plan = make_public_plan()

    with TestClient(app) as client:
        sid = _create_via_http(client)

        async def _prep() -> None:
            rec = await store.get(sid, now=clk())
            assert rec is not None
            await store.update(
                sid,
                expected_version=rec.version,
                now=clk(),
                expires_at=clk() + DEFAULT_TTL,
                status="ready",
                plan=plan,
            )
            claimed = await queue.claim(worker_id="w1", now=clk())
            if claimed is not None:
                await queue.complete(claimed.job_id)

        asyncio.run(_prep())
        start_res = client.post(f"/api/v1/sessions/{sid}/start", headers={"Origin": ALLOWED_ORIGIN})
        assert start_res.status_code == 200

        # Chưa quá ngưỡng grace (30 phút + grace - 1 giây): vẫn interviewing.
        clk.advance(minutes=cfg.interview_time_limit_minutes, seconds=cfg.answer_grace_seconds - 1)
        r_within = client.get(f"/api/v1/sessions/{sid}")
        assert r_within.status_code == 200
        assert r_within.json()["status"] == "interviewing"
        assert asyncio.run(queue.claim(worker_id="w1", now=clk())) is None

        # Quá ngưỡng grace (+2 giây nữa): chuyển scoring và có job score.
        clk.advance(seconds=2)
        r_over = client.get(f"/api/v1/sessions/{sid}")
        assert r_over.status_code == 200
        assert r_over.json()["status"] == "scoring"
        score_job = asyncio.run(queue.claim(worker_id="w1", now=clk()))
        assert score_job is not None
        assert score_job.kind == "score"
        assert score_job.session_id == sid


def test_get_report_conflict_before_done_and_matches_schema_when_done() -> None:
    """report trả 409 report_not_ready khi chưa done và 200 khớp EvaluationReport khi đã done."""
    app, store, _, clk, _ = _build_api()
    plan = make_public_plan()

    with TestClient(app) as client:
        sid = _create_via_http(client)
        r_early = client.get(f"/api/v1/sessions/{sid}/report")
        assert r_early.status_code == 409
        assert r_early.json()["error"]["code"] == "report_not_ready"

        expected_report = make_evaluation_report(sid)

        async def _finish_report() -> None:
            rec = await store.get(sid, now=clk())
            assert rec is not None
            await store.update(
                sid,
                expected_version=rec.version,
                now=clk(),
                expires_at=clk() + DEFAULT_TTL,
                status="scoring",
                plan=plan,
            )
            await store.complete_with_report(
                sid,
                expected_report,
                expected_version=rec.version + 1,
                now=clk(),
                expires_at=clk() + DEFAULT_TTL,
            )

        asyncio.run(_finish_report())
        r_done = client.get(f"/api/v1/sessions/{sid}/report")

    assert r_done.status_code == 200
    parsed = EvaluationReport.model_validate(r_done.json())
    assert parsed == expected_report


def test_feedback_once_redacts_comment_and_omits_session_id() -> None:
    """feedback chỉ cho gửi 1 lần khi done, comment được ẩn PII và không gắn session_id."""
    app, store, _, clk, _ = _build_api()
    plan = make_public_plan()

    with TestClient(app) as client:
        sid = _create_via_http(client)
        r_not_done = client.post(
            f"/api/v1/sessions/{sid}/feedback",
            json={"rating": 5, "comment": "Tốt"},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r_not_done.status_code == 409

        async def _complete() -> None:
            rec = await store.get(sid, now=clk())
            assert rec is not None
            await store.update(
                sid,
                expected_version=rec.version,
                now=clk(),
                expires_at=clk() + DEFAULT_TTL,
                status="scoring",
                plan=plan,
            )
            await store.complete_with_report(
                sid,
                make_evaluation_report(sid),
                expected_version=rec.version + 1,
                now=clk(),
                expires_at=clk() + DEFAULT_TTL,
            )

        asyncio.run(_complete())

        canary_email = "fb.canary@example.com"
        r_ok = client.post(
            f"/api/v1/sessions/{sid}/feedback",
            json={"rating": 5, "comment": f"Rất hữu ích, liên hệ {canary_email}"},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r_ok.status_code == 202

        r_dup = client.post(
            f"/api/v1/sessions/{sid}/feedback",
            json={"rating": 4, "comment": "Gửi lại lần 2"},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r_dup.status_code == 409

    assert len(store.saved_feedbacks) == 1
    saved = store.saved_feedbacks[0]
    assert saved.comment is not None
    assert canary_email not in saved.comment
    assert "[EMAIL]" in saved.comment
    assert "session_id" not in saved.model_dump()


def test_delete_session_clears_cookie_enqueues_purge_and_invalidates_get() -> None:
    """DELETE trả 202 deleted, đặt cookie Max-Age=0, thêm job purge và chặn GET sau đó."""
    app, _, queue, clk, _ = _build_api()

    with TestClient(app) as client:
        sid = _create_via_http(client)
        saved_cookies = dict(client.cookies)

        async def _clear_plan_job() -> None:
            job = await queue.claim(worker_id="w1", now=clk())
            if job is not None:
                await queue.complete(job.job_id)

        asyncio.run(_clear_plan_job())

        r_del = client.delete(f"/api/v1/sessions/{sid}", headers={"Origin": ALLOWED_ORIGIN})
        assert r_del.status_code == 202
        assert r_del.json() == {"session_id": sid, "status": "deleted"}
        cookie_hdr = r_del.headers.get("set-cookie", "")
        assert f"{SESSION_COOKIE}=" in cookie_hdr
        assert "Max-Age=0" in cookie_hdr

        r_after = client.get(f"/api/v1/sessions/{sid}", cookies=saved_cookies)
        assert r_after.status_code == 401
        assert r_after.json()["error"]["code"] == "session_unauthorized"

    purge_job = asyncio.run(queue.claim(worker_id="w1", now=clk()))
    assert purge_job is not None
    assert purge_job.kind == "purge"
    assert purge_job.session_id == sid


def test_create_session_burst_never_exceeds_max_active_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Burst 10 request tạo phiên đồng thời không được vượt quá max_active_sessions=3."""
    cfg = _make_settings(sessions_per_ip_per_hour=50)
    runtime_cfg = RuntimeConfig(
        accept_new_sessions=True,
        max_active_sessions=3,
        llm_fallback_enabled=False,
    )
    app, store, _, clk, _ = _build_api(settings=cfg, runtime_config=runtime_cfg)

    orig_build = sessions_route.build_candidate_input

    async def _slow_build(*args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(0.02)
        return await orig_build(*args, **kwargs)

    monkeypatch.setattr(sessions_route, "build_candidate_input", _slow_build)

    async def _run_burst() -> tuple[list[httpx.Response], int]:
        transport = httpx.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
        ):
            payload = {
                "jd": _VALID_JD,
                "technical_language": "vi",
                "consent": "true",
            }
            tasks = [
                client.post(
                    "/api/v1/sessions",
                    data=payload,
                    files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
                    headers={"Origin": ALLOWED_ORIGIN},
                )
                for _ in range(10)
            ]
            responses = await asyncio.gather(*tasks)
        active = await store.count_active(
            active_since=clk() - timedelta(minutes=cfg.waiting_room_activity_minutes)
        )
        return list(responses), active

    responses, active_count = asyncio.run(_run_burst())
    ok = [resp for resp in responses if resp.status_code == 202]
    full = [resp for resp in responses if resp.status_code == 503]
    assert len(ok) == 3
    assert len(full) == 7
    assert active_count == 3
    for resp in full:
        assert resp.json()["error"]["code"] == "waiting_room_full"
        assert resp.headers.get("retry-after") is not None


def test_create_session_releases_rate_limit_on_input_validation_errors() -> None:
    """Lỗi đầu vào trước LLM trả lại lượt rate limit; request hợp lệ sau đó vẫn tạo được phiên."""
    app, _, _, _, _ = _build_api(
        settings=_make_settings(sessions_per_ip_per_hour=2),
        runtime_config=RuntimeConfig(
            accept_new_sessions=True, max_active_sessions=10, llm_fallback_enabled=False
        ),
    )
    headers = {"Origin": ALLOWED_ORIGIN}
    invalid_requests = [
        (
            {"jd": _VALID_JD, "consent": "true"},
            {"cv": ("broken.pdf", b"%PDF-1.7\n%corrupted-stream", "application/pdf")},
            422,
            "cv_unreadable",
        ),
        (
            {"jd": _VALID_JD, "consent": "true"},
            {"cv": ("fake.pdf", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "application/pdf")},
            422,
            "cv_unsupported_format",
        ),
        (
            {"jd": _VALID_JD, "consent": "false"},
            {"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            422,
            "consent_required",
        ),
        (
            {"jd": "Quá ngắn", "consent": "true"},
            {"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            400,
            "jd_too_short",
        ),
    ]

    with TestClient(app) as client:
        for data, files, expected_status, expected_code in invalid_requests:
            res = client.post("/api/v1/sessions", data=data, files=files, headers=headers)
            assert res.status_code == expected_status
            assert res.json()["error"]["code"] == expected_code

        # Cả 4 request sai đầu vào đã trả lại lượt nên 2 request hợp lệ tiếp theo vẫn qua.
        for _ in range(2):
            ok_res = client.post(
                "/api/v1/sessions",
                data={"jd": _VALID_JD, "technical_language": "vi", "consent": "true"},
                files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
                headers=headers,
            )
            assert ok_res.status_code == 202

        limited = client.post(
            "/api/v1/sessions",
            data={"jd": _VALID_JD, "technical_language": "vi", "consent": "true"},
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers=headers,
        )
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limit_exceeded"


def test_create_session_consumes_rate_limit_on_cv_no_projects() -> None:
    """Lỗi cv_no_projects phát sinh sau khi đã gọi LLM nên vẫn tính lượt vào rate limit."""
    llm = FakeLLM(
        structured_responses={
            CvExtraction: [CvExtraction(projects=[], skills=["PyTorch"])] * 4,
        }
    )
    app, _, _, _, _ = _build_api(
        llm=llm,
        settings=_make_settings(sessions_per_ip_per_hour=2),
        runtime_config=RuntimeConfig(
            accept_new_sessions=True, max_active_sessions=10, llm_fallback_enabled=False
        ),
    )
    headers = {"Origin": ALLOWED_ORIGIN}
    payload = {"jd": _VALID_JD, "technical_language": "vi", "consent": "true"}

    with TestClient(app) as client:
        for _ in range(2):
            res = client.post(
                "/api/v1/sessions",
                data=payload,
                files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
                headers=headers,
            )
            assert res.status_code == 422
            assert res.json()["error"]["code"] == "cv_no_projects"

        limited = client.post(
            "/api/v1/sessions",
            data=payload,
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers=headers,
        )
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limit_exceeded"


def test_create_session_consumes_rate_limit_on_llm_error() -> None:
    """Lỗi từ nhà cung cấp LLM khi trích CV không trả lại lượt rate limit."""
    llm = FakeLLM(
        structured_responses={
            CvExtraction: [
                ExternalProviderError("upstream timeout"),
                ExternalProviderError("upstream timeout"),
            ]
        }
    )
    app, _, _, _, _ = _build_api(
        llm=llm,
        settings=_make_settings(sessions_per_ip_per_hour=2),
        runtime_config=RuntimeConfig(
            accept_new_sessions=True, max_active_sessions=10, llm_fallback_enabled=False
        ),
    )
    headers = {"Origin": ALLOWED_ORIGIN}
    payload = {"jd": _VALID_JD, "technical_language": "vi", "consent": "true"}

    with TestClient(app) as client:
        for _ in range(2):
            res = client.post(
                "/api/v1/sessions",
                data=payload,
                files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
                headers=headers,
            )
            assert res.status_code == 503
            assert res.json()["error"]["code"] == "provider_unavailable"

        limited = client.post(
            "/api/v1/sessions",
            data=payload,
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers=headers,
        )
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limit_exceeded"


def test_create_session_consumes_rate_limit_on_payload_too_large() -> None:
    """PayloadTooLargeError không phải InputValidationError nên vẫn tính lượt."""
    app, _, _, _, _ = _build_api(
        settings=_make_settings(sessions_per_ip_per_hour=2, request_body_max_bytes=1_024),
        runtime_config=RuntimeConfig(
            accept_new_sessions=True, max_active_sessions=10, llm_fallback_enabled=False
        ),
    )
    headers = {"Origin": ALLOWED_ORIGIN}
    oversized_jd = "a" * 2_048

    with TestClient(app) as client:
        for _ in range(2):
            res = client.post(
                "/api/v1/sessions",
                data={"jd": oversized_jd, "technical_language": "vi", "consent": "true"},
                files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
                headers=headers,
            )
            assert res.status_code == 413
            assert res.json()["error"]["code"] == "payload_too_large"

        limited = client.post(
            "/api/v1/sessions",
            data={"jd": _VALID_JD, "technical_language": "vi", "consent": "true"},
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers=headers,
        )
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limit_exceeded"


def test_create_session_caps_input_error_refunds_per_ip() -> None:
    """Chỉ trả lượt lỗi đầu vào tối đa `input_errors_per_ip_per_hour` lần; vượt ngưỡng vẫn tính."""
    app, _, _, _, _ = _build_api(
        settings=_make_settings(sessions_per_ip_per_hour=2, input_errors_per_ip_per_hour=3),
        runtime_config=RuntimeConfig(
            accept_new_sessions=True, max_active_sessions=10, llm_fallback_enabled=False
        ),
    )
    headers = {"Origin": ALLOWED_ORIGIN}
    form_data = {"jd": _VALID_JD, "technical_language": "vi", "consent": "true"}

    with TestClient(app) as client:
        for _ in range(5):
            res = client.post(
                "/api/v1/sessions",
                data=form_data,
                files={"cv": ("broken.pdf", b"%PDF-1.7\n%corrupted-stream", "application/pdf")},
                headers=headers,
            )
            assert res.status_code == 422
            assert res.json()["error"]["code"] == "cv_unreadable"

        limited = client.post(
            "/api/v1/sessions",
            data=form_data,
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers=headers,
        )
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limit_exceeded"


def test_create_session_zero_input_error_budget_always_consumes_rate_limit() -> None:
    """Khi `input_errors_per_ip_per_hour=0`, mọi lỗi đầu vào đều tính lượt vào rate limit."""
    app, _, _, _, _ = _build_api(
        settings=_make_settings(sessions_per_ip_per_hour=2, input_errors_per_ip_per_hour=0),
        runtime_config=RuntimeConfig(
            accept_new_sessions=True, max_active_sessions=10, llm_fallback_enabled=False
        ),
    )
    headers = {"Origin": ALLOWED_ORIGIN}
    form_data = {"jd": _VALID_JD, "technical_language": "vi", "consent": "true"}

    with TestClient(app) as client:
        for _ in range(2):
            res = client.post(
                "/api/v1/sessions",
                data=form_data,
                files={"cv": ("broken.pdf", b"%PDF-1.7\n%corrupted-stream", "application/pdf")},
                headers=headers,
            )
            assert res.status_code == 422
            assert res.json()["error"]["code"] == "cv_unreadable"

        limited = client.post(
            "/api/v1/sessions",
            data=form_data,
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers=headers,
        )
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limit_exceeded"


def test_create_session_preserves_cv_error_when_rate_limit_refund_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Lỗi StorageError lúc trả lượt chỉ ghi log warning, client vẫn nhận lỗi CV gốc (422)."""

    class _FailingRefundStore(InMemorySessionStore):
        async def release_rate_limit(self, bucket: str) -> None:
            raise StorageError("db unavailable")

    cfg = _make_settings(sessions_per_ip_per_hour=2, input_errors_per_ip_per_hour=3)
    clk = _FakeClock()
    queue = InMemoryTaskQueue(max_attempts=cfg.worker_max_attempts)
    store = _FailingRefundStore(
        queue,
        job_ttl=DEFAULT_TTL,
        runtime_config=RuntimeConfig(
            accept_new_sessions=True, max_active_sessions=10, llm_fallback_enabled=False
        ),
    )
    fake_llm = _default_llm()
    interviewer = Interviewer(fake_llm, limits=FlowLimits.from_settings(cfg), settings=cfg)
    deps = ApiDeps(
        settings=cfg,
        sessions=store,
        llm=fake_llm,
        stt=None,
        interviewer=interviewer,
        clock=clk,
    )
    app = create_app(deps)

    with caplog.at_level(logging.WARNING), TestClient(app) as client:
        res = client.post(
            "/api/v1/sessions",
            data={"jd": _VALID_JD, "technical_language": "vi", "consent": "true"},
            files={"cv": ("broken.pdf", b"%PDF-1.7\n%corrupted-stream", "application/pdf")},
            headers={"Origin": ALLOWED_ORIGIN},
        )

    assert res.status_code == 422
    assert res.json()["error"]["code"] == "cv_unreadable"
    assert any(getattr(rec, "event", None) == "rate_limit_refund_failed" for rec in caplog.records)


def test_create_session_phone_only_jd_returns_jd_too_short_skips_llm_and_refunds() -> None:
    """JD toàn số điện thoại trả 400 jd_too_short qua API, không gọi LLM và trả lại lượt."""
    llm = _default_llm()
    app, _, _, _, _ = _build_api(
        llm=llm,
        settings=_make_settings(sessions_per_ip_per_hour=1, input_errors_per_ip_per_hour=5),
        runtime_config=RuntimeConfig(
            accept_new_sessions=True, max_active_sessions=10, llm_fallback_enabled=False
        ),
    )
    headers = {"Origin": ALLOWED_ORIGIN}

    with TestClient(app) as client:
        res = client.post(
            "/api/v1/sessions",
            data={"jd": "0912345678 " * 6, "technical_language": "vi", "consent": "true"},
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers=headers,
        )
        assert res.status_code == 400
        assert res.json()["error"]["code"] == "jd_too_short"
        assert llm.calls == []

        ok_res = client.post(
            "/api/v1/sessions",
            data={"jd": _VALID_JD, "technical_language": "vi", "consent": "true"},
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers=headers,
        )
        assert ok_res.status_code == 202
        assert len(llm.calls) == 1


def test_create_session_hr_language_explicit_default_and_empty() -> None:
    """POST /sessions nhận hr_language='vi', thiếu dùng default và chuỗi rỗng dùng default."""
    app, store, _, clk, _ = _build_api()
    headers = {"Origin": ALLOWED_ORIGIN}

    with TestClient(app) as client:
        res_vi = client.post(
            "/api/v1/sessions",
            data={
                "jd": _VALID_JD,
                "technical_language": "en",
                "hr_language": "vi",
                "consent": "true",
            },
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers=headers,
        )
        assert res_vi.status_code == 202
        sid_vi = str(res_vi.json()["session_id"])
        view_vi = client.get(f"/api/v1/sessions/{sid_vi}")
        assert view_vi.status_code == 200
        assert view_vi.json()["hr_language"] == "vi"
        assert view_vi.json()["technical_language"] == "en"

        res_missing = client.post(
            "/api/v1/sessions",
            data={"jd": _VALID_JD, "technical_language": "vi", "consent": "true"},
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers=headers,
        )
        assert res_missing.status_code == 202
        sid_missing = str(res_missing.json()["session_id"])
        view_missing = client.get(f"/api/v1/sessions/{sid_missing}")
        assert view_missing.status_code == 200
        assert view_missing.json()["hr_language"] == "en"

    rec_vi = asyncio.run(store.get(sid_vi, now=clk()))
    rec_missing = asyncio.run(store.get(sid_missing, now=clk()))
    assert rec_vi is not None and rec_vi.hr_language == "vi"
    assert rec_vi.candidate.hr_language == "vi"
    assert rec_missing is not None and rec_missing.hr_language == "en"

    app_cfg_vi, store_cfg_vi, _, clk_cfg_vi, _ = _build_api(
        settings=_make_settings(default_hr_language="vi")
    )
    with TestClient(app_cfg_vi) as client:
        res_empty = client.post(
            "/api/v1/sessions",
            data={
                "jd": _VALID_JD,
                "technical_language": "en",
                "hr_language": "",
                "consent": "true",
            },
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers=headers,
        )
        assert res_empty.status_code == 202
        sid_empty = str(res_empty.json()["session_id"])
        view_empty = client.get(f"/api/v1/sessions/{sid_empty}")
        assert view_empty.status_code == 200
        assert view_empty.json()["hr_language"] == "vi"

    rec_empty = asyncio.run(store_cfg_vi.get(sid_empty, now=clk_cfg_vi()))
    assert rec_empty is not None and rec_empty.hr_language == "vi"


def test_create_session_invalid_hr_language_returns_400_and_refunds_rate_limit() -> None:
    """hr_language='fr' trả 400 hr_language_invalid, không gọi LLM và hoàn lượt rate limit."""
    llm = _default_llm()
    app, _, _, _, _ = _build_api(
        llm=llm,
        settings=_make_settings(sessions_per_ip_per_hour=1, input_errors_per_ip_per_hour=5),
        runtime_config=RuntimeConfig(
            accept_new_sessions=True, max_active_sessions=10, llm_fallback_enabled=False
        ),
    )
    headers = {"Origin": ALLOWED_ORIGIN}

    with TestClient(app) as client:
        bad_res = client.post(
            "/api/v1/sessions",
            data={
                "jd": _VALID_JD,
                "technical_language": "vi",
                "hr_language": "fr",
                "consent": "true",
            },
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers=headers,
        )
        assert bad_res.status_code == 400
        assert bad_res.json()["error"]["code"] == "hr_language_invalid"
        assert llm.calls == []

        ok_res = client.post(
            "/api/v1/sessions",
            data={
                "jd": _VALID_JD,
                "technical_language": "vi",
                "hr_language": "vi",
                "consent": "true",
            },
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers=headers,
        )
        assert ok_res.status_code == 202


def test_question_view_language_follows_hr_and_technical_stages() -> None:
    """QuestionView.language đúng từng giai đoạn cả ở helper lẫn qua API /start và /answers."""
    expected_hr_vi: dict[Stage, Language] = {
        "intro_project": "vi",
        "project_deep_dive": "en",
        "skills": "en",
        "technical": "en",
        "jd_gap": "en",
        "scenario": "vi",
    }
    for idx, (stage_name, expected_lang) in enumerate(expected_hr_vi.items(), start=1):
        turn = InterviewTurn(
            turn_id=f"t_{idx}",
            stage=stage_name,
            topic_id=None,
            kind="main",
            main_question_index=idx,
            question="Sample interview question?",
            asked_at=BASE_NOW,
        )
        view = question_view(turn, "en", "vi")
        assert view.language == expected_lang
        assert question_view(turn, "vi", "en").language == ("en" if expected_lang == "vi" else "vi")

    def _end_decision(*, jd_ids: list[str] | None = None) -> InterviewerDecision:
        return InterviewerDecision(
            answer_assessment="Ứng viên trả lời đầy đủ.",
            topic_status="solid",
            jd_requirements_answered=jd_ids or [],
            action="end_stage",
            probe_type=None,
            question="",
        )

    llm = FakeLLM(
        structured_responses={
            CvExtraction: [
                CvExtraction(
                    projects=["Hệ thống phân loại văn bản bằng PyTorch và RAG."],
                    skills=["PyTorch", "RAG"],
                )
            ],
            InterviewerDecision: [
                _end_decision(),
                _end_decision(),
                _end_decision(),
                _end_decision(jd_ids=["R1"]),
            ],
            ForcedQuestion: [
                ForcedQuestion(question="How did you avoid data leakage in your pipeline?"),
                ForcedQuestion(question="How do you debug a PyTorch training run?"),
                ForcedQuestion(question="How do you evaluate that model?"),
                ForcedQuestion(question="Nếu mô hình kém dần trên production, bạn làm gì trước?"),
            ],
        }
    )
    app, store, queue, clk, _ = _build_api(
        llm=llm,
        settings=_make_settings(answer_min_interval_seconds=0),
    )
    plan = make_public_plan().model_copy(update={"technical_language": "en", "hr_language": "vi"})

    with TestClient(app) as client:
        r_create = client.post(
            "/api/v1/sessions",
            data={
                "jd": _VALID_JD,
                "technical_language": "en",
                "hr_language": "vi",
                "consent": "true",
            },
            files={"cv": ("cv.pdf", _VALID_CV_PDF, "application/pdf")},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r_create.status_code == 202
        sid = str(r_create.json()["session_id"])

        async def _prep_ready() -> None:
            rec = await store.get(sid, now=clk())
            assert rec is not None
            await store.update(
                sid,
                expected_version=rec.version,
                now=clk(),
                expires_at=clk() + DEFAULT_TTL,
                status="ready",
                plan=plan,
            )
            job = await queue.claim(worker_id="w1", now=clk())
            if job is not None:
                await queue.complete(job.job_id)

        asyncio.run(_prep_ready())

        r_start = client.post(f"/api/v1/sessions/{sid}/start", headers={"Origin": ALLOWED_ORIGIN})
        assert r_start.status_code == 200
        q_intro = r_start.json()
        assert q_intro["stage"] == "intro_project"
        assert q_intro["language"] == "vi"

        r_session = client.get(f"/api/v1/sessions/{sid}")
        assert r_session.status_code == 200
        assert r_session.json()["hr_language"] == "vi"
        assert r_session.json()["technical_language"] == "en"
        assert r_session.json()["current_question"]["language"] == "vi"

        current_turn_id = str(q_intro["turn_id"])
        for expected_next_stage, expected_next_lang in (
            ("project_deep_dive", "en"),
            ("skills", "en"),
            ("technical", "en"),
            ("scenario", "vi"),
        ):
            clk.advance(seconds=3)
            r_ans = client.post(
                f"/api/v1/sessions/{sid}/answers",
                json={"turn_id": current_turn_id, "text": "Câu trả lời mô phỏng đầy đủ."},
                headers={"Origin": ALLOWED_ORIGIN},
            )
            assert r_ans.status_code == 200
            next_q = r_ans.json()["next"]
            assert next_q is not None
            assert next_q["stage"] == expected_next_stage
            assert next_q["language"] == expected_next_lang
            current_turn_id = str(next_q["turn_id"])
