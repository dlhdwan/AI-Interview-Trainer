"""Cấu hình tập trung của ứng dụng, đọc và kiểm tra từ biến môi trường."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]


def _resolve_repo_path(path: Path) -> Path:
    """Chuẩn hóa đường dẫn tương đối dựa trên gốc repository."""
    if path.is_absolute():
        return path
    return PROJECT_ROOT / path


class Settings(BaseSettings):
    """Thiết lập cấu hình toàn hệ thống cho AI Interview Trainer."""

    # Ứng dụng
    app_env: Literal["development", "staging", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Đường dẫn dữ liệu (mặc định tính từ PROJECT_ROOT)
    data_dir: Path = Field(default_factory=lambda: PROJECT_ROOT / "data")
    interview_bank_dir: Path = Field(
        default_factory=lambda: PROJECT_ROOT / "data" / "interview_bank"
    )
    vector_db_dir: Path = Field(default_factory=lambda: PROJECT_ROOT / "data" / "vector_db")

    # Provider LLM / STT / Embedding (chưa chốt, cấu hình qua env khi triển khai)
    llm_provider: str = "unconfigured"
    llm_api_key: SecretStr | None = None
    agent1_model: str = ""
    agent2_model: str = ""
    extractor_model: str = ""

    stt_provider: str = "unconfigured"
    stt_api_key: SecretStr | None = None

    embedding_provider: str = "unconfigured"
    embedding_api_key: SecretStr | None = None
    embedding_model: str = ""

    # Luật bất biến của buổi phỏng vấn
    default_technical_language: Literal["vi", "en"] = "vi"
    max_probes_per_question: int = Field(default=2, ge=0, le=2)
    max_main_questions: int = Field(default=10, ge=1, le=15)
    interview_time_limit_minutes: int = Field(default=30, ge=5, le=60)
    session_ttl_hours: int = Field(default=24, ge=1, le=72)

    # Giới hạn đầu vào từ ứng viên
    jd_min_chars: int = Field(default=50, ge=1)
    jd_max_chars: int = Field(default=10_000, ge=100)
    pitch_min_chars: int = Field(default=50, ge=1)
    pitch_max_chars: int = Field(default=5_000, ge=100)
    skills_max_chars: int = Field(default=1_000, ge=50)
    cv_max_bytes: int = Field(default=5 * 1024 * 1024, ge=1024)
    cv_max_pages: int = Field(default=10, ge=1, le=50)

    # GCP & Firestore
    gcp_project_id: str | None = None
    firestore_default_db: str = "(default)"
    firestore_sealed_db: str = "sealed"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @model_validator(mode="after")
    def _validate_paths_and_bounds(self) -> "Settings":
        """Chuẩn hóa đường dẫn và kiểm tra tính nhất quán giữa ngưỡng min/max."""
        self.data_dir = _resolve_repo_path(self.data_dir)
        if "data_dir" in self.model_fields_set:
            if "interview_bank_dir" not in self.model_fields_set:
                self.interview_bank_dir = self.data_dir / "interview_bank"
            if "vector_db_dir" not in self.model_fields_set:
                self.vector_db_dir = self.data_dir / "vector_db"

        self.interview_bank_dir = _resolve_repo_path(self.interview_bank_dir)
        self.vector_db_dir = _resolve_repo_path(self.vector_db_dir)

        if self.jd_min_chars > self.jd_max_chars:
            raise ValueError("jd_min_chars không được lớn hơn jd_max_chars.")
        if self.pitch_min_chars > self.pitch_max_chars:
            raise ValueError("pitch_min_chars không được lớn hơn pitch_max_chars.")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Trả về thực thể Settings dùng chung (cache cho mỗi tiến trình)."""
    return Settings()
