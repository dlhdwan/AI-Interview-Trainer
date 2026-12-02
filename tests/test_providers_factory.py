"""Unit tests cho factory LLM/STT và cấu hình provider P2 trong `Settings`."""

import socket
from typing import Any

import pytest
from pydantic import ValidationError

from src.adapters.gemini_llm import GeminiLLMClient
from src.adapters.groq_stt import GroqSpeechToText
from src.adapters.llm_factory import build_llm_client
from src.adapters.stt_factory import build_stt_client
from src.core.config import Settings
from src.core.errors import ConfigurationError


@pytest.fixture(autouse=True)
def _block_external_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Chặn mở socket ra ngoài loopback (giữ loopback cho asyncio socketpair trên Windows)."""
    original_connect = socket.socket.connect

    def _guarded_connect(sock: socket.socket, address: Any) -> Any:
        host = address[0] if isinstance(address, tuple) and address else None
        if host in ("127.0.0.1", "::1"):
            return original_connect(sock, address)
        raise AssertionError("Không được mở kết nối mạng trong unit test.")

    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)


def test_llm_factory_unconfigured_raises_configuration_error() -> None:
    """llm_provider='unconfigured' raise ConfigurationError với thông báo rõ ràng."""
    settings = Settings(_env_file=None, llm_provider="unconfigured")
    with pytest.raises(ConfigurationError) as exc_info:
        build_llm_client(settings)

    assert "unconfigured" in str(exc_info.value)


def test_llm_factory_unknown_provider_raises_configuration_error() -> None:
    """llm_provider lạ raise ConfigurationError nêu tên provider hợp lệ."""
    settings = Settings(_env_file=None, llm_provider="openai")
    with pytest.raises(ConfigurationError) as exc_info:
        build_llm_client(settings)

    assert "gemini" in str(exc_info.value)


def test_llm_factory_gemini_builds_client_without_network() -> None:
    """llm_provider='gemini' với khóa giả và model trả về instance GeminiLLMClient."""
    pytest.importorskip("google.genai")
    settings = Settings(
        _env_file=None,
        llm_provider="gemini",
        llm_api_key="test-gemini-key",
        agent1_model="gemini-agent1-test",
        agent2_model="gemini-agent2-test",
    )
    client = build_llm_client(settings)

    assert isinstance(client, GeminiLLMClient)
    assert client.provider == "gemini"


def test_llm_factory_gemini_missing_key_raises_configuration_error() -> None:
    """llm_provider='gemini' nhưng thiếu llm_api_key raise ConfigurationError."""
    settings = Settings(
        _env_file=None,
        llm_provider="gemini",
        llm_api_key=None,
        agent1_model="gemini-agent1-test",
        agent2_model="gemini-agent2-test",
    )
    with pytest.raises(ConfigurationError):
        build_llm_client(settings)


@pytest.mark.parametrize("provider_name", ["unconfigured", "whisper_local"])
def test_stt_factory_unconfigured_and_unknown_raise_configuration_error(
    provider_name: str,
) -> None:
    """stt_provider='unconfigured' hoặc giá trị lạ đều raise ConfigurationError."""
    settings = Settings(_env_file=None, stt_provider=provider_name)
    with pytest.raises(ConfigurationError):
        build_stt_client(settings)


def test_stt_factory_groq_builds_client_without_network() -> None:
    """stt_provider='groq' với khóa giả trả về instance GroqSpeechToText."""
    pytest.importorskip("groq")
    settings = Settings(
        _env_file=None,
        stt_provider="groq",
        stt_api_key="test-groq-key",
    )
    client = build_stt_client(settings)

    assert isinstance(client, GroqSpeechToText)
    assert client.provider == "groq"


def test_stt_factory_groq_missing_key_raises_configuration_error() -> None:
    """stt_provider='groq' nhưng thiếu stt_api_key raise ConfigurationError."""
    settings = Settings(_env_file=None, stt_provider="groq", stt_api_key=None)
    with pytest.raises(ConfigurationError):
        build_stt_client(settings)


def test_settings_p2_provider_defaults() -> None:
    """Kiểm tra giá trị mặc định của các tham số timeout, retry và giới hạn STT P2.1."""
    settings = Settings(_env_file=None)

    assert settings.llm_timeout_seconds == 60
    assert settings.llm_max_retries == 2
    assert settings.llm_schema_retries == 1
    assert settings.stt_model == "whisper-large-v3"
    assert settings.stt_timeout_seconds == 30
    assert settings.stt_max_retries == 2
    assert settings.stt_min_audio_bytes == 1024
    assert settings.stt_max_audio_bytes == 10 * 1024 * 1024
    assert settings.stt_min_duration_seconds == 1.0
    assert settings.stt_max_duration_seconds == 150
    assert settings.stt_prompt_max_tokens == 224


@pytest.mark.parametrize(
    "kwargs",
    [
        {"llm_timeout_seconds": 4},
        {"llm_timeout_seconds": 301},
        {"llm_max_retries": -1},
        {"llm_max_retries": 6},
        {"llm_schema_retries": -1},
        {"llm_schema_retries": 4},
        {"stt_timeout_seconds": 4},
        {"stt_timeout_seconds": 121},
        {"stt_max_retries": -1},
        {"stt_max_retries": 6},
        {"stt_min_audio_bytes": 0},
        {"stt_max_audio_bytes": 10_239},
        {"stt_max_audio_bytes": 25 * 1024 * 1024 + 1},
        {"stt_min_duration_seconds": -0.1},
        {"stt_max_duration_seconds": 9.9},
        {"stt_max_duration_seconds": 601},
        {"stt_prompt_max_tokens": 15},
        {"stt_prompt_max_tokens": 225},
        {"stt_min_audio_bytes": 20_000, "stt_max_audio_bytes": 15_000},
        {"stt_min_duration_seconds": 10.0, "stt_max_duration_seconds": 10.0},
        {"stt_min_duration_seconds": 20.0, "stt_max_duration_seconds": 10.0},
    ],
)
def test_settings_p2_provider_rejects_invalid_bounds_and_ranges(kwargs: dict[str, Any]) -> None:
    """Tham số LLM/STT ngoài biên hoặc min/max đảo ngược báo ValidationError."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **kwargs)

    equal_bytes = Settings(_env_file=None, stt_min_audio_bytes=10_240, stt_max_audio_bytes=10_240)
    assert equal_bytes.stt_min_audio_bytes == 10_240
    assert equal_bytes.stt_max_audio_bytes == 10_240
