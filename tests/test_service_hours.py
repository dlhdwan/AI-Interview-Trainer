"""Giờ mở cửa: ranh giới trạng thái, cấu hình, chặn API ngoài giờ và dựng kết nối muộn."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

import src.api.main as api_main
from src.adapters.memory_stores import InMemorySessionStore, InMemoryTaskQueue
from src.api.deps import ApiDeps
from src.core.config import Settings
from src.core.errors import ConfigurationError
from src.core.service_hours import VIETNAM_TZ, ServiceHours, ServiceState

HOURS = ServiceHours(open_hour=8, close_hour=24, last_session_minutes=60)


def _vn(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 14, hour, minute, tzinfo=VIETNAM_TZ)


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "byok_enabled": True,
        "byok_encryption_key": SecretStr("unit-test-master-key-0000"),
        "llm_provider": "gemini",
        "agent1_model": "gemini-test-1",
        "agent2_model": "gemini-test-2",
        "allowed_origins": ["http://localhost:8080"],
        "cookie_secure": False,
        "rate_limit_ip_salt": SecretStr("0" * 32),
        "service_open_hour": 8,
        "service_close_hour": 24,
    }
    return Settings(_env_file=None, **(values | overrides))


def _deps(settings: Settings, clock: Callable[[], datetime]) -> ApiDeps:
    store = InMemorySessionStore(InMemoryTaskQueue(max_attempts=3), job_ttl=timedelta(hours=24))
    return ApiDeps(
        settings=settings, sessions=store, llm=None, stt=None, interviewer=None, clock=clock
    )


def _create(client: TestClient) -> Any:
    return client.post(
        "/api/v1/sessions",
        headers={"Origin": "http://localhost:8080"},
        data={"jd": "x" * 60, "consent": "true"},
        files={"cv": ("cv.tex", b"\\documentclass{article}")},
    )


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (_vn(0), "closed"),
        (_vn(7, 59), "closed"),
        (_vn(8), "open"),
        (_vn(22, 59), "open"),
        (_vn(23), "closing"),
        (_vn(23, 59), "closing"),
        # 01:00 UTC là 08:00 ở Việt Nam: máy chủ chạy giờ UTC vẫn tính đúng.
        (datetime(2026, 12, 14, 1, 0, tzinfo=UTC), "open"),
        (datetime(2026, 12, 14, 17, 0, tzinfo=UTC), "closed"),
    ],
)
def test_state_at_boundaries(now: datetime, expected: ServiceState) -> None:
    assert HOURS.state_at(now) == expected


def test_settings_blank_means_open_all_day() -> None:
    settings = _settings(service_open_hour="", service_close_hour="")
    assert ServiceHours.from_settings(settings) is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"service_close_hour": None},
        {"service_open_hour": None},
        {"service_open_hour": 20, "service_close_hour": 8},
        {"service_open_hour": 8, "service_close_hour": 9},
        {"service_close_hour": 25},
    ],
)
def test_settings_reject_invalid_hours(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _settings(**overrides)


def test_closed_rejects_api_but_keeps_health_and_config() -> None:
    client = TestClient(api_main.create_app(_deps(_settings(), lambda: _vn(3))))

    for response in (_create(client), client.get("/api/v1/sessions/current")):
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "service_closed"
        assert response.headers["cache-control"] == "no-store"

    assert client.get("/healthz").status_code == 200
    config = client.get("/api/v1/config")
    assert config.status_code == 200
    assert config.json()["service_hours"] == {
        "open_hour": 8,
        "close_hour": 24,
        "last_session_minutes": 60,
    }


def test_closing_only_rejects_new_sessions() -> None:
    client = TestClient(api_main.create_app(_deps(_settings(), lambda: _vn(23, 30))))
    created = _create(client)
    assert created.status_code == 503
    assert created.json()["error"]["code"] == "service_closing"
    assert client.get("/api/v1/sessions/current").status_code != 503


def test_open_lets_create_session_reach_the_route() -> None:
    client = TestClient(api_main.create_app(_deps(_settings(), lambda: _vn(10))))
    response = _create(client)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "llm_api_key_required"


def test_boot_while_closed_builds_connections_after_opening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Khởi động lúc database tắt không hỏng; mở cửa thì dựng kết nối đúng một lần."""
    now = [_vn(3)]
    settings = _settings()
    builds: list[Settings] = []

    async def fake_build(cfg: Settings) -> ApiDeps:
        builds.append(cfg)
        if len(builds) == 1:
            raise ConfigurationError("database chưa sẵn sàng")
        return _deps(cfg, lambda: now[0])

    monkeypatch.setattr(api_main, "get_settings", lambda: settings)
    monkeypatch.setattr(api_main, "utc_now", lambda: now[0])
    monkeypatch.setattr(api_main, "build_api_deps", fake_build)

    with TestClient(api_main.create_app()) as client:
        assert client.get("/api/v1/config").status_code == 200
        assert _create(client).json()["error"]["code"] == "service_closed"
        assert builds == []

        now[0] = _vn(8)
        not_ready = _create(client)
        assert not_ready.status_code == 503
        assert not_ready.json()["error"]["code"] == "storage_unavailable"

        assert _create(client).json()["error"]["code"] == "llm_api_key_required"
        assert _create(client).json()["error"]["code"] == "llm_api_key_required"
        assert len(builds) == 2
