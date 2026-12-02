"""Kiểm thử end-to-end qua HTTP kết hợp FastAPI TestClient và worker Agent 1 trong RAM."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402
from pydantic import SecretStr  # noqa: E402
from tests.test_audio_wav import make_wav_bytes  # noqa: E402
from tests.test_store_contract import BASE_NOW, DEFAULT_TTL  # noqa: E402

from scripts._fake_interview import (  # noqa: E402
    SAMPLE_JD,
    SAMPLE_PITCH,
    SAMPLE_SKILLS,
    build_fake_llm,
    build_fake_stt,
    fake_settings,
)
from src.adapters.fake_embedding import FakeEmbeddingClient  # noqa: E402
from src.adapters.memory_stores import InMemorySessionStore, InMemoryTaskQueue  # noqa: E402
from src.adapters.sealed_store import InMemorySealedStore  # noqa: E402
from src.agent1_evaluator.retriever import BankRetriever  # noqa: E402
from src.agent2_interviewer.interviewer import Interviewer  # noqa: E402
from src.api.deps import ApiDeps  # noqa: E402
from src.api.main import create_app  # noqa: E402
from src.core.config import Settings  # noqa: E402
from src.interview_flow import FlowLimits  # noqa: E402
from src.schemas.report import EvaluationReport  # noqa: E402
from src.schemas.sealed import SealedRubric  # noqa: E402
from src.worker.handlers import WorkerDeps  # noqa: E402
from src.worker.main import drain  # noqa: E402

ALLOWED_ORIGIN = "http://localhost:8080"


class _FakeClock:
    """Đồng hồ giả dùng chung giữa dịch vụ API và worker trong test e2e."""

    def __init__(self, current: datetime = BASE_NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: Any) -> datetime:
        """Tăng đồng hồ thêm khoảng thời gian chỉ định."""
        self.current = self.current + timedelta(**kwargs)
        return self.current


def _build_stack() -> tuple[
    Any,
    InMemorySessionStore,
    InMemorySealedStore,
    WorkerDeps,
    _FakeClock,
]:
    """Dựng đầy đủ API + Worker dùng chung store/queue/FakeLLM/FakeSTT."""
    cfg = fake_settings(
        Settings(
            _env_file=None,
            allowed_origins=[ALLOWED_ORIGIN],
            cookie_secure=False,
            ip_hash_salt=SecretStr("x" * 16),
            sessions_per_ip_per_hour=20,
        )
    )
    clk = _FakeClock()
    queue = InMemoryTaskQueue(max_attempts=cfg.worker_max_attempts)
    sessions = InMemorySessionStore(queue, job_ttl=DEFAULT_TTL)
    sealed = InMemorySealedStore()
    llm = build_fake_llm()
    stt = build_fake_stt()
    embedder = FakeEmbeddingClient()
    retriever = BankRetriever(None, embedder)

    api_deps = ApiDeps(
        settings=cfg,
        sessions=sessions,
        llm=llm,
        stt=stt,
        interviewer=Interviewer(llm, limits=FlowLimits.from_settings(cfg), settings=cfg),
        clock=clk,
    )
    worker_deps = WorkerDeps(
        settings=cfg,
        sessions=sessions,
        queue=queue,
        sealed=sealed,
        llm=llm,
        retriever=retriever,
        embedder=embedder,
        clock=clk,
        worker_id="e2e-worker",
    )
    return create_app(api_deps), sessions, sealed, worker_deps, clk


def _rubric_texts(rubric: SealedRubric) -> list[str]:
    """Trích mọi văn bản rubric niêm phong để kiểm tra không lộ trước khi done."""
    texts: list[str] = []
    for topic in rubric.topic_rubrics:
        texts.append(topic.core_technical_truth)
        texts.extend(item.key for item in topic.must_have_keys)
        texts.extend(item.trap for item in topic.common_misconceptions_traps)
    texts.extend(rubric.product_thinking.criteria)
    return texts


def test_e2e_http_full_lifecycle_and_zero_rubric_leakage() -> None:
    """Đi hết luồng planning -> ready -> interviewing -> scoring -> done -> deleted qua HTTP."""
    app, sessions, sealed, worker_deps, clk = _build_stack()
    pre_done_bodies: list[str] = []

    with TestClient(app) as client:
        r_create = client.post(
            "/api/v1/sessions",
            data={
                "jd": SAMPLE_JD,
                "project_pitch": SAMPLE_PITCH,
                "skills": SAMPLE_SKILLS,
                "technical_language": "vi",
                "consent": "true",
            },
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r_create.status_code == 202
        assert r_create.json()["status"] == "planning"
        pre_done_bodies.append(r_create.text)
        sid = str(r_create.json()["session_id"])

        assert asyncio.run(drain(worker_deps)) >= 1
        ready_rec = asyncio.run(sessions.get(sid, now=clk()))
        assert ready_rec is not None and ready_rec.plan is not None
        rubric = asyncio.run(sealed.get_rubric(sid, plan_id=ready_rec.plan.plan_id, now=clk()))
        assert rubric is not None
        rubric_secrets = _rubric_texts(rubric)

        r_ready = client.get(f"/api/v1/sessions/{sid}")
        assert r_ready.status_code == 200
        assert r_ready.json()["status"] == "ready"
        pre_done_bodies.append(r_ready.text)

        r_start = client.post(f"/api/v1/sessions/{sid}/start", headers={"Origin": ALLOWED_ORIGIN})
        assert r_start.status_code == 200
        pre_done_bodies.append(r_start.text)
        current_turn_id = str(r_start.json()["turn_id"])

        # Lượt đầu dùng audio/wav PCM16 mono để kiểm đường STT + ẩn PII; lượt sau dùng text.
        wav_audio = make_wav_bytes(duration_s=2.0)
        status_now = "interviewing"
        step_count = 0
        while status_now == "interviewing" and step_count < 12:
            clk.advance(seconds=15)
            if step_count == 0:
                r_ans = client.post(
                    f"/api/v1/sessions/{sid}/answers",
                    content=wav_audio,
                    headers={
                        "Origin": ALLOWED_ORIGIN,
                        "Content-Type": "audio/wav",
                        "X-Turn-Id": current_turn_id,
                    },
                )
            else:
                r_ans = client.post(
                    f"/api/v1/sessions/{sid}/answers",
                    json={
                        "turn_id": current_turn_id,
                        "text": "Em tách riêng tập train và test trước khi chuẩn hóa dữ liệu.",
                    },
                    headers={"Origin": ALLOWED_ORIGIN},
                )
            assert r_ans.status_code == 200
            pre_done_bodies.append(r_ans.text)
            ans_data = r_ans.json()
            if step_count == 0:
                assert "canary.stt@example.com" not in ans_data["transcript"]
                assert "[EMAIL]" in ans_data["transcript"]
            status_now = ans_data["status"]
            step_count += 1
            if ans_data["next"] is not None:
                current_turn_id = str(ans_data["next"]["turn_id"])

        assert status_now == "scoring"
        assert asyncio.run(drain(worker_deps)) >= 1

        # Kiểm tra không có bất kỳ văn bản rubric nào rò rỉ trong các response trước khi done.
        combined_pre_done = "\n".join(pre_done_bodies)
        for secret_text in rubric_secrets:
            assert secret_text not in combined_pre_done

        r_done = client.get(f"/api/v1/sessions/{sid}")
        assert r_done.status_code == 200
        assert r_done.json()["status"] == "done"

        r_report = client.get(f"/api/v1/sessions/{sid}/report")
        assert r_report.status_code == 200
        report = EvaluationReport.model_validate(r_report.json())
        assert report.session_id == sid

        r_fb = client.post(
            f"/api/v1/sessions/{sid}/feedback",
            json={"rating": 5, "comment": "Buổi luyện tập rất rõ ràng."},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r_fb.status_code == 202

        r_del = client.delete(f"/api/v1/sessions/{sid}", headers={"Origin": ALLOWED_ORIGIN})
        assert r_del.status_code == 202
        assert r_del.json()["status"] == "deleted"

    assert asyncio.run(drain(worker_deps)) >= 1
    assert asyncio.run(sealed.get_rubric(sid, plan_id=ready_rec.plan.plan_id, now=clk())) is None
    assert sid not in asyncio.run(sealed.list_session_ids(limit=100))
    assert asyncio.run(sessions.get(sid, now=clk())) is None
    assert asyncio.run(sessions.get_report(sid, now=clk())) is None


def test_e2e_http_early_finish_scores_and_purges() -> None:
    """Kết thúc sớm bằng POST /finish vẫn chấm các lượt đã trả lời, trả báo cáo và dọn sạch."""
    app, sessions, sealed, worker_deps, clk = _build_stack()

    with TestClient(app) as client:
        r_create = client.post(
            "/api/v1/sessions",
            data={
                "jd": SAMPLE_JD,
                "project_pitch": SAMPLE_PITCH,
                "skills": SAMPLE_SKILLS,
                "technical_language": "vi",
                "consent": "true",
            },
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r_create.status_code == 202
        sid = str(r_create.json()["session_id"])

        asyncio.run(drain(worker_deps))
        ready_rec = asyncio.run(sessions.get(sid, now=clk()))
        assert ready_rec is not None and ready_rec.plan is not None
        r_start = client.post(f"/api/v1/sessions/{sid}/start", headers={"Origin": ALLOWED_ORIGIN})
        assert r_start.status_code == 200
        turn_id = str(r_start.json()["turn_id"])

        for _ in range(2):
            clk.advance(seconds=15)
            r_ans = client.post(
                f"/api/v1/sessions/{sid}/answers",
                json={
                    "turn_id": turn_id,
                    "text": "I built a PyTorch text classifier and separated train/test cleanly.",
                },
                headers={"Origin": ALLOWED_ORIGIN},
            )
            assert r_ans.status_code == 200
            if r_ans.json()["next"] is None:
                break
            turn_id = str(r_ans.json()["next"]["turn_id"])

        r_fin = client.post(f"/api/v1/sessions/{sid}/finish", headers={"Origin": ALLOWED_ORIGIN})
        assert r_fin.status_code == 202
        assert r_fin.json()["status"] == "scoring"

        asyncio.run(drain(worker_deps))
        r_done = client.get(f"/api/v1/sessions/{sid}")
        assert r_done.status_code == 200
        assert r_done.json()["status"] == "done"

        r_rep = client.get(f"/api/v1/sessions/{sid}/report")
        assert r_rep.status_code == 200
        report = EvaluationReport.model_validate(r_rep.json())
        assert report.session_id == sid

        r_del = client.delete(f"/api/v1/sessions/{sid}", headers={"Origin": ALLOWED_ORIGIN})
        assert r_del.status_code == 202

    asyncio.run(drain(worker_deps))
    assert asyncio.run(sealed.get_rubric(sid, plan_id=ready_rec.plan.plan_id, now=clk())) is None
    assert sid not in asyncio.run(sealed.list_session_ids(limit=100))
    assert asyncio.run(sessions.get(sid, now=clk())) is None
