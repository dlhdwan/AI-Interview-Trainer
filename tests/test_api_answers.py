"""Kiểm thử endpoint trả lời câu hỏi phỏng vấn (text, audio, idempotency, race, lỗi)."""

from __future__ import annotations

import asyncio
import tempfile
from datetime import datetime, timedelta
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402
from pydantic import SecretStr  # noqa: E402
from tests.test_audio_wav import make_wav_bytes  # noqa: E402
from tests.test_store_contract import (  # noqa: E402
    BASE_NOW,
    DEFAULT_TTL,
    make_public_plan,
)

from src.adapters.fake_llm import FakeLLM  # noqa: E402
from src.adapters.fake_stt import FakeSpeechToText  # noqa: E402
from src.adapters.memory_stores import InMemorySessionStore, InMemoryTaskQueue  # noqa: E402
from src.agent2_interviewer.interviewer import Interviewer  # noqa: E402
from src.agent2_interviewer.schemas import ForcedQuestion, InterviewerDecision  # noqa: E402
from src.api.deps import ApiDeps  # noqa: E402
from src.api.main import create_app  # noqa: E402
from src.core.config import Settings  # noqa: E402
from src.core.errors import ExternalProviderError, SessionConflictError  # noqa: E402
from src.intake.cv_extractor import CvExtraction  # noqa: E402
from src.intake.glossary import trim_glossary  # noqa: E402
from src.intake.pipeline import redact_answer  # noqa: E402
from src.interview_flow import FlowLimits  # noqa: E402
from src.ports.session_store import SessionRecord, SessionStatus  # noqa: E402
from src.ports.task_queue import JobRequest  # noqa: E402
from src.schemas.public import IsolatedInterviewSessionState, PublicInterviewPlan  # noqa: E402

ALLOWED_ORIGIN = "http://localhost:8080"
_VALID_JD = "Tuyển thực tập sinh AI/ML: nắm vững kiểm soát data leakage, PyTorch và pipeline RAG."
_VALID_CV_TEX: bytes = (
    "\\documentclass{article}\n"
    "\\begin{document}\n"
    "\\section*{Projects}\n"
    "Em xây dựng hệ thống phân loại đánh giá sản phẩm bằng PyTorch "
    "và truy xuất tài liệu RAG với đánh giá trên tập kiểm thử độc lập.\n"
    "\\section*{Skills}\n"
    "PyTorch, RAG, Python, FastAPI\n"
    "\\end{document}\n"
).encode()


class _FakeClock:
    """Đồng hồ giả điều khiển tay cho các kiểm tra khoảng thời gian giữa lượt trả lời."""

    def __init__(self, current: datetime = BASE_NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: Any) -> datetime:
        """Tăng đồng hồ thêm khoảng thời gian chỉ định."""
        self.current = self.current + timedelta(**kwargs)
        return self.current


class _RaceFirstUpdateStore(InMemorySessionStore):
    """Giả lập đua cập nhật: lần update thứ 2 (lượt trả lời) mô phỏng bên kia đã ghi thắng."""

    def __init__(self, queue: InMemoryTaskQueue, *, job_ttl: timedelta) -> None:
        super().__init__(queue, job_ttl=job_ttl)
        self.inject_race_on_interviewing_update = False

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
        if self.inject_race_on_interviewing_update and state is not None:
            self.inject_race_on_interviewing_update = False
            # Giả lập request song song đã ghi trước, rồi raise conflict cho bên này.
            await super().update(
                session_id,
                expected_version=expected_version,
                now=now,
                expires_at=expires_at,
                status=status,
                plan=plan,
                state=state,
                failure_code=failure_code,
                job=job,
            )
            raise SessionConflictError(
                "Phiên vừa được cập nhật đồng thời.", code="concurrent_update"
            )
        return await super().update(
            session_id,
            expected_version=expected_version,
            now=now,
            expires_at=expires_at,
            status=status,
            plan=plan,
            state=state,
            failure_code=failure_code,
            job=job,
        )


def _make_settings(**overrides: Any) -> Settings:
    """Tạo Settings test cho luồng trả lời."""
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


def _decision(action: str, *, question: str = "", probe_type: str | None = None) -> Any:
    """Tạo InterviewerDecision giả gọn cho FakeLLM."""
    return InterviewerDecision(
        answer_assessment="Ứng viên trả lời rõ ràng.",
        topic_status="solid",
        jd_requirements_answered=[],
        action=action,  # type: ignore[arg-type]
        probe_type=probe_type,  # type: ignore[arg-type]
        question=question,
    )


def _sample_cv_extraction() -> CvExtraction:
    """Kết quả trích CV giả hợp lệ để tạo phiên qua HTTP."""
    return CvExtraction(
        projects=["Hệ thống phân loại đánh giá sản phẩm bằng PyTorch và RAG."],
        skills=["PyTorch", "RAG"],
    )


def _default_llm() -> FakeLLM:
    """FakeLLM sẵn CvExtraction, 3 quyết định và 3 câu hỏi ép phòng hờ đổi giai đoạn."""
    return FakeLLM(
        structured_responses={
            CvExtraction: [_sample_cv_extraction() for _ in range(5)],
            InterviewerDecision: [
                _decision("end_stage"),
                _decision(
                    "probe",
                    question="Vì sao bạn chọn kiến trúc đó?",
                    probe_type="fundamental_drill_down",
                ),
                _decision("end_stage"),
            ],
            ForcedQuestion: [
                ForcedQuestion(
                    question="Could you walk me through the data pipeline in your project?"
                ),
                ForcedQuestion(question="Bạn xử lý mất cân bằng dữ liệu như thế nào?"),
                ForcedQuestion(question="Bạn thiết kế bước kiểm thử thế nào?"),
            ],
        }
    )


def _build_api(
    *,
    llm: FakeLLM | None = None,
    stt: FakeSpeechToText | None = None,
    with_stt: bool = True,
    store: InMemorySessionStore | None = None,
    queue: InMemoryTaskQueue | None = None,
    settings: Settings | None = None,
) -> tuple[
    Any,
    InMemorySessionStore,
    InMemoryTaskQueue,
    FakeLLM,
    FakeSpeechToText | None,
    _FakeClock,
    Settings,
]:
    """Dựng app FastAPI cho test /answers."""
    cfg = settings or _make_settings()
    clk = _FakeClock()
    q = queue or InMemoryTaskQueue(max_attempts=cfg.worker_max_attempts)
    s = store or InMemorySessionStore(q, job_ttl=DEFAULT_TTL)
    fake_llm = llm or _default_llm()
    fake_stt = (
        stt
        if stt is not None
        else (
            FakeSpeechToText(["Em tách train test trước. Email: stt.canary@example.com"])
            if with_stt
            else None
        )
    )
    interviewer = Interviewer(fake_llm, limits=FlowLimits.from_settings(cfg), settings=cfg)
    deps = ApiDeps(
        settings=cfg,
        sessions=s,
        llm=fake_llm,
        stt=fake_stt,
        interviewer=interviewer,
        clock=clk,
    )
    return create_app(deps), s, q, fake_llm, fake_stt, clk, cfg


def _start_interview(
    client: TestClient,
    store: InMemorySessionStore,
    queue: InMemoryTaskQueue,
    clk: _FakeClock,
    *,
    plan: PublicInterviewPlan | None = None,
) -> tuple[str, str, PublicInterviewPlan]:
    """Tạo phiên, chuyển ready bằng plan giả, xóa job plan cũ và gọi /start."""
    used_plan = plan or make_public_plan()
    res = client.post(
        "/api/v1/sessions",
        data={
            "jd": _VALID_JD,
            "technical_language": "vi",
            "consent": "true",
        },
        files={"cv": ("cv.tex", _VALID_CV_TEX, "text/plain")},
        headers={"Origin": ALLOWED_ORIGIN},
    )
    assert res.status_code == 202
    sid = str(res.json()["session_id"])

    async def _prep() -> None:
        rec = await store.get(sid, now=clk())
        assert rec is not None
        await store.update(
            sid,
            expected_version=rec.version,
            now=clk(),
            expires_at=clk() + DEFAULT_TTL,
            status="ready",
            plan=used_plan,
        )
        claimed = await queue.claim(worker_id="w1", now=clk())
        if claimed is not None:
            await queue.complete(claimed.job_id)

    asyncio.run(_prep())
    started = client.post(f"/api/v1/sessions/{sid}/start", headers={"Origin": ALLOWED_ORIGIN})
    assert started.status_code == 200
    turn_id = str(started.json()["turn_id"])
    return sid, turn_id, used_plan


def test_answer_text_redacts_pii_updates_state_and_increments_version() -> None:
    """Trả lời text hợp lệ trả 200, ẩn PII trong transcript, thêm lượt mới và tăng version."""
    app, store, queue, _, _, clk, _ = _build_api()
    canary_email = "ans.canary@example.com"

    with TestClient(app) as client:
        sid, turn_id, _ = _start_interview(client, store, queue, clk)
        before = asyncio.run(store.get(sid, now=clk()))
        assert before is not None

        clk.advance(seconds=3)
        res = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_id, "text": f"I built a RAG pipeline, contact {canary_email}."},
            headers={"Origin": ALLOWED_ORIGIN},
        )

    assert res.status_code == 200
    body = res.json()
    assert canary_email not in body["transcript"]
    assert "[EMAIL]" in body["transcript"]
    assert body["status"] == "interviewing"
    assert body["next"] is not None
    assert body["next"]["turn_id"] != turn_id

    after = asyncio.run(store.get(sid, now=clk()))
    assert after is not None
    assert after.version == before.version + 1
    assert after.state is not None
    assert len(after.state.turns) == 2


def test_answer_idempotent_replay_does_not_call_llm() -> None:
    """Gửi lại cùng turn_id đã trả lời trả y hệt response cũ và không gọi thêm FakeLLM."""
    app, store, queue, llm, _, clk, _ = _build_api()

    with TestClient(app) as client:
        sid, turn_id, _ = _start_interview(client, store, queue, clk)
        clk.advance(seconds=3)
        r1 = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={
                "turn_id": turn_id,
                "text": "My project classifies product reviews with PyTorch.",
            },
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r1.status_code == 200
        calls_after_first = len(llm.calls)

        clk.advance(seconds=3)
        r2 = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_id, "text": "Different replay body should be ignored."},
            headers={"Origin": ALLOWED_ORIGIN},
        )

    assert r2.status_code == 200
    assert r2.json() == r1.json()
    assert len(llm.calls) == calls_after_first


def test_answer_mismatch_turn_id_and_non_interviewing_return_409() -> None:
    """turn_id lạ trả 409 turn_mismatch; phiên ở trạng thái scoring trả 409."""
    app, store, queue, _, _, clk, _ = _build_api()

    with TestClient(app) as client:
        sid, _, _ = _start_interview(client, store, queue, clk)
        clk.advance(seconds=3)
        r_mismatch = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": "unknown_turn_99", "text": "Answer text"},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r_mismatch.status_code == 409
        assert r_mismatch.json()["error"]["code"] == "turn_mismatch"

        fin = client.post(f"/api/v1/sessions/{sid}/finish", headers={"Origin": ALLOWED_ORIGIN})
        assert fin.status_code == 202

        r_scoring = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": "unknown_turn_99", "text": "Answer text"},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r_scoring.status_code == 409


def test_answer_min_interval_returns_429_while_idempotent_replay_returns_200() -> None:
    """Gửi lượt mới quá nhanh (< 2s) trả 429; replay turn_id cũ trong khoảng đó vẫn 200."""
    app, store, queue, _, _, clk, _ = _build_api()

    with TestClient(app) as client:
        sid, turn_1, _ = _start_interview(client, store, queue, clk)
        clk.advance(seconds=3)
        r1 = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_1, "text": "First valid answer on intro project."},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r1.status_code == 200
        turn_2 = str(r1.json()["next"]["turn_id"])

        # Mới trôi 1 giây (< 2 giây): lượt mới bị chặn 429, nhưng gửi lại turn_1 vẫn 200.
        clk.advance(seconds=1)
        r_too_fast = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_2, "text": "Too fast answer."},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r_too_fast.status_code == 429

        r_replay = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_1, "text": "Replay turn 1"},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r_replay.status_code == 200
        assert r_replay.json() == r1.json()

        clk.advance(seconds=2)
        r2_ok = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_2, "text": "Now interval has passed."},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r2_ok.status_code == 200


def test_answer_audio_passes_stage_language_and_trimmed_glossary_in_ram(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audio gửi qua RAM cho FakeSTT với đúng ngôn ngữ giai đoạn, glossary đã cắt và ẩn PII."""

    def _forbid_temp(*args: object, **kwargs: object) -> object:
        raise AssertionError("Không được ghi file tạm khi xử lý audio.")

    monkeypatch.setattr(tempfile, "SpooledTemporaryFile", _forbid_temp)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", _forbid_temp)
    monkeypatch.setattr(tempfile, "TemporaryFile", _forbid_temp)

    canary_email = "voice.canary@example.com"
    fake_stt = FakeSpeechToText([f"I built a RAG system with PyTorch, mail {canary_email}."])
    cfg = _make_settings(stt_prompt_max_tokens=16)
    app, store, queue, _, _, clk, _ = _build_api(stt=fake_stt, settings=cfg)

    base_plan = make_public_plan()
    long_glossary = [f"TechTerm{i:02d}" for i in range(25)]
    plan = base_plan.model_copy(update={"glossary": long_glossary})
    wav_bytes = make_wav_bytes(duration_s=2.0)

    with TestClient(app) as client:
        sid, turn_id, used_plan = _start_interview(client, store, queue, clk, plan=plan)
        clk.advance(seconds=3)
        res = client.post(
            f"/api/v1/sessions/{sid}/answers",
            content=wav_bytes,
            headers={
                "Origin": ALLOWED_ORIGIN,
                "Content-Type": "audio/wav",
                "X-Turn-Id": turn_id,
            },
        )

    assert res.status_code == 200
    body = res.json()
    assert canary_email not in body["transcript"]
    assert "[EMAIL]" in body["transcript"]

    assert len(fake_stt.calls) == 1
    stt_call = fake_stt.calls[0]
    # Giai đoạn 1 luôn dùng tiếng Anh dù technical_language='vi'.
    assert stt_call.language == "en"
    expected_prompt = trim_glossary(
        ", ".join(used_plan.glossary), max_tokens=cfg.stt_prompt_max_tokens
    )
    assert stt_call.prompt == expected_prompt
    assert stt_call.audio_len == len(wav_bytes)


def test_answer_audio_without_stt_returns_503() -> None:
    """Gửi audio khi stt=None phải trả 503 mã stt_unconfigured."""
    app, store, queue, _, _, clk, _ = _build_api(with_stt=False)
    wav_bytes = make_wav_bytes(duration_s=2.0)

    with TestClient(app) as client:
        sid, turn_id, _ = _start_interview(client, store, queue, clk)
        clk.advance(seconds=3)
        res = client.post(
            f"/api/v1/sessions/{sid}/answers",
            content=wav_bytes,
            headers={
                "Origin": ALLOWED_ORIGIN,
                "Content-Type": "audio/wav",
                "X-Turn-Id": turn_id,
            },
        )

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "stt_unconfigured"


def test_answer_llm_provider_error_returns_503_and_keeps_state_unchanged() -> None:
    """Lỗi ExternalProviderError từ LLM trả 503 và giữ nguyên version cùng lượt đang chờ."""
    failing_llm = FakeLLM(
        structured_responses={
            CvExtraction: [_sample_cv_extraction()],
            InterviewerDecision: [ExternalProviderError("upstream prompt canary error")],
        }
    )
    app, store, queue, _, _, clk, _ = _build_api(llm=failing_llm)

    with TestClient(app) as client:
        sid, turn_id, _ = _start_interview(client, store, queue, clk)
        before = asyncio.run(store.get(sid, now=clk()))
        assert before is not None

        clk.advance(seconds=3)
        res = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_id, "text": "Valid answer text when provider fails."},
            headers={"Origin": ALLOWED_ORIGIN},
        )

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "provider_unavailable"
    assert "canary" not in res.text

    after = asyncio.run(store.get(sid, now=clk()))
    assert after is not None
    assert after.version == before.version
    assert after.state == before.state
    assert after.state is not None
    assert after.state.turns[-1].turn_id == turn_id
    assert after.state.turns[-1].answer_raw is None


def test_answer_ending_interview_moves_to_scoring_and_enqueues_score() -> None:
    """Khi lượt trả lời dẫn tới kết thúc (vượt time_limit), API chuyển scoring và thêm job score."""
    app, store, queue, _, _, clk, cfg = _build_api(
        settings=_make_settings(interview_time_limit_minutes=30)
    )
    assert cfg.interview_time_limit_minutes == 30

    with TestClient(app) as client:
        sid, turn_id, _ = _start_interview(client, store, queue, clk)
        # Vượt time_limit (30p + 10s) nhưng vẫn dưới grace để endpoint /answers xử lý bình thường.
        clk.advance(minutes=cfg.interview_time_limit_minutes, seconds=10)
        res = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_id, "text": "Final answer after time limit."},
            headers={"Origin": ALLOWED_ORIGIN},
        )

    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "scoring"
    assert body["next"] is None

    score_job = asyncio.run(queue.claim(worker_id="w1", now=clk()))
    assert score_job is not None
    assert score_job.kind == "score"
    assert score_job.session_id == sid


def test_answer_concurrent_update_returns_409_and_retry_succeeds_idempotently() -> None:
    """Đua ghi cùng turn_id: bên thua nhận 409 concurrent_update, gọi lại nhận 200 idempotent."""
    cfg = _make_settings()
    queue = InMemoryTaskQueue(max_attempts=cfg.worker_max_attempts)
    race_store = _RaceFirstUpdateStore(queue, job_ttl=DEFAULT_TTL)
    app, _, _, llm, _, clk, _ = _build_api(store=race_store, queue=queue, settings=cfg)

    with TestClient(app) as client:
        sid, turn_id, _ = _start_interview(client, race_store, queue, clk)
        race_store.inject_race_on_interviewing_update = True

        clk.advance(seconds=3)
        r_conflict = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_id, "text": "Concurrent request answer."},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r_conflict.status_code == 409
        assert r_conflict.json()["error"]["code"] == "concurrent_update"
        calls_before_retry = len(llm.calls)

        clk.advance(seconds=3)
        r_retry = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_id, "text": "Concurrent request answer."},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r_retry.status_code == 200
        assert len(llm.calls) == calls_before_retry


def test_answer_deeply_nested_json_returns_422_not_500() -> None:
    """Body JSON lồng sâu (100000 cấp '[') trả 422 validation_error, không 500 hay ghi state."""
    app, store, queue, llm, _, clk, _ = _build_api()
    deep_body = (b"[" * 100_000) + (b"]" * 100_000)

    with TestClient(app, raise_server_exceptions=False) as client:
        sid, _, _ = _start_interview(client, store, queue, clk)
        before = asyncio.run(store.get(sid, now=clk()))
        assert before is not None
        calls_before = len(llm.calls)

        clk.advance(seconds=3)
        res_deep = client.post(
            f"/api/v1/sessions/{sid}/answers",
            content=deep_body,
            headers={"Origin": ALLOWED_ORIGIN, "Content-Type": "application/json"},
        )
        assert res_deep.status_code == 422
        assert res_deep.json()["error"]["code"] == "validation_error"

        clk.advance(seconds=3)
        res_broken = client.post(
            f"/api/v1/sessions/{sid}/answers",
            content=b"{broken-json",
            headers={"Origin": ALLOWED_ORIGIN, "Content-Type": "application/json"},
        )
        assert res_broken.status_code == 422
        assert res_broken.json()["error"]["code"] == "validation_error"

    after = asyncio.run(store.get(sid, now=clk()))
    assert after is not None
    assert after.version == before.version
    assert after.state == before.state
    assert len(llm.calls) == calls_before


@pytest.mark.parametrize(
    ("label", "payload"),
    [
        ("webm_spoofed_wav", b"\x1a\x45\xdf\xa3" + (b"\x00" * 4096)),
        ("random_bytes_spoofed_wav", b"SPOOFED_RANDOM_BYTES_" * 120),
        ("stereo_wav", make_wav_bytes(duration_s=2.0, channels=2)),
        ("non_pcm_wav", make_wav_bytes(duration_s=2.0, audio_format=3)),
        ("too_short_wav", make_wav_bytes(duration_s=0.4)),
        ("too_long_wav", make_wav_bytes(duration_s=160.0, sample_rate=8_000)),
    ],
)
def test_answer_audio_rejects_invalid_and_non_wav_even_with_wav_content_type(
    label: str,
    payload: bytes,
) -> None:
    """Audio sai định dạng/thời lượng kể cả ghi Content-Type audio/wav bị chặn và không gọi STT."""
    _ = label
    fake_stt = FakeSpeechToText(["Không được phép gọi STT."])
    app, store, queue, llm, _, clk, _ = _build_api(stt=fake_stt)

    with TestClient(app) as client:
        sid, turn_id, _ = _start_interview(client, store, queue, clk)
        calls_before = len(llm.calls)
        clk.advance(seconds=3)
        res = client.post(
            f"/api/v1/sessions/{sid}/answers",
            content=payload,
            headers={
                "Origin": ALLOWED_ORIGIN,
                "Content-Type": "audio/wav",
                "X-Turn-Id": turn_id,
            },
        )

    assert res.status_code in (400, 415)
    assert res.json()["error"]["code"] != ""
    assert len(fake_stt.calls) == 0
    assert len(llm.calls) == calls_before


def test_answer_attempts_limit_returns_429_and_counts_errors_including_400() -> None:
    """Vượt max_answer_attempts_per_session trả 429 không gọi STT/LLM; lỗi 400 vẫn tăng đếm."""
    cfg = _make_settings(max_answer_attempts_per_session=3, answer_min_interval_seconds=0)
    fake_stt = FakeSpeechToText(["Không được phép gọi STT khi vượt trần."])
    app, store, queue, llm, _, clk, _ = _build_api(stt=fake_stt, settings=cfg)

    with TestClient(app) as client:
        sid, turn_1, _ = _start_interview(client, store, queue, clk)
        calls_before = len(llm.calls)

        # Lần 1: text quá dài -> 400 (vẫn tăng bộ đếm = 1).
        r1 = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_1, "text": "a" * 4050},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r1.status_code == 400
        assert len(llm.calls) == calls_before

        # Lần 2: WebM giả mạo audio/wav -> 400/415 (vẫn tăng bộ đếm = 2, không gọi STT).
        r2 = client.post(
            f"/api/v1/sessions/{sid}/answers",
            content=b"\x1a\x45\xdf\xa3" + (b"\x00" * 4096),
            headers={
                "Origin": ALLOWED_ORIGIN,
                "Content-Type": "audio/wav",
                "X-Turn-Id": turn_1,
            },
        )
        assert r2.status_code in (400, 415)
        assert len(fake_stt.calls) == 0
        assert len(llm.calls) == calls_before

        # Lần 3: text hợp lệ -> 200 (chạm trần = 3).
        r3 = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_1, "text": "Em tách tập dữ liệu trước khi chuẩn hóa."},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r3.status_code == 200
        turn_2 = str(r3.json()["next"]["turn_id"])
        calls_at_limit = len(llm.calls)

        # Lần 4 (text) và lần 5 (WAV hợp lệ): vượt trần -> 429, không gọi LLM hay STT.
        r4 = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_2, "text": "Câu trả lời vượt trần số lượt."},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r4.status_code == 429
        assert r4.json()["error"]["code"] != ""

        r5 = client.post(
            f"/api/v1/sessions/{sid}/answers",
            content=make_wav_bytes(duration_s=2.0),
            headers={
                "Origin": ALLOWED_ORIGIN,
                "Content-Type": "audio/wav",
                "X-Turn-Id": turn_2,
            },
        )
        assert r5.status_code == 429
        assert r5.json()["error"]["code"] != ""

    assert len(llm.calls) == calls_at_limit
    assert len(fake_stt.calls) == 0


def test_stt_seconds_budget_rejects_audio_but_allows_text() -> None:
    """Vượt stt_seconds_budget_per_session chặn audio trước STT nhưng vẫn cho trả lời text."""
    cfg = _make_settings(
        stt_seconds_budget_per_session=5.0,
        answer_min_interval_seconds=0,
        max_answer_attempts_per_session=20,
    )
    fake_stt = FakeSpeechToText(["First voice answer.", "Second voice answer."])
    app, store, queue, _, _, clk, _ = _build_api(stt=fake_stt, settings=cfg)

    with TestClient(app) as client:
        sid, turn_1, _ = _start_interview(client, store, queue, clk)

        r1 = client.post(
            f"/api/v1/sessions/{sid}/answers",
            content=make_wav_bytes(duration_s=3.0),
            headers={
                "Origin": ALLOWED_ORIGIN,
                "Content-Type": "audio/wav",
                "X-Turn-Id": turn_1,
            },
        )
        assert r1.status_code == 200
        assert len(fake_stt.calls) == 1
        turn_2 = str(r1.json()["next"]["turn_id"])

        # Lượt 2 gửi thêm WAV 3.0s (tổng 6.0s > 5.0s) -> từ chối audio, không gọi STT.
        r2_audio = client.post(
            f"/api/v1/sessions/{sid}/answers",
            content=make_wav_bytes(duration_s=3.0),
            headers={
                "Origin": ALLOWED_ORIGIN,
                "Content-Type": "audio/wav",
                "X-Turn-Id": turn_2,
            },
        )
        assert r2_audio.status_code in (400, 429)
        assert r2_audio.json()["error"]["code"] != ""
        assert len(fake_stt.calls) == 1

        # Chuyển sang gõ text ở chính lượt đó vẫn thành công.
        r2_text = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={"turn_id": turn_2, "text": "Em chuyển sang trả lời bằng văn bản."},
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r2_text.status_code == 200
        assert len(fake_stt.calls) == 1


def test_answer_preserves_plan_skills_and_glossary_during_pii_redaction() -> None:
    """Tên skill/glossary của plan không bị redact_answer ẩn nhầm khi trả lời text và audio."""
    cfg = _make_settings(answer_min_interval_seconds=0)
    # Xác nhận bộ ẩn PII mặc định sẽ ẩn nhầm hai tên giả này nếu không có protected_terms.
    assert "[NAME]" in redact_answer("Em dùng Tran Graph và Bui Core.", settings=cfg)

    base_plan = make_public_plan()
    stage_plan = base_plan.stage_plan.model_copy(update={"skills": ["PyTorch", "Tran Graph"]})
    plan = base_plan.model_copy(
        update={"stage_plan": stage_plan, "glossary": ["PyTorch", "Bui Core"]}
    )
    fake_stt = FakeSpeechToText(
        ["Em triển khai bằng Tran Graph và Bui Core, mail voice.leak@example.com."]
    )
    app, store, queue, _, _, clk, _ = _build_api(stt=fake_stt, settings=cfg)

    with TestClient(app) as client:
        sid, turn_1, _ = _start_interview(client, store, queue, clk, plan=plan)

        r1 = client.post(
            f"/api/v1/sessions/{sid}/answers",
            json={
                "turn_id": turn_1,
                "text": "Em dùng Tran Graph và Bui Core, liên hệ leak.canary@example.com.",
            },
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert r1.status_code == 200
        body1 = r1.json()
        assert "Tran Graph" in body1["transcript"]
        assert "Bui Core" in body1["transcript"]
        assert "leak.canary@example.com" not in body1["transcript"]
        assert "[EMAIL]" in body1["transcript"]
        turn_2 = str(body1["next"]["turn_id"])

        r2 = client.post(
            f"/api/v1/sessions/{sid}/answers",
            content=make_wav_bytes(duration_s=2.0),
            headers={
                "Origin": ALLOWED_ORIGIN,
                "Content-Type": "audio/wav",
                "X-Turn-Id": turn_2,
            },
        )
        assert r2.status_code == 200
        body2 = r2.json()
        assert "Tran Graph" in body2["transcript"]
        assert "Bui Core" in body2["transcript"]
        assert "voice.leak@example.com" not in body2["transcript"]
        assert "[EMAIL]" in body2["transcript"]
