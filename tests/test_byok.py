"""Unit tests cho chế độ BYOK (mã hóa AES-256-GCM, header API, worker) và bỏ trần 30 phút."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from tests.test_bank_sealed_store import make_sealed_rubric
from tests.test_bank_worker import _make_worker_deps, _planning_record, _worker_settings
from tests.test_store_contract import make_public_plan, make_session_id

import src.worker.handlers as worker_handlers  # noqa: TID251
from scripts._fake_interview import SAMPLE_CV_TEX, SAMPLE_JD, build_fake_llm
from src.adapters.fake_llm import FakeLLM
from src.adapters.memory_stores import InMemorySessionStore, InMemoryTaskQueue
from src.agent2_interviewer.interviewer import Interviewer
from src.api.deps import LLM_KEY_HEADER, ApiDeps, read_api_key_header
from src.api.main import create_app
from src.core.config import Settings
from src.core.errors import (
    AppError,
    ConfigurationError,
    ExternalProviderError,
    InputValidationError,
)
from src.core.key_crypto import decrypt_user_secret, encrypt_user_secret
from src.intake.cv_extractor import CvExtraction
from src.interview_flow import FlowLimits, PreliminaryAssessment, decide_next
from src.ports.task_queue import JobRequest
from src.schemas.public import (
    CandidateInput,
    InterviewTurn,
    IsolatedInterviewSessionState,
    JdRequirement,
    PublicInterviewPlan,
    StageGoal,
    StagePlan,
    TopicPublic,
)
from src.worker.main import process_one  # noqa: TID251

MASTER_KEY = SecretStr("a-very-strong-test-master-key-32bytes")
NOW = datetime(2026, 12, 9, 10, 0, 0, tzinfo=UTC)


def test_encrypt_decrypt_roundtrip_and_aad_binding() -> None:
    """Mã hóa/giải mã AES-256-GCM khớp theo `session_id`; đổi khóa hay `session_id` đều bị chặn."""
    sid = "a" * 32
    secret = "AIzaSyExampleKeyForTesting123456"
    token = encrypt_user_secret(secret, master_key=MASTER_KEY, session_id=sid)

    assert token.startswith("v1:")
    assert secret not in token
    recovered = decrypt_user_secret(token, master_key=MASTER_KEY, session_id=sid)
    assert recovered.get_secret_value() == secret

    # Tráo sang phiên khác (sai AAD) phải thất bại.
    with pytest.raises(AppError) as wrong_sid:
        decrypt_user_secret(token, master_key=MASTER_KEY, session_id="b" * 32)
    assert wrong_sid.value.code == "byok_key_decrypt_failed"

    # Sai master key phải thất bại.
    with pytest.raises(AppError) as wrong_master:
        decrypt_user_secret(
            token, master_key=SecretStr("another-master-key-of-sufficient-len"), session_id=sid
        )
    assert wrong_master.value.code == "byok_key_decrypt_failed"

    # Master key quá ngắn báo ConfigurationError.
    with pytest.raises(ConfigurationError):
        encrypt_user_secret(secret, master_key=SecretStr("short"), session_id=sid)


def test_settings_byok_and_no_default_time_limit() -> None:
    """Mặc định không có trần 30 phút; bật BYOK bắt buộc có `byok_encryption_key` >= 16 byte."""
    default = Settings(_env_file=None)
    assert default.interview_time_limit_minutes is None
    assert default.byok_enabled is False

    for empty_val in ("", "0", "none", "None", 0, None):
        cfg = Settings(_env_file=None, interview_time_limit_minutes=empty_val)  # type: ignore[arg-type]
        assert cfg.interview_time_limit_minutes is None

    with pytest.raises(ValidationError):
        Settings(_env_file=None, byok_enabled=True)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, byok_enabled=True, byok_encryption_key=SecretStr("too-short"))

    ok = Settings(_env_file=None, byok_enabled=True, byok_encryption_key=MASTER_KEY)
    assert ok.byok_enabled is True


def test_decide_next_never_ends_on_time_when_time_limit_is_none() -> None:
    """Khi `time_limit=None`, phiên không kết thúc vì thời gian kể cả sau 3 tiếng."""
    sid = "a" * 32
    plan = PublicInterviewPlan(
        technical_language="vi",
        hr_language="en",
        jd_requirements=[
            JdRequirement(
                id="R1",
                summary="Python",
                evidence="Python experience",
                importance="must",
                topic="ML_Fundamentals",
                difficulty_tier="fundamental",
            )
        ],
        stage_plan=StagePlan(
            projects=["Recommender system in PyTorch"],
            skills=["Python"],
            goals=[
                StageGoal(
                    stage="intro_project",
                    objective="Intro",
                    seed_question="Please introduce yourself and your project.",
                ),
                StageGoal(stage="project_deep_dive", objective="Deep dive"),
                StageGoal(
                    stage="skills",
                    objective="Skills",
                    seed_question="Hãy chia sẻ cách bạn dùng Python trong dự án.",
                ),
                StageGoal(stage="technical", objective="Technical"),
                StageGoal(stage="jd_gap", objective="JD gap"),
                StageGoal(
                    stage="scenario",
                    objective="Scenario",
                    seed_question="What would you do if production latency spikes?",
                ),
            ],
        ),
        topics=[
            TopicPublic(
                topic_id="T1",
                name="Overfitting",
                stage="technical",
                jd_requirement_ids=["R1"],
                probe_hints=["ask about regularization"],
            )
        ],
        glossary=["PyTorch"],
    )
    limits = FlowLimits.from_settings(Settings(_env_file=None))
    assert limits.time_limit is None

    initial = IsolatedInterviewSessionState.from_plan(sid, plan)
    interviewer = Interviewer(FakeLLM(), limits=limits)
    started = interviewer.start(initial, plan, now=NOW)
    # Ghi nhận câu trả lời sau 3 tiếng -> không được kết thúc vì time_limit.
    later = NOW + timedelta(hours=3)
    answered_turn = started.state.turns[0].model_copy(
        update={"answer_raw": "I built an ML pipeline."}
    )
    state_with_answer = started.state.model_copy(update={"turns": [answered_turn]})
    assessment = PreliminaryAssessment(
        topic_status="solid",
        jd_requirements_answered=[],
        proposed_action="end_stage",
        probe_type=None,
    )
    decision = decide_next(state_with_answer, plan, assessment, limits=limits, now=later)
    assert decision.action != "end"


def test_public_config_and_byok_create_session_auth_errors() -> None:
    """GET /api/v1/config trả đúng chế độ BYOK; thiếu key báo 422; key sai báo 401."""
    settings = Settings(
        _env_file=None,
        byok_enabled=True,
        byok_encryption_key=MASTER_KEY,
        llm_provider="gemini",
        agent1_model="gemini-test-1",
        agent2_model="gemini-test-2",
        allowed_origins=["http://localhost:8080"],
        cookie_secure=False,
        rate_limit_ip_salt=SecretStr("0" * 32),
    )
    queue = InMemoryTaskQueue(max_attempts=3)
    store = InMemorySessionStore(queue, job_ttl=timedelta(hours=24))
    deps = ApiDeps(
        settings=settings,
        sessions=store,
        llm=None,
        stt=None,
        interviewer=None,
        clock=lambda: NOW,
    )
    client = TestClient(create_app(deps))

    cfg_resp = client.get("/api/v1/config")
    assert cfg_resp.status_code == 200
    assert cfg_resp.json() == {
        "byok_enabled": True,
        "server_llm_configured": False,
        "server_stt_configured": False,
        "time_limit_seconds": None,
        "service_hours": None,
    }

    # Thiếu header X-LLM-Api-Key -> 422 llm_api_key_required
    missing = client.post(
        "/api/v1/sessions",
        headers={"Origin": "http://localhost:8080"},
        data={"jd": "x" * 60, "consent": "true"},
        files={"cv": ("cv.tex", b"\\documentclass{article}\\begin{document}x\\end{document}")},
    )
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "llm_api_key_required"

    # Provider từ chối key (llm_auth_error) -> 401 rõ ràng
    class _RejectKeyLLM(FakeLLM):
        async def generate_structured(self, **kwargs):  # type: ignore[override]
            raise ExternalProviderError("auth failed", code="llm_auth_error")

    valid_tex = (
        b"\\documentclass{article}\\begin{document}"
        b"Projects: Built an end-to-end machine learning recommender system in PyTorch "
        b"with FastAPI backend, PostgreSQL storage, and evaluation pipeline on 100k rows. "
        b"Skills: Python, PyTorch, FastAPI, SQL, Docker."
        b"\\end{document}"
    )
    with patch("src.api.deps.build_llm_client", return_value=_RejectKeyLLM()):
        bad_key = client.post(
            "/api/v1/sessions",
            headers={
                "Origin": "http://localhost:8080",
                "X-LLM-Api-Key": "AIzaBadKey123",
            },
            data={"jd": "Machine learning engineer intern working with Python and PyTorch models."},
            files={"cv": ("cv.tex", valid_tex)},
        )
        # Thiếu consent vẫn báo 422 trước; gửi đủ consent thì gặp 401 từ LLM
        assert bad_key.status_code == 422

        bad_key_with_consent = client.post(
            "/api/v1/sessions",
            headers={
                "Origin": "http://localhost:8080",
                "X-LLM-Api-Key": "AIzaBadKey123",
            },
            data={
                "jd": "Machine learning engineer intern working with Python and PyTorch models.",
                "consent": "true",
            },
            files={"cv": ("cv.tex", valid_tex)},
        )
        assert bad_key_with_consent.status_code == 401
        assert bad_key_with_consent.json()["error"]["code"] == "llm_auth_error"


@pytest.mark.parametrize("end_kind", ["done", "failed"])
def test_store_wipes_encrypted_key_on_session_end(end_kind: str) -> None:
    """`complete_with_report` và `mark_failed` đều xóa `llm_api_key_enc` về `None` ngay lập tức."""
    import asyncio

    from src.ports.session_store import SessionRecord
    from src.ports.task_queue import JobRequest
    from src.schemas.report import (
        EvaluationReport,
        GroupScore,
        ProductThinkingReport,
        ReportVersions,
        StyleReport,
    )

    queue = InMemoryTaskQueue(max_attempts=3)
    store = InMemorySessionStore(queue, job_ttl=timedelta(hours=24))
    sid = "c" * 32
    enc = encrypt_user_secret("AIzaSecretToWipe", master_key=MASTER_KEY, session_id=sid)
    record = SessionRecord(
        session_id=sid,
        status="scoring",
        token_hash="0" * 64,
        technical_language="vi",
        hr_language="en",
        consent_at=NOW,
        candidate=CandidateInput(
            jd_text="x" * 60,
            cv_projects=["Built an ML pipeline in PyTorch."],
            skills=["Python"],
            technical_language="vi",
            hr_language="en",
        ),
        llm_api_key_enc=enc,
        created_at=NOW,
        last_activity_at=NOW,
        expires_at=NOW + timedelta(hours=24),
    )

    async def _run() -> SessionRecord | None:
        await store.create(record, job=JobRequest(kind="score", session_id=sid))
        if end_kind == "done":
            report = EvaluationReport(
                session_id=sid,
                language="vi",
                overall_score=None,
                group_scores=[
                    GroupScore(
                        group="project",
                        nominal_weight=0.30,
                        effective_weight=0.0,
                        score=None,
                        topic_ids=[],
                    ),
                    GroupScore(
                        group="skills_technical",
                        nominal_weight=0.40,
                        effective_weight=0.0,
                        score=None,
                        topic_ids=[],
                    ),
                    GroupScore(
                        group="jd_gap",
                        nominal_weight=0.15,
                        effective_weight=0.0,
                        score=None,
                        topic_ids=[],
                    ),
                    GroupScore(
                        group="scenario",
                        nominal_weight=0.15,
                        effective_weight=0.0,
                        score=None,
                        topic_ids=[],
                    ),
                ],
                topics=[],
                jd_match=[],
                strengths=["Nắm vững nền tảng kỹ thuật"],
                weaknesses=["Cần trình bày ngắn gọn hơn"],
                improvement_plan=["Luyện thêm câu hỏi tình huống"],
                product_thinking=ProductThinkingReport(
                    criteria=[],
                    observed_count=0,
                    summary="Chưa đủ tín hiệu để đánh giá Product Thinking.",
                ),
                style=StyleReport(feedback=["Ro rang"], star_rewrites=[]),
                disclaimer="Chi mang tinh luyen tap.",
                versions=ReportVersions(prompts={}, models={}, bank_version="v1"),
            )
            await store.complete_with_report(
                sid,
                report,
                expected_version=0,
                now=NOW,
                expires_at=NOW + timedelta(hours=24),
            )
        else:
            await store.mark_failed(
                sid, from_status="scoring", failure_code="llm_auth_error", now=NOW
            )
        return await store.get(sid, now=NOW)

    loaded = asyncio.run(_run())
    assert loaded is not None
    assert loaded.llm_api_key_enc is None
    _ = Interviewer  # giữ import kiểm tra khả dụng


class _ForbiddenServerLLM(FakeLLM):
    """LLM server giả: báo lỗi ngay nếu worker hay API gọi nhầm khi phiên có khóa BYOK."""

    async def generate_text(self, **kwargs: Any) -> Any:  # type: ignore[override]
        raise AssertionError("Không được gọi LLM server khi phiên dùng khóa BYOK.")

    async def generate_structured(self, **kwargs: Any) -> Any:  # type: ignore[override]
        raise AssertionError("Không được gọi LLM server khi phiên dùng khóa BYOK.")


def _auth_error() -> ExternalProviderError:
    """Tạo lỗi xác thực vĩnh viễn từ provider (401, không thử lại)."""
    err = ExternalProviderError("provider auth rejected", code="llm_auth_error")
    err.provider_status = 401
    return err


class _PermanentAuthFailLLM(FakeLLM):
    """LLM giả luôn ném lỗi xác thực 401 không thể thử lại."""

    async def generate_text(self, **kwargs: Any) -> Any:  # type: ignore[override]
        raise _auth_error()

    async def generate_structured(self, **kwargs: Any) -> Any:  # type: ignore[override]
        raise _auth_error()


def _make_request_with_header(name: str, value: str) -> Request:
    """Dựng FastAPI Request tối thiểu chứa một header đơn."""
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/sessions",
        "headers": [(name.lower().encode("latin-1"), value.encode("latin-1"))],
    }
    return Request(scope)


def test_handle_plan_uses_byok_key_and_never_calls_server_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """handle_plan giải mã khóa BYOK để dựng LLM và không bao giờ gọi `deps.llm`."""
    sid = make_session_id("byok_plan")
    user_secret = "AIzaSyByokPlanKeyTest123456"
    cfg = _worker_settings(byok_enabled=True, byok_encryption_key=MASTER_KEY)
    deps = _make_worker_deps(llm=_ForbiddenServerLLM(), settings=cfg)
    enc = encrypt_user_secret(user_secret, master_key=MASTER_KEY, session_id=sid)
    rec = _planning_record(sid, deps.clock()).model_copy(update={"llm_api_key_enc": enc})

    captured_keys: list[SecretStr | None] = []
    scripted_llm = build_fake_llm()

    def _fake_build_llm(settings: Settings, *, api_key: SecretStr | None = None) -> FakeLLM:
        captured_keys.append(api_key)
        return scripted_llm

    monkeypatch.setattr(worker_handlers, "build_llm_client", _fake_build_llm)

    async def _run() -> Any:
        await deps.sessions.create(rec, job=JobRequest("plan", sid))
        await worker_handlers.handle_plan(sid, deps)
        return await deps.sessions.get(sid, now=deps.clock())

    loaded = asyncio.run(_run())
    assert len(captured_keys) == 1
    assert captured_keys[0] is not None
    assert captured_keys[0].get_secret_value() == user_secret
    assert loaded is not None
    assert loaded.status == "ready"
    assert loaded.plan is not None


def test_handle_score_uses_byok_key_and_wipes_key_on_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """handle_score dùng khóa BYOK khi chấm điểm, xong `done` và xóa `llm_api_key_enc`."""
    sid = make_session_id("byok_score")
    pid = "d" * 32
    user_secret = "AIzaSyByokScoreKeyTest987654"
    plan = make_public_plan().model_copy(update={"plan_id": pid})
    cfg = _worker_settings(byok_enabled=True, byok_encryption_key=MASTER_KEY)
    deps = _make_worker_deps(llm=_ForbiddenServerLLM(), settings=cfg)
    enc = encrypt_user_secret(user_secret, master_key=MASTER_KEY, session_id=sid)

    state = IsolatedInterviewSessionState.from_plan(sid, plan).model_copy(
        update={
            "started_at": deps.clock(),
            "current_stage": "technical",
            "turns": [
                InterviewTurn(
                    turn_id="turn_1",
                    stage="technical",
                    topic_id="T1",
                    kind="main",
                    main_question_index=1,
                    question="Data leakage là gì?",
                    answer_raw="Em tách tập train và test trước khi chuẩn hóa.",
                    asked_at=deps.clock(),
                    answered_at=deps.clock() + timedelta(seconds=10),
                )
            ],
        }
    )
    rec = _planning_record(sid, deps.clock()).model_copy(
        update={"status": "scoring", "plan": plan, "state": state, "llm_api_key_enc": enc}
    )

    captured_keys: list[SecretStr | None] = []
    scripted_llm = build_fake_llm()

    def _fake_build_llm(settings: Settings, *, api_key: SecretStr | None = None) -> FakeLLM:
        captured_keys.append(api_key)
        return scripted_llm

    monkeypatch.setattr(worker_handlers, "build_llm_client", _fake_build_llm)

    async def _run() -> tuple[bool, Any, Any]:
        await deps.sessions.create(rec, job=JobRequest("score", sid))
        await deps.sealed.put_rubric(
            make_sealed_rubric(sid, plan_id=pid), expires_at=deps.clock() + timedelta(hours=25)
        )
        processed = await process_one(deps)
        loaded = await deps.sessions.get(sid, now=deps.clock())
        report = await deps.sessions.get_report(sid, now=deps.clock())
        return processed, loaded, report

    processed, loaded, report = asyncio.run(_run())
    assert processed is True
    assert len(captured_keys) == 1
    assert captured_keys[0] is not None
    assert captured_keys[0].get_secret_value() == user_secret
    assert loaded is not None
    assert loaded.status == "done"
    assert loaded.llm_api_key_enc is None
    assert report is not None and report.session_id == sid


def test_plan_job_permanent_llm_error_marks_failed_and_wipes_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Job `plan` gặp lỗi vĩnh viễn từ LLM -> phiên `failed` và xóa sạch `llm_api_key_enc`."""
    sid = make_session_id("byok_fail")
    enc = encrypt_user_secret("AIzaSyWillBeWipedOnFail123", master_key=MASTER_KEY, session_id=sid)
    cfg = _worker_settings(byok_enabled=True, byok_encryption_key=MASTER_KEY)
    deps = _make_worker_deps(llm=_ForbiddenServerLLM(), settings=cfg)
    rec = _planning_record(sid, deps.clock()).model_copy(update={"llm_api_key_enc": enc})

    monkeypatch.setattr(
        worker_handlers,
        "build_llm_client",
        lambda *_args, **_kwargs: _PermanentAuthFailLLM(),
    )

    async def _run() -> tuple[bool, Any, Any]:
        await deps.sessions.create(rec, job=JobRequest("plan", sid))
        processed = await process_one(deps)
        loaded = await deps.sessions.get(sid, now=deps.clock())
        next_claim = await deps.queue.claim(worker_id="w2", now=deps.clock() + timedelta(hours=1))
        return processed, loaded, next_claim

    processed, loaded, next_claim = asyncio.run(_run())
    assert processed is True
    assert loaded is not None
    assert loaded.status == "failed"
    assert loaded.failure_code == "llm_auth_error"
    assert loaded.llm_api_key_enc is None
    assert next_claim is None


@pytest.mark.parametrize("case", ["wrong_aad", "corrupted_token", "missing_master_key"])
def test_worker_byok_decrypt_failures_fail_cleanly_without_leaking_secrets(
    case: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Lỗi giải mã BYOK fail ngay không retry, xóa khóa và không lộ secret ra log/exception."""
    sid = make_session_id("byok_dec_err")
    user_secret = "AIzaSyCanarySecretNeverLeak999"
    master_secret = MASTER_KEY.get_secret_value()

    if case == "wrong_aad":
        bad_enc = encrypt_user_secret(
            user_secret, master_key=MASTER_KEY, session_id=make_session_id("other")
        )
        cfg = _worker_settings(byok_enabled=True, byok_encryption_key=MASTER_KEY)
        expected_codes = {"byok_key_decrypt_failed"}
    elif case == "corrupted_token":
        valid_enc = encrypt_user_secret(user_secret, master_key=MASTER_KEY, session_id=sid)
        bad_enc = valid_enc.removeprefix("v1:")
        cfg = _worker_settings(byok_enabled=True, byok_encryption_key=MASTER_KEY)
        expected_codes = {"byok_key_decrypt_failed", "byok_key_invalid"}
    else:
        bad_enc = encrypt_user_secret(user_secret, master_key=MASTER_KEY, session_id=sid)
        cfg = _worker_settings(byok_enabled=False, byok_encryption_key=None)
        expected_codes = {"byok_key_missing"}

    deps = _make_worker_deps(llm=_ForbiddenServerLLM(), settings=cfg)
    rec = _planning_record(sid, deps.clock()).model_copy(update={"llm_api_key_enc": bad_enc})

    build_calls = 0

    def _forbid_build_llm(*_args: Any, **_kwargs: Any) -> FakeLLM:
        nonlocal build_calls
        build_calls += 1
        raise AssertionError("Không được gọi build_llm_client khi giải mã BYOK thất bại.")

    monkeypatch.setattr(worker_handlers, "build_llm_client", _forbid_build_llm)

    with pytest.raises(AppError) as exc_info:
        worker_handlers._resolve_worker_llm(rec, deps)
    exc_text = str(exc_info.value)

    async def _run() -> tuple[bool, Any, Any]:
        await deps.sessions.create(rec, job=JobRequest("plan", sid))
        processed = await process_one(deps)
        loaded = await deps.sessions.get(sid, now=deps.clock())
        next_claim = await deps.queue.claim(worker_id="w2", now=deps.clock() + timedelta(hours=1))
        return processed, loaded, next_claim

    with caplog.at_level(logging.DEBUG):
        processed, loaded, next_claim = asyncio.run(_run())

    assert processed is True
    assert loaded is not None
    assert loaded.status == "failed"
    assert loaded.failure_code in expected_codes
    assert loaded.llm_api_key_enc is None
    assert next_claim is None
    assert build_calls == 0

    combined_output = "\n".join(
        [exc_text, caplog.text, *(record.getMessage() for record in caplog.records)]
    )
    assert user_secret not in combined_output
    assert bad_enc not in combined_output
    assert master_secret not in combined_output


def test_byok_disabled_ignores_api_key_header_on_create_session() -> None:
    """BYOK tắt nhưng vẫn gửi `X-LLM-Api-Key`: bỏ qua header, dùng LLM server, không lưu khóa."""
    settings = Settings(
        _env_file=None,
        byok_enabled=False,
        byok_encryption_key=None,
        allowed_origins=["http://localhost:8080"],
        cookie_secure=False,
        rate_limit_ip_salt=SecretStr("0" * 32),
        embedding_provider="fake",
    )
    server_llm = FakeLLM(
        structured_responses={
            CvExtraction: [
                CvExtraction(
                    projects=["Hệ thống phân loại đánh giá khách hàng bằng PyTorch và RAG."],
                    skills=["PyTorch", "RAG"],
                )
            ]
        }
    )
    queue = InMemoryTaskQueue(max_attempts=3)
    store = InMemorySessionStore(queue, job_ttl=timedelta(hours=24))
    deps = ApiDeps(
        settings=settings,
        sessions=store,
        llm=server_llm,
        stt=None,
        interviewer=Interviewer(
            server_llm, limits=FlowLimits.from_settings(settings), settings=settings
        ),
        clock=lambda: NOW,
    )
    client = TestClient(create_app(deps))

    resp = client.post(
        "/api/v1/sessions",
        headers={
            "Origin": "http://localhost:8080",
            "X-LLM-Api-Key": "AIzaClientSentWhileByokDisabled",
        },
        data={"jd": SAMPLE_JD, "consent": "true"},
        files={"cv": ("cv.tex", SAMPLE_CV_TEX)},
    )

    assert resp.status_code == 202
    sid = resp.json()["session_id"]
    record = asyncio.run(store.get(sid, now=NOW))
    assert record is not None
    assert record.llm_api_key_enc is None
    assert len(server_llm.calls) == 1


def test_read_api_key_header_disabled_and_invalid_values() -> None:
    """Tắt BYOK thì trả None; bật thì từ chối khóa có khoảng trắng, ngoài ASCII hoặc > 256."""
    assert (
        read_api_key_header(
            _make_request_with_header(LLM_KEY_HEADER, "AIzaValidKey123"),
            LLM_KEY_HEADER,
            enabled=False,
        )
        is None
    )
    assert (
        read_api_key_header(
            _make_request_with_header(LLM_KEY_HEADER, "bad key with spaces"),
            LLM_KEY_HEADER,
            enabled=False,
        )
        is None
    )

    trimmed = read_api_key_header(
        _make_request_with_header(LLM_KEY_HEADER, "  AIzaValidKey123  "),
        LLM_KEY_HEADER,
        enabled=True,
    )
    assert trimmed is not None
    assert trimmed.get_secret_value() == "AIzaValidKey123"

    with pytest.raises(InputValidationError) as space_err:
        read_api_key_header(
            _make_request_with_header(LLM_KEY_HEADER, "AIza bad key"),
            LLM_KEY_HEADER,
            enabled=True,
        )
    assert space_err.value.code == "api_key_invalid"
    assert space_err.value.http_status == 422

    with pytest.raises(InputValidationError) as long_err:
        read_api_key_header(
            _make_request_with_header(LLM_KEY_HEADER, "A" * 257),
            LLM_KEY_HEADER,
            enabled=True,
        )
    assert long_err.value.code == "api_key_invalid"
    assert long_err.value.http_status == 422

    # Ký tự ngoài ASCII (header latin-1) phải bị chặn 422 thay vì để httpx lỗi 500 về sau.
    with pytest.raises(InputValidationError) as non_ascii_err:
        read_api_key_header(
            _make_request_with_header(LLM_KEY_HEADER, "AIzaKhóa123"),
            LLM_KEY_HEADER,
            enabled=True,
        )
    assert non_ascii_err.value.code == "api_key_invalid"
