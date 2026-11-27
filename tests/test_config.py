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


def test_settings_embedding_and_rag_defaults() -> None:
    """Cấu hình mặc định cho embedding local và tham số cắt đoạn RAG khớp thiết kế."""
    settings = Settings(_env_file=None)

    assert settings.embedding_provider == "fastembed"
    assert settings.embedding_model == "BAAI/bge-m3"
    assert settings.embedding_cache_dir is None
    assert settings.embedding_batch_size == 32
    assert settings.rag_section_min_chars == 80
    assert settings.rag_section_max_chars == 1500
    assert settings.rag_dedup_ratio == 0.9


def test_settings_resolves_relative_embedding_cache_dir() -> None:
    """Đường dẫn embedding_cache_dir tương đối được chuẩn hóa theo PROJECT_ROOT."""
    settings = Settings(_env_file=None, embedding_cache_dir=Path("data/cache/fastembed"))

    assert settings.embedding_cache_dir == PROJECT_ROOT / "data" / "cache" / "fastembed"


def test_settings_derived_interview_bank_properties(tmp_path: Path) -> None:
    """Các property dẫn xuất trỏ đúng tên file và thư mục con dưới interview_bank_dir."""
    settings = Settings(_env_file=None, interview_bank_dir=tmp_path)

    assert settings.concept_questions_path == tmp_path / "concept_questions.json"
    assert settings.probing_patterns_path == tmp_path / "project_probing_patterns.json"
    assert settings.ocr_markdown_dir == tmp_path / "ocr_markdown"
    assert settings.source_images_dir == tmp_path / "source_notes_and_images"


def test_settings_rejects_fake_embedding_in_production() -> None:
    """Cấm dùng embedding_provider='fake' khi app_env='production'."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="production", embedding_provider="fake")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"embedding_batch_size": 0},
        {"embedding_batch_size": 257},
        {"rag_section_min_chars": -1},
        {"rag_section_max_chars": 100},
        {"rag_dedup_ratio": 0.0},
        {"rag_dedup_ratio": 1.1},
    ],
)
def test_settings_rejects_invalid_embedding_and_rag_bounds(kwargs: dict[str, object]) -> None:
    """Báo lỗi ValidationError khi tham số embedding hoặc RAG vượt ngưỡng cho phép."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **kwargs)


def test_settings_rejects_inverted_rag_section_char_bounds() -> None:
    """Mục 14: báo ValidationError khi rag_section_min_chars lớn hơn rag_section_max_chars."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, rag_section_min_chars=2000, rag_section_max_chars=500)

    equal_bounds = Settings(_env_file=None, rag_section_min_chars=500, rag_section_max_chars=500)
    assert equal_bounds.rag_section_min_chars == 500
    assert equal_bounds.rag_section_max_chars == 500


def test_settings_validation_error_hides_api_keys() -> None:
    """ValidationError của Settings không để lộ khóa API giả trong thông điệp lỗi."""
    fake_llm_key = "sk-FAKE-SECRET-123"
    fake_emb_key = "emb-FAKE-SECRET-456"

    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            llm_api_key=fake_llm_key,
            embedding_api_key=fake_emb_key,
            app_env="bogus",
        )

    error_text = str(exc_info.value)
    assert fake_llm_key not in error_text
    assert fake_emb_key not in error_text
    assert "bogus" not in error_text

    # Trường hợp lỗi từ model_validator cũng không để lộ giá trị bí mật
    with pytest.raises(ValidationError) as model_exc_info:
        Settings(
            _env_file=None,
            llm_api_key=fake_llm_key,
            embedding_api_key=fake_emb_key,
            app_env="production",
            embedding_provider="fake",
        )

    model_error_text = str(model_exc_info.value)
    assert fake_llm_key not in model_error_text
    assert fake_emb_key not in model_error_text


def test_settings_stage_budget_defaults() -> None:
    """Mặc định 6 ngân sách câu chính theo giai đoạn khớp thiết kế (1/2/2/3/2/1)."""
    settings = Settings(_env_file=None)

    assert settings.stage_budget_intro_project == 1
    assert settings.stage_budget_project_deep_dive == 2
    assert settings.stage_budget_skills == 2
    assert settings.stage_budget_technical == 3
    assert settings.stage_budget_jd_gap == 2
    assert settings.stage_budget_scenario == 1


def test_settings_stage_budget_override_via_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Biến môi trường STAGE_BUDGET_* ghi đè được ngân sách mặc định."""
    monkeypatch.setenv("STAGE_BUDGET_TECHNICAL", "4")
    settings = Settings(_env_file=None)

    assert settings.stage_budget_technical == 4
    assert settings.stage_budget_intro_project == 1
    assert settings.stage_budget_scenario == 1


@pytest.mark.parametrize(
    "field_name",
    [
        "stage_budget_intro_project",
        "stage_budget_project_deep_dive",
        "stage_budget_skills",
        "stage_budget_technical",
        "stage_budget_jd_gap",
        "stage_budget_scenario",
    ],
)
@pytest.mark.parametrize("bad_value", [0, 6])
def test_settings_stage_budget_rejects_out_of_bounds(field_name: str, bad_value: int) -> None:
    """Báo lỗi ValidationError khi ngân sách giai đoạn nằm ngoài khoảng 1..5."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field_name: bad_value})


def test_settings_stage_budget_accepts_boundaries() -> None:
    """Chấp nhận hai giá trị biên hợp lệ 1 và 5 cho ngân sách giai đoạn."""
    settings = Settings(
        _env_file=None,
        stage_budget_intro_project=1,
        stage_budget_technical=5,
    )
    assert settings.stage_budget_intro_project == 1
    assert settings.stage_budget_technical == 5


def test_env_example_contains_all_stage_budget_keys() -> None:
    """File .env.example khai báo đủ 6 khóa STAGE_BUDGET_*."""
    env_example = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    keys = {
        line.split("=", 1)[0].strip()
        for line in env_example.splitlines()
        if line.strip() and not line.lstrip().startswith("#") and "=" in line
    }
    expected_keys = {
        "STAGE_BUDGET_INTRO_PROJECT",
        "STAGE_BUDGET_PROJECT_DEEP_DIVE",
        "STAGE_BUDGET_SKILLS",
        "STAGE_BUDGET_TECHNICAL",
        "STAGE_BUDGET_JD_GAP",
        "STAGE_BUDGET_SCENARIO",
    }
    assert expected_keys <= keys
