"""Kiểm thử lớp bảo mật, middleware, xác thực cookie, rate limit và xử lý lỗi của API."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from io import StringIO
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402
from pydantic import SecretStr, ValidationError  # noqa: E402
from tests.test_store_contract import (  # noqa: E402
    BASE_NOW,
    DEFAULT_TTL,
    make_public_plan,
    make_session_id,
    make_session_record,
)

from src.adapters.fake_llm import FakeLLM  # noqa: E402
from src.adapters.memory_stores import InMemorySessionStore, InMemoryTaskQueue  # noqa: E402
from src.agent2_interviewer.interviewer import Interviewer  # noqa: E402
from src.api.deps import ApiDeps  # noqa: E402
from src.api.main import create_app  # noqa: E402
from src.api.security import (  # noqa: E402
    SESSION_COOKIE,
    check_origin,
    client_ip,
    hash_token,
    ip_rate_bucket,
    new_session_credentials,
    parse_session_cookie,
    verify_token,
)
from src.core.config import Settings  # noqa: E402
from src.core.errors import (  # noqa: E402
    ConfigurationError,
    ExternalProviderError,
    OriginForbiddenError,
)
from src.core.logging import configure_logging  # noqa: E402
from src.intake.cv_extractor import CvExtraction  # noqa: E402
from src.interview_flow import FlowLimits  # noqa: E402
from src.ports.session_store import RuntimeConfig  # noqa: E402

ALLOWED_ORIGIN = "http://localhost:8080"
_VALID_JD = (
    "Tuyển thực tập sinh AI/ML nắm vững kiểm soát data leakage, PyTorch và pipeline RAG cơ bản."
)


def _make_tex_cv(extra_body: str = "") -> bytes:
    """Dựng CV LaTeX hợp lệ trong bộ nhớ với nội dung đủ dài."""
    return (
        "\\documentclass{article}\n"
        "\\begin{document}\n"
        "\\section*{Projects}\n"
        "Em xây dựng hệ thống phân loại đánh giá sản phẩm bằng PyTorch và truy xuất tài liệu "
        f"kỹ thuật với RAG, đánh giá trên tập kiểm thử độc lập. {extra_body}\n"
        "\\section*{Skills}\n"
        "PyTorch, RAG, FastAPI\n"
        "\\end{document}\n"
    ).encode()


_VALID_CV_TEX: bytes = _make_tex_cv()


class _FakeClock:
    """Đồng hồ giả điều khiển thời gian bằng tay cho test bảo mật và giới hạn."""

    def __init__(self, current: datetime = BASE_NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: Any) -> datetime:
        """Tăng đồng hồ thêm khoảng thời gian chỉ định và trả về mốc mới."""
        self.current = self.current + timedelta(**kwargs)
        return self.current


def _make_settings(**overrides: Any) -> Settings:
    """Tạo Settings test không đọc .env với các giá trị giả an toàn."""
    params: dict[str, Any] = {
        "_env_file": None,
        "allowed_origins": [ALLOWED_ORIGIN],
        "cookie_secure": False,
        "rate_limit_ip_salt": SecretStr("x" * 16),
        "embedding_provider": "fake",
    }
    params.update(overrides)
    return Settings(**params)


def _build_api(
    *,
    settings: Settings | None = None,
    runtime_config: RuntimeConfig | None = None,
    clock: _FakeClock | None = None,
) -> tuple[Any, InMemorySessionStore, InMemoryTaskQueue, _FakeClock, Settings]:
    """Dựng app FastAPI kèm store/queue giả trong RAM."""
    cfg = settings or _make_settings()
    clk = clock or _FakeClock()
    queue = InMemoryTaskQueue(max_attempts=cfg.worker_max_attempts)
    store = InMemorySessionStore(queue, job_ttl=DEFAULT_TTL, runtime_config=runtime_config)
    llm = FakeLLM(
        structured_responses={
            CvExtraction: [
                CvExtraction(
                    projects=["Hệ thống phân loại đánh giá sản phẩm bằng PyTorch và RAG."],
                    skills=["PyTorch", "RAG"],
                )
            ]
            * 20
        }
    )
    interviewer = Interviewer(llm, limits=FlowLimits.from_settings(cfg), settings=cfg)
    deps = ApiDeps(
        settings=cfg,
        sessions=store,
        llm=llm,
        stt=None,
        interviewer=interviewer,
        clock=clk,
    )
    return create_app(deps), store, queue, clk, cfg


def _create_session_payload(
    *,
    jd: str = _VALID_JD,
    consent: str = "true",
) -> dict[str, str]:
    """Tạo form dữ liệu hợp lệ cho POST /api/v1/sessions."""
    return {
        "jd": jd,
        "technical_language": "vi",
        "consent": consent,
    }


def _create_session_files(
    cv_bytes: bytes = _VALID_CV_TEX,
) -> dict[str, tuple[str, bytes, str]]:
    """Tạo multipart file `cv` hợp lệ cho POST /api/v1/sessions."""
    return {"cv": ("cv.tex", cv_bytes, "text/plain")}


def test_hash_token_and_verify_token() -> None:
    """new_session_credentials, hash_token và verify_token phải khớp chuẩn bảo mật."""
    sid, secret = new_session_credentials()
    assert len(sid) >= 16
    assert len(secret) >= 20

    digest = hash_token(secret)
    assert len(digest) == 64
    assert all(ch in "0123456789abcdef" for ch in digest)
    assert verify_token(secret, digest) is True
    assert verify_token(secret + "wrong", digest) is False
    assert verify_token(secret, "0" * 64) is False


@pytest.mark.parametrize(
    "raw_value",
    [
        None,
        "",
        "nodotvalue",
        ".missing_id",
        "sess_01.",
        "bad id with space.abcdef",
        "invalid!id.abcdef",
    ],
)
def test_parse_session_cookie_rejects_invalid_values(raw_value: str | None) -> None:
    """parse_session_cookie trả None với cookie rỗng, thiếu dấu chấm hoặc id sai mẫu."""
    assert parse_session_cookie(raw_value) is None


def test_parse_session_cookie_splits_on_first_dot() -> None:
    """parse_session_cookie tách đúng tại dấu chấm đầu tiên kể cả khi phần sau có dấu chấm."""
    parsed = parse_session_cookie("sess_valid_01.part1.part2")
    assert parsed == ("sess_valid_01", "part1.part2")


def test_check_origin_allows_listed_and_rejects_others() -> None:
    """check_origin chỉ cho qua origin thuộc danh sách cho phép."""
    check_origin(ALLOWED_ORIGIN, [ALLOWED_ORIGIN])

    for bad_origin in (None, "", "http://evil.example.com", "https://localhost:8080"):
        with pytest.raises(OriginForbiddenError) as exc_info:
            check_origin(bad_origin, [ALLOWED_ORIGIN])
        assert exc_info.value.http_status == 403
        assert exc_info.value.code == "origin_forbidden"


def test_client_ip_from_xff_and_peer() -> None:
    """client_ip chọn phần tử thứ trusted_hops từ phải trong X-Forwarded-For hoặc dùng peer."""
    assert client_ip("1.1.1.1, 2.2.2.2", "9.9.9.9", trusted_hops=1) == "2.2.2.2"
    assert client_ip("1.1.1.1, 2.2.2.2, 3.3.3.3", "9.9.9.9", trusted_hops=2) == "2.2.2.2"
    assert client_ip(None, "9.9.9.9", trusted_hops=1) == "9.9.9.9"
    assert client_ip("1.1.1.1, 2.2.2.2", "9.9.9.9", trusted_hops=0) == "9.9.9.9"


def test_ip_rate_bucket_stable_within_hour_changes_next_hour_and_hides_ip() -> None:
    """ip_rate_bucket ổn định trong 1 giờ, đổi khi sang giờ mới và không chứa IP gốc."""
    salt = SecretStr("x" * 16)
    raw_ip = "203.0.113.42"
    t0 = datetime(2026, 12, 2, 10, 5, 0, tzinfo=UTC)
    t_same_hour = datetime(2026, 12, 2, 10, 59, 59, tzinfo=UTC)
    t_next_hour = datetime(2026, 12, 2, 11, 0, 0, tzinfo=UTC)

    b0 = ip_rate_bucket(raw_ip, salt=salt, now=t0)
    b1 = ip_rate_bucket(raw_ip, salt=salt, now=t_same_hour)
    b2 = ip_rate_bucket(raw_ip, salt=salt, now=t_next_hour)

    assert b0 == b1
    assert b0 != b2
    assert raw_ip not in b0
    assert "203.0.113" not in b0


def test_post_and_delete_require_allowed_origin() -> None:
    """POST và DELETE thiếu Origin hoặc sai Origin phải bị chặn 403 origin_forbidden."""
    app, _, _, _, _ = _build_api()
    with TestClient(app) as client:
        res_no_origin = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(),
            files=_create_session_files(),
        )
        assert res_no_origin.status_code == 403
        assert res_no_origin.json()["error"]["code"] == "origin_forbidden"

        res_bad_origin = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(),
            files=_create_session_files(),
            headers={"Origin": "http://bad.example.com"},
        )
        assert res_bad_origin.status_code == 403
        assert res_bad_origin.json()["error"]["code"] == "origin_forbidden"

        res_delete = client.delete("/api/v1/sessions/sess_01")
        assert res_delete.status_code == 403
        assert res_delete.json()["error"]["code"] == "origin_forbidden"


def test_body_size_limit_content_length_and_streaming() -> None:
    """Body vượt giới hạn (có Content-Length hoặc chunked stream) phải trả 413 payload_too_large."""
    app, _, _, _, cfg = _build_api()
    oversized_bytes = b'{"x":"' + (b"a" * (cfg.request_body_max_bytes + 4096)) + b'"}'

    with TestClient(app) as client:
        res_sized = client.post(
            "/api/v1/sessions/sess_01/start",
            content=oversized_bytes,
            headers={"Origin": ALLOWED_ORIGIN, "Content-Type": "application/json"},
        )
        assert res_sized.status_code == 413
        assert res_sized.json()["error"]["code"] == "payload_too_large"

        def _chunked_body() -> Iterator[bytes]:
            chunk = b"a" * 8192
            for _ in range((cfg.request_body_max_bytes // 8192) + 2):
                yield chunk

        res_stream = client.post(
            "/api/v1/sessions/sess_01/start",
            content=_chunked_body(),
            headers={"Origin": ALLOWED_ORIGIN, "Content-Type": "application/json"},
        )
        assert res_stream.status_code == 413
        assert res_stream.json()["error"]["code"] == "payload_too_large"


def test_security_headers_present_on_healthz_and_errors() -> None:
    """Mọi response (cả /healthz và lỗi) đều có đủ header bảo mật bắt buộc."""
    app, _, _, _, _ = _build_api()
    with TestClient(app) as client:
        ok_res = client.get("/healthz")
        assert ok_res.status_code == 200
        assert ok_res.json() == {"status": "ok"}

        err_401 = client.get("/api/v1/sessions/sess_missing")
        assert err_401.status_code == 401

        err_403 = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(),
            files=_create_session_files(),
        )
        assert err_403.status_code == 403

        for resp in (ok_res, err_401, err_403):
            assert resp.headers.get("cache-control") == "no-store"
            assert resp.headers.get("x-content-type-options") == "nosniff"
            assert resp.headers.get("referrer-policy") == "no-referrer"


def test_unauthorized_session_returns_uniform_401_body() -> None:
    """Thiếu cookie, cookie sai, lệch session_id, phiên lạ hoặc hết hạn trả cùng body 401."""
    from src.ports.task_queue import JobRequest

    app, store, _, clk, _ = _build_api()
    valid_sid = make_session_id("auth")
    expired_sid = make_session_id("expired")
    secret_ok = "a" * 32

    async def _seed_sessions() -> None:
        rec_valid = make_session_record(
            valid_sid, status="ready", plan=make_public_plan(), now=clk()
        )
        rec_valid = rec_valid.model_copy(update={"token_hash": hash_token(secret_ok)})
        await store.create(rec_valid, job=JobRequest(kind="plan", session_id=valid_sid))

        rec_exp = make_session_record(
            expired_sid,
            status="ready",
            plan=make_public_plan(),
            now=clk() - timedelta(hours=2),
            expires_at=clk() - timedelta(minutes=1),
        )
        rec_exp = rec_exp.model_copy(update={"token_hash": hash_token(secret_ok)})
        await store.create(rec_exp, job=JobRequest(kind="plan", session_id=expired_sid))

    asyncio.run(_seed_sessions())

    with TestClient(app) as client:
        r_missing = client.get(f"/api/v1/sessions/{valid_sid}")
        r_bad_secret = client.get(
            f"/api/v1/sessions/{valid_sid}",
            cookies={SESSION_COOKIE: f"{valid_sid}.{'b' * 32}"},
        )
        r_mismatch_path = client.get(
            f"/api/v1/sessions/{make_session_id('other')}",
            cookies={SESSION_COOKIE: f"{valid_sid}.{secret_ok}"},
        )
        r_unknown = client.get(
            f"/api/v1/sessions/{make_session_id('missing')}",
            cookies={SESSION_COOKIE: f"missing_id.{secret_ok}"},
        )
        r_expired = client.get(
            f"/api/v1/sessions/{expired_sid}",
            cookies={SESSION_COOKIE: f"{expired_sid}.{secret_ok}"},
        )

    responses = (r_missing, r_bad_secret, r_mismatch_path, r_unknown, r_expired)
    bodies = [resp.json() for resp in responses]
    for resp in responses:
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "session_unauthorized"
    assert all(body == bodies[0] for body in bodies[1:])


def test_session_cookie_flags_respect_cookie_secure() -> None:
    """Cookie đặt ra phải có HttpOnly, SameSite=Strict, Path=/api và cờ Secure khớp cấu hình."""
    app_dev, _, _, _, cfg_dev = _build_api(settings=_make_settings(cookie_secure=False))
    with TestClient(app_dev) as client:
        res_dev = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(),
            files=_create_session_files(),
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert res_dev.status_code == 202
        cookie_hdr = res_dev.headers.get("set-cookie", "")
        assert f"{SESSION_COOKIE}=" in cookie_hdr
        assert "HttpOnly" in cookie_hdr
        assert "SameSite=strict" in cookie_hdr or "SameSite=Strict" in cookie_hdr
        assert "Path=/api" in cookie_hdr
        assert f"Max-Age={cfg_dev.session_ttl_hours * 3600}" in cookie_hdr
        assert "; Secure" not in cookie_hdr

    app_prod, _, _, _, _ = _build_api(settings=_make_settings(cookie_secure=True))
    with TestClient(app_prod) as client:
        res_prod = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(),
            files=_create_session_files(),
            headers={"Origin": ALLOWED_ORIGIN},
        )
        assert res_prod.status_code == 202
        cookie_hdr_prod = res_prod.headers.get("set-cookie", "")
        assert "; Secure" in cookie_hdr_prod


def test_request_validation_error_422_strips_input_canary() -> None:
    """Lỗi 422 của FastAPI chỉ trả vị trí và loại lỗi, không phản chiếu giá trị canary đã gửi."""
    app, store, _, clk, _ = _build_api()
    sid = make_session_id("val422")
    secret_ok = "a" * 32
    from src.ports.task_queue import JobRequest  # noqa: E402

    async def _seed() -> None:
        rec = make_session_record(sid, status="done", plan=make_public_plan(), now=clk())
        rec = rec.model_copy(update={"token_hash": hash_token(secret_ok)})
        await store.create(rec, job=JobRequest(kind="score", session_id=sid))

    asyncio.run(_seed())
    canary = "CANARY_INVALID_INPUT_422"

    with TestClient(app) as client:
        res = client.post(
            f"/api/v1/sessions/{sid}/feedback",
            json={"rating": canary, "comment": "bad"},
            headers={"Origin": ALLOWED_ORIGIN},
            cookies={SESSION_COOKIE: f"{sid}.{secret_ok}"},
        )
    assert res.status_code == 422
    assert canary not in res.text


def test_provider_error_maps_to_503_and_unhandled_to_500_without_leaking() -> None:
    """ExternalProviderError trả 503 và Exception bất ngờ trả 500, không lộ thông điệp nội bộ."""
    app, _, _, _, _ = _build_api()

    @app.get("/_test/provider-error")
    async def _raise_provider() -> dict[str, str]:
        raise ExternalProviderError("prompt canary upstream error")

    @app.get("/_test/unhandled-error")
    async def _raise_unhandled() -> dict[str, str]:
        raise RuntimeError("boom canary internal detail")

    with TestClient(app, raise_server_exceptions=False) as client:
        r_prov = client.get("/_test/provider-error")
        assert r_prov.status_code == 503
        assert r_prov.json()["error"]["code"] == "provider_unavailable"
        assert "canary" not in r_prov.text

        r_500 = client.get("/_test/unhandled-error")
        assert r_500.status_code == 500
        assert r_500.json()["error"]["code"] == "internal_error"
        assert "canary" not in r_500.text


def test_startup_rejects_sealed_database_url_and_bot_check_enabled() -> None:
    """api từ chối khởi động bằng ConfigurationError nếu có sealed_database_url hoặc bật bot."""
    with pytest.raises(ConfigurationError):
        app_bot, _, _, _, _ = _build_api(settings=_make_settings(bot_check_enabled=True))
        with TestClient(app_bot):
            pass

    with pytest.raises(ConfigurationError):
        app_sealed, _, _, _, _ = _build_api(
            settings=_make_settings(sealed_database_url=SecretStr("x" * 16))
        )
        with TestClient(app_sealed):
            pass


def test_docs_disabled_and_settings_validated_in_production() -> None:
    """/docs và /openapi.json trả 404 khi production; Settings bắt buộc các cờ bảo mật."""
    prod_settings = _make_settings(
        app_env="production",
        cookie_secure=True,
        rate_limit_ip_salt=SecretStr("x" * 16),
        allowed_origins=["https://app.example.com"],
        embedding_provider="fastembed",
    )
    app, _, _, _, _ = _build_api(settings=prod_settings)
    with TestClient(app) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404

    with pytest.raises(ValidationError):
        _make_settings(
            app_env="production",
            cookie_secure=False,
            rate_limit_ip_salt=SecretStr("x" * 16),
            allowed_origins=["https://app.example.com"],
            embedding_provider="fastembed",
        )
    with pytest.raises(ValidationError):
        _make_settings(
            app_env="production",
            cookie_secure=True,
            rate_limit_ip_salt=None,
            allowed_origins=["https://app.example.com"],
            embedding_provider="fastembed",
        )
    with pytest.raises(ValidationError):
        _make_settings(
            app_env="production",
            cookie_secure=True,
            rate_limit_ip_salt=SecretStr("x" * 16),
            allowed_origins=[],
            embedding_provider="fastembed",
        )


def test_rate_limit_circuit_breaker_and_waiting_room() -> None:
    """Rate limit 3/giờ/IP trả 429, cầu dao trả 503 service_unavailable, đầy phòng trả 503."""
    app, _, _, clk, _ = _build_api(
        settings=_make_settings(sessions_per_ip_per_hour=3),
        runtime_config=RuntimeConfig(
            accept_new_sessions=True, max_active_sessions=10, llm_fallback_enabled=False
        ),
    )
    headers = {"Origin": ALLOWED_ORIGIN, "X-Forwarded-For": "198.51.100.10"}
    with TestClient(app) as client:
        for _ in range(3):
            ok_res = client.post(
                "/api/v1/sessions",
                data=_create_session_payload(),
                files=_create_session_files(),
                headers=headers,
            )
            assert ok_res.status_code == 202

        limited = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(),
            files=_create_session_files(),
            headers=headers,
        )
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limit_exceeded"

        clk.advance(hours=1, minutes=1)
        next_hour = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(),
            files=_create_session_files(),
            headers=headers,
        )
        assert next_hour.status_code == 202

    app_closed, _, _, _, _ = _build_api(
        runtime_config=RuntimeConfig(
            accept_new_sessions=False, max_active_sessions=10, llm_fallback_enabled=False
        )
    )
    with TestClient(app_closed) as client:
        closed_res = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(),
            files=_create_session_files(),
            headers=headers,
        )
        assert closed_res.status_code == 503
        assert closed_res.json()["error"]["code"] == "service_unavailable"

    app_full, _, _, _, _ = _build_api(
        runtime_config=RuntimeConfig(
            accept_new_sessions=True, max_active_sessions=1, llm_fallback_enabled=False
        )
    )
    with TestClient(app_full) as client:
        first = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(),
            files=_create_session_files(),
            headers=headers,
        )
        assert first.status_code == 202
        full = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(),
            files=_create_session_files(),
            headers={"Origin": ALLOWED_ORIGIN, "X-Forwarded-For": "198.51.100.20"},
        )
        assert full.status_code == 503
        assert full.json()["error"]["code"] == "waiting_room_full"
        assert full.headers.get("retry-after") is not None


def test_api_logs_exclude_candidate_content_and_ip() -> None:
    """Log JSON của API chỉ chứa metadata kỹ thuật, không chứa JD, CV, câu trả lời hay IP."""
    stream = StringIO()
    configure_logging(level="INFO", stream=stream)
    app, store, _, clk, _ = _build_api()

    jd_canary = "JD_CANARY_LOG_LEAK_CHECK " + _VALID_JD
    cv_canary_bytes = _make_tex_cv("CV_CANARY_LOG_LEAK_CHECK")
    ip_canary = "198.51.100.88"

    with TestClient(app) as client:
        created = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(jd=jd_canary),
            files=_create_session_files(cv_canary_bytes),
            headers={"Origin": ALLOWED_ORIGIN, "X-Forwarded-For": ip_canary},
        )
        assert created.status_code == 202
        sid = created.json()["session_id"]

        async def _ready() -> None:
            rec = await store.get(sid, now=clk())
            assert rec is not None
            await store.update(
                sid,
                expected_version=rec.version,
                now=clk(),
                expires_at=clk() + DEFAULT_TTL,
                status="ready",
                plan=make_public_plan(),
            )

        asyncio.run(_ready())
        started = client.post(
            f"/api/v1/sessions/{sid}/start",
            headers={"Origin": ALLOWED_ORIGIN, "X-Forwarded-For": ip_canary},
        )
        assert started.status_code == 200

    logs = stream.getvalue()
    assert logs.strip() != ""
    assert "JD_CANARY_LOG_LEAK_CHECK" not in logs
    assert "CV_CANARY_LOG_LEAK_CHECK" not in logs
    assert ip_canary not in logs


def test_default_trusted_proxy_hops_ignores_spoofed_xff_for_rate_limit() -> None:
    """Cấu hình mặc định (trusted_proxy_hops=0) bỏ qua X-Forwarded-For giả khi đếm rate limit."""
    assert Settings(_env_file=None).trusted_proxy_hops == 0

    app, _, _, _, _ = _build_api(
        settings=_make_settings(sessions_per_ip_per_hour=2),
        runtime_config=RuntimeConfig(
            accept_new_sessions=True, max_active_sessions=10, llm_fallback_enabled=False
        ),
    )
    spoofed_ips = ("203.0.113.1", "203.0.113.2", "203.0.113.3")
    with TestClient(app) as client:
        for ip in spoofed_ips[:2]:
            res = client.post(
                "/api/v1/sessions",
                data=_create_session_payload(),
                files=_create_session_files(),
                headers={"Origin": ALLOWED_ORIGIN, "X-Forwarded-For": ip},
            )
            assert res.status_code == 202

        blocked = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(),
            files=_create_session_files(),
            headers={"Origin": ALLOWED_ORIGIN, "X-Forwarded-For": spoofed_ips[2]},
        )
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "rate_limit_exceeded"


def test_trusted_proxy_hops_one_uses_xff_for_rate_limit() -> None:
    """Khi trusted_proxy_hops=1, phần tử phải cùng của X-Forwarded-For được dùng để đếm limit."""
    app, _, _, _, _ = _build_api(
        settings=_make_settings(sessions_per_ip_per_hour=2, trusted_proxy_hops=1),
        runtime_config=RuntimeConfig(
            accept_new_sessions=True, max_active_sessions=10, llm_fallback_enabled=False
        ),
    )
    with TestClient(app) as client:
        for ip in ("203.0.113.11", "203.0.113.12", "203.0.113.13"):
            res = client.post(
                "/api/v1/sessions",
                data=_create_session_payload(),
                files=_create_session_files(),
                headers={"Origin": ALLOWED_ORIGIN, "X-Forwarded-For": ip},
            )
            assert res.status_code == 202

        second_for_first_ip = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(),
            files=_create_session_files(),
            headers={"Origin": ALLOWED_ORIGIN, "X-Forwarded-For": "203.0.113.11"},
        )
        assert second_for_first_ip.status_code == 202

        third_for_first_ip = client.post(
            "/api/v1/sessions",
            data=_create_session_payload(),
            files=_create_session_files(),
            headers={
                "Origin": ALLOWED_ORIGIN,
                "X-Forwarded-For": "198.51.100.99, 203.0.113.11",
            },
        )
        assert third_for_first_ip.status_code == 429
        assert third_for_first_ip.json()["error"]["code"] == "rate_limit_exceeded"
