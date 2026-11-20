"""Unit tests cho module cấu hình `src.core.config`."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from src.core.config import PROJECT_ROOT, Settings, get_settings


def test_settings_load_defaults_without_env_file() -> None:
    """Tải cấu hình mặc định thành công mà không cần file .env hay API key."""
    settings = Settings(_env_file=None)

    assert settings.app_env == "development"
    assert settings.default_technical_language == "vi"
    assert settings.max_probes_per_question == 2
    assert settings.max_main_questions == 10
    assert settings.interview_time_limit_minutes == 30
    assert settings.session_ttl_hours == 24
    assert settings.llm_provider == "unconfigured"
    assert settings.llm_api_key is None


def test_settings_secret_str_masks_api_key() -> None:
    """SecretStr che giá trị khóa API khi chuyển sang chuỗi hoặc repr."""
    secret_value = "example-test-key-12345"
    settings = Settings(_env_file=None, llm_api_key=secret_value)

    assert settings.llm_api_key is not None
    assert secret_value not in str(settings.llm_api_key)
    assert secret_value not in repr(settings.llm_api_key)
    assert settings.llm_api_key.get_secret_value() == secret_value


def test_settings_rejects_invalid_app_env() -> None:
    """Báo lỗi ValidationError ngay khi APP_ENV nằm ngoài Literal cho phép."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="testing")


def test_settings_rejects_probe_limit_above_two() -> None:
    """Báo lỗi ValidationError khi max_probes_per_question vượt quá giới hạn 2."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, max_probes_per_question=3)


def test_settings_rejects_inverted_jd_char_bounds() -> None:
    """Báo lỗi ValidationError khi jd_min_chars lớn hơn jd_max_chars."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, jd_min_chars=2000, jd_max_chars=500)


def test_settings_rejects_inverted_pitch_char_bounds() -> None:
    """Báo lỗi ValidationError khi pitch_min_chars lớn hơn pitch_max_chars."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, pitch_min_chars=1000, pitch_max_chars=500)


def test_settings_default_paths_are_under_project_root() -> None:
    """Các đường dẫn mặc định đều là Path nằm trong PROJECT_ROOT."""
    settings = Settings(_env_file=None)

    assert isinstance(settings.data_dir, Path)
    assert isinstance(settings.interview_bank_dir, Path)
    assert isinstance(settings.vector_db_dir, Path)
    assert settings.data_dir.is_relative_to(PROJECT_ROOT)
    assert settings.interview_bank_dir.is_relative_to(PROJECT_ROOT)
    assert settings.vector_db_dir.is_relative_to(PROJECT_ROOT)


def test_get_settings_caches_and_clears(monkeypatch: pytest.MonkeyPatch) -> None:
    """get_settings cache theo tiến trình và đọc lại sau khi cache_clear."""
    get_settings.cache_clear()
    try:
        monkeypatch.setenv("APP_ENV", "development")
        first = get_settings()
        assert first.app_env == "development"

        monkeypatch.setenv("APP_ENV", "staging")
        cached = get_settings()
        assert cached is first
        assert cached.app_env == "development"

        get_settings.cache_clear()
        reloaded = get_settings()
        assert reloaded is not first
        assert reloaded.app_env == "staging"
    finally:
        get_settings.cache_clear()
