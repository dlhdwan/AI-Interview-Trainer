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
    assert settings.default_hr_language == "en"
    assert settings.max_probes_per_question == 2
    assert settings.max_main_questions == 10
    assert settings.interview_time_limit_minutes is None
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


def test_settings_cv_docx_defaults_bounds_and_removed_pitch_fields() -> None:
    """Kiểm mặc định/biên cho cấu hình giới hạn DOCX và xác nhận đã bỏ các trường pitch/skills."""
    defaults = Settings(_env_file=None)
    assert defaults.cv_docx_max_unpacked_bytes == 20 * 1024 * 1024
    assert defaults.cv_docx_max_entries == 1_000

    for removed in ("pitch_min_chars", "pitch_max_chars", "skills_max_chars"):
        assert removed not in Settings.model_fields

    low = Settings(_env_file=None, cv_docx_max_unpacked_bytes=1024 * 1024, cv_docx_max_entries=10)
    high = Settings(_env_file=None, cv_docx_max_entries=10_000)
    assert low.cv_docx_max_unpacked_bytes == 1024 * 1024
    assert low.cv_docx_max_entries == 10
    assert high.cv_docx_max_entries == 10_000

    for bad_kwargs in (
        {"cv_docx_max_unpacked_bytes": 512 * 1024},
        {"cv_docx_max_entries": 9},
        {"cv_docx_max_entries": 10_001},
    ):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **bad_kwargs)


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
    assert settings.embedding_model == "Xenova/bge-m3"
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


def test_settings_rag_retriever_defaults() -> None:
    """Ca 18: mặc định tham số tra kho RAG khớp cấu hình trong plan."""
    settings = Settings(_env_file=None)

    assert settings.rag_top_k == 5
    assert settings.rag_rrf_k == 60
    assert settings.rag_candidate_pool == 50
    assert settings.rag_index_strict is True


def test_settings_rejects_rag_top_k_exceeding_candidate_pool() -> None:
    """Ca 18: báo ValidationError khi rag_top_k > rag_candidate_pool và cho phép bằng nhau."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, rag_top_k=10, rag_candidate_pool=5)

    equal_settings = Settings(_env_file=None, rag_top_k=5, rag_candidate_pool=5)
    assert equal_settings.rag_top_k == 5
    assert equal_settings.rag_candidate_pool == 5


@pytest.mark.parametrize(
    "kwargs",
    [
        {"rag_top_k": 0},
        {"rag_top_k": 51},
        {"rag_rrf_k": 0},
        {"rag_rrf_k": 1001},
        {"rag_candidate_pool": 0},
        {"rag_candidate_pool": 1001},
    ],
)
def test_settings_rejects_out_of_bounds_rag_retriever_params(kwargs: dict[str, object]) -> None:
    """Ca 18: báo ValidationError khi tham số tra kho RAG nằm ngoài biên cho phép."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **kwargs)


def test_settings_rag_retriever_override_via_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ca 18: biến môi trường RAG_* ghi đè được cấu hình tra kho mặc định."""
    monkeypatch.setenv("RAG_TOP_K", "8")
    monkeypatch.setenv("RAG_RRF_K", "40")
    monkeypatch.setenv("RAG_CANDIDATE_POOL", "80")
    monkeypatch.setenv("RAG_INDEX_STRICT", "false")
    settings = Settings(_env_file=None)

    assert settings.rag_top_k == 8
    assert settings.rag_rrf_k == 40
    assert settings.rag_candidate_pool == 80
    assert settings.rag_index_strict is False


def test_settings_agent1_planner_and_leak_guard_defaults() -> None:
    """Mặc định cấu hình lập kế hoạch Agent 1 và kiểm chống rò khớp bảng trong plan."""
    settings = Settings(_env_file=None)

    assert settings.planner_reuse_min_cosine == 0.55
    assert settings.planner_evidence_min_ratio == 85.0
    assert settings.planner_need_dedup_ratio == 90.0
    assert settings.planner_max_jd_requirements == 12
    assert settings.planner_examples_per_topic == 3
    assert settings.planner_max_concurrency == 4
    assert settings.planner_semantic_retries == 1
    assert settings.leak_cosine_threshold == 0.90
    assert settings.leak_min_overlap_ratio == 0.6
    assert settings.leak_truth_ngram == 8
    assert settings.leak_rewrite_attempts == 1


def test_settings_agent1_planner_accepts_boundaries() -> None:
    """Chấp nhận các giá trị biên hợp lệ của cấu hình planner và leak_guard."""
    low = Settings(
        _env_file=None,
        planner_reuse_min_cosine=0.0,
        planner_evidence_min_ratio=0.0,
        planner_need_dedup_ratio=0.0,
        planner_max_jd_requirements=1,
        planner_examples_per_topic=0,
        planner_max_concurrency=1,
        planner_semantic_retries=0,
        leak_cosine_threshold=0.01,
        leak_min_overlap_ratio=0.01,
        leak_truth_ngram=3,
        leak_rewrite_attempts=0,
    )
    high = Settings(
        _env_file=None,
        planner_reuse_min_cosine=1.0,
        planner_evidence_min_ratio=100.0,
        planner_need_dedup_ratio=100.0,
        planner_max_jd_requirements=30,
        planner_examples_per_topic=5,
        planner_max_concurrency=16,
        planner_semantic_retries=3,
        leak_cosine_threshold=1.0,
        leak_min_overlap_ratio=1.0,
        leak_truth_ngram=30,
        leak_rewrite_attempts=3,
    )

    assert low.planner_reuse_min_cosine == 0.0
    assert low.planner_examples_per_topic == 0
    assert low.leak_truth_ngram == 3
    assert high.planner_max_jd_requirements == 30
    assert high.planner_max_concurrency == 16
    assert high.leak_rewrite_attempts == 3


@pytest.mark.parametrize(
    "kwargs",
    [
        {"planner_reuse_min_cosine": -0.1},
        {"planner_reuse_min_cosine": 1.5},
        {"planner_evidence_min_ratio": -1.0},
        {"planner_evidence_min_ratio": 100.5},
        {"planner_need_dedup_ratio": -1.0},
        {"planner_need_dedup_ratio": 101.0},
        {"planner_max_jd_requirements": 0},
        {"planner_max_jd_requirements": 31},
        {"planner_examples_per_topic": -1},
        {"planner_examples_per_topic": 6},
        {"planner_max_concurrency": 0},
        {"planner_max_concurrency": 17},
        {"planner_semantic_retries": -1},
        {"planner_semantic_retries": 4},
        {"leak_cosine_threshold": 0.0},
        {"leak_cosine_threshold": 1.1},
        {"leak_min_overlap_ratio": 0.0},
        {"leak_min_overlap_ratio": 1.1},
        {"leak_truth_ngram": 2},
        {"leak_truth_ngram": 31},
        {"leak_rewrite_attempts": -1},
        {"leak_rewrite_attempts": 4},
    ],
)
def test_settings_agent1_planner_rejects_out_of_bounds(kwargs: dict[str, object]) -> None:
    """Báo ValidationError khi tham số planner hoặc leak_guard vượt ngoài biên cho phép."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **kwargs)


def test_settings_agent1_planner_override_via_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Biến môi trường PLANNER_* và LEAK_* ghi đè được cấu hình mặc định."""
    monkeypatch.setenv("PLANNER_REUSE_MIN_COSINE", "0.75")
    monkeypatch.setenv("PLANNER_MAX_JD_REQUIREMENTS", "15")
    monkeypatch.setenv("LEAK_TRUTH_NGRAM", "10")
    monkeypatch.setenv("LEAK_REWRITE_ATTEMPTS", "2")
    settings = Settings(_env_file=None)

    assert settings.planner_reuse_min_cosine == 0.75
    assert settings.planner_max_jd_requirements == 15
    assert settings.leak_truth_ngram == 10
    assert settings.leak_rewrite_attempts == 2


def test_settings_interviewer_semantic_retries_default_and_boundaries() -> None:
    """Cấu hình interviewer_semantic_retries mặc định là 1 và chấp nhận biên 0..2."""
    default_settings = Settings(_env_file=None)
    assert default_settings.interviewer_semantic_retries == 1

    low = Settings(_env_file=None, interviewer_semantic_retries=0)
    high = Settings(_env_file=None, interviewer_semantic_retries=2)
    assert low.interviewer_semantic_retries == 0
    assert high.interviewer_semantic_retries == 2


@pytest.mark.parametrize("bad_value", [-1, 3])
def test_settings_interviewer_semantic_retries_rejects_out_of_bounds(bad_value: int) -> None:
    """Báo ValidationError khi interviewer_semantic_retries nằm ngoài khoảng 0..2."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, interviewer_semantic_retries=bad_value)


def test_settings_interviewer_semantic_retries_override_via_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Biến môi trường INTERVIEWER_SEMANTIC_RETRIES ghi đè được giá trị mặc định."""
    monkeypatch.setenv("INTERVIEWER_SEMANTIC_RETRIES", "2")
    settings = Settings(_env_file=None)

    assert settings.interviewer_semantic_retries == 2


def test_settings_input_errors_per_ip_per_hour_default_and_bounds() -> None:
    """Cấu hình `input_errors_per_ip_per_hour` mặc định là 10, nhận 0 và từ chối số âm."""
    default_settings = Settings(_env_file=None)
    assert default_settings.input_errors_per_ip_per_hour == 10

    zero = Settings(_env_file=None, input_errors_per_ip_per_hour=0)
    assert zero.input_errors_per_ip_per_hour == 0

    with pytest.raises(ValidationError):
        Settings(_env_file=None, input_errors_per_ip_per_hour=-1)


def test_settings_input_errors_per_ip_per_hour_override_via_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Biến môi trường INPUT_ERRORS_PER_IP_PER_HOUR ghi đè được giá trị mặc định."""
    monkeypatch.setenv("INPUT_ERRORS_PER_IP_PER_HOUR", "4")
    settings = Settings(_env_file=None)

    assert settings.input_errors_per_ip_per_hour == 4


def test_settings_default_hr_language_default_and_override_via_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """default_hr_language mặc định 'en' và ghi đè được qua biến môi trường."""
    monkeypatch.delenv("DEFAULT_HR_LANGUAGE", raising=False)
    assert Settings(_env_file=None).default_hr_language == "en"

    monkeypatch.setenv("DEFAULT_HR_LANGUAGE", "vi")
    assert Settings(_env_file=None).default_hr_language == "vi"

    monkeypatch.setenv("DEFAULT_HR_LANGUAGE", "en")
    assert Settings(_env_file=None).default_hr_language == "en"


def test_settings_default_hr_language_rejects_invalid_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Settings từ chối giá trị default_hr_language ngoài 'vi'/'en' cả trực tiếp lẫn qua env."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, default_hr_language="fr")  # type: ignore[arg-type]

    monkeypatch.setenv("DEFAULT_HR_LANGUAGE", "ja")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
