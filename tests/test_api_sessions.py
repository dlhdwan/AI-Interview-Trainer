"""Kiểm thử vòng đời phiên phỏng vấn qua HTTP: tạo, xem, start, finish, report, feedback, xóa."""

from __future__ import annotations

import asyncio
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
from src.api.deps import ApiDeps  # noqa: E402
from src.api.main import create_app  # noqa: E402
from src.api.routes import sessions as sessions_route  # noqa: E402
from src.api.security import SESSION_COOKIE  # noqa: E402
from src.core.config import Settings  # noqa: E402
from src.intake.cv_extractor import CvExtraction  # noqa: E402
from src.interview_flow import FlowLimits  # noqa: E402
from src.ports.session_store import FeedbackRecord, RuntimeConfig  # noqa: E402
from src.schemas.report import EvaluationReport  # noqa: E402

ALLOWED_ORIGIN = "http://localhost:8080"
_VALID_JD = (
    "Tuyển dụng thực tập sinh AI/ML: nắm vững kiểm soát data leakage, PyTorch và pipeline RAG."
)
_VALID_PITCH = (
    "Em xây dựng hệ thống phân loại đánh giá khách hàng bằng PyTorch và truy xuất tài liệu RAG."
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
        "ip_hash_salt": SecretStr("x" * 16),
        "embedding_provider": "fake",
        "sessions_per_ip_per_hour": 20,
    }
    params.update(overrides)
    return Settings(**params)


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
    fake_llm = llm or FakeLLM()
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


def _make_pdf_bytes(text: str) -> bytes:
    """Tạo file PDF hợp lệ có lớp văn bản hoàn toàn trong bộ nhớ."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def _create_via_http(client: TestClient, *, jd: str = _VALID_JD) -> str:
    """Gọi POST /api/v1/sessions hợp lệ và trả về session_id."""
    res = client.post(
        "/api/v1/sessions",
        data={
            "jd": jd,
            "project_pitch": _VALID_PITCH,
            "skills": "PyTorch, RAG",
            "technical_language": "vi",
            "consent": "true",
        },
        headers={"Origin": ALLOWED_ORIGIN},
    )
    assert res.status_code == 202
    return str(res.json()["session_id"])


def test_create_session_without_cv_redacts_pii_and_enqueues_plan() -> None:
    """Tạo phiên hợp lệ trả 202 planning, đặt cookie, ẩn PII và thêm job plan."""
    app, store, queue, clk, _ = _build_api()
    canary_email = "jd.canary@example.com"

    with TestClient(app) as client:
        res = client.post(
            "/api/v1/sessions",
            data={
                "jd": f"{_VALID_JD} Liên hệ: {canary_email}.",
                "project_pitch": _VALID_PITCH,
                "skills": "PyTorch, RAG",
                "technical_language": "vi",
                "consent": "true",
            },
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
    assert job is not None
    assert job.kind == "plan"
    assert job.session_id == sid


@pytest.mark.parametrize("consent_value", [None, "false", "yes", ""])
def test_create_session_requires_consent_true(consent_value: str | None) -> None:
    """Thiếu consent hoặc consent khác 'true' phải trả 422 consent_required."""
    app, _, _, _, _ = _build_api()
    form: dict[str, str] = {
        "jd": _VALID_JD,
        "project_pitch": _VALID_PITCH,
        "technical_language": "vi",
    }
    if consent_value is not None:
        form["consent"] = consent_value

    with TestClient(app) as client:
        res = client.post("/api/v1/sessions", data=form, headers={"Origin": ALLOWED_ORIGIN})
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "consent_required"


def test_create_session_rejects_short_jd_and_non_pdf_cv() -> None:
    """JD quá ngắn trả lỗi intake 400; CV không phải PDF trả lỗi cv_invalid 400."""
    app, _, _, _, _ = _build_api()
    with TestClient(app) as client:
        res_short = client.post(
            "/api/v1/sessions",
            data={
                "jd": "Quá ngắn",
                "project_pitch": _VALID_PITCH,
                "consent": "true",
            },
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert res_short.status_code == 400
        assert res_short.json()["error"]["code"] == "jd_too_short"

        res_bad_cv = client.post(
            "/api/v1/sessions",
            data={
                "jd": _VALID_JD,
                "project_pitch": _VALID_PITCH,
                "consent": "true",
            },
            files={"cv": ("fake.pdf", b"NOT_A_PDF_HEADER" * 20, "application/pdf")},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert res_bad_cv.status_code == 400
        assert res_bad_cv.json()["error"]["code"] == "cv_invalid"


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
                "project_pitch": _VALID_PITCH,
                "skills": "PyTorch",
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
    app, store, queue, clk, cfg = _build_api()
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
                "project_pitch": _VALID_PITCH,
                "skills": "PyTorch, RAG",
                "technical_language": "vi",
                "consent": "true",
            }
            tasks = [
                client.post(
                    "/api/v1/sessions",
                    data=payload,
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
