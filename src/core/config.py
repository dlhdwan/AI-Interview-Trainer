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
    # Gọi LLM thật: timeout mỗi lần gọi, số lần thử lại lỗi tạm thời (429/5xx/timeout) và số lần
    # gọi lại khi đầu ra không khớp schema (mỗi lần gọi lại tốn thêm token).
    llm_timeout_seconds: float = Field(default=60, ge=5, le=300)
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    llm_schema_retries: int = Field(default=1, ge=0, le=3)

    stt_provider: str = "unconfigured"
    stt_api_key: SecretStr | None = None
    stt_model: str = "whisper-large-v3"
    stt_timeout_seconds: float = Field(default=30, ge=5, le=120)
    stt_max_retries: int = Field(default=2, ge=0, le=5)
    # Giới hạn audio một câu trả lời (byte và giây) và độ dài glossary gửi làm prompt Whisper.
    stt_min_audio_bytes: int = Field(default=1_024, ge=1)
    stt_max_audio_bytes: int = Field(default=10 * 1024 * 1024, ge=10_240, le=25 * 1024 * 1024)
    stt_min_duration_seconds: float = Field(default=1.0, ge=0)
    stt_max_duration_seconds: float = Field(default=150, ge=10, le=600)
    stt_prompt_max_tokens: int = Field(default=224, ge=16, le=224)

    # Embedding chạy local bằng fastembed (ONNX); "fake" chỉ dành cho test/dev
    embedding_provider: Literal["unconfigured", "fastembed", "fake"] = "fastembed"
    embedding_api_key: SecretStr | None = None
    embedding_model: str = "BAAI/bge-m3"
    embedding_cache_dir: Path | None = None
    embedding_batch_size: int = Field(default=32, ge=1, le=256)

    # RAG: dựng index và tra kho
    rag_section_min_chars: int = Field(default=80, ge=0)
    rag_section_max_chars: int = Field(default=1500, ge=200)
    rag_dedup_ratio: float = Field(default=0.9, gt=0, le=1)
    rag_top_k: int = Field(default=5, ge=1, le=50)
    rag_rrf_k: int = Field(default=60, ge=1, le=1000)
    rag_candidate_pool: int = Field(default=50, ge=1, le=1000)  # số mẩu tối đa mỗi nhánh vào RRF
    rag_index_strict: bool = True  # index hỏng/không tương thích: True báo lỗi, False coi như rỗng

    # Agent 1 lập kế hoạch: ngưỡng ước lượng ban đầu, hiệu chỉnh bằng eval sau
    planner_reuse_min_cosine: float = Field(default=0.55, ge=0, le=1)
    planner_evidence_min_ratio: float = Field(default=85.0, ge=0, le=100)  # thang rapidfuzz
    planner_need_dedup_ratio: float = Field(default=90.0, ge=0, le=100)
    planner_max_jd_requirements: int = Field(default=12, ge=1, le=30)
    planner_examples_per_topic: int = Field(default=3, ge=0, le=5)
    planner_max_concurrency: int = Field(default=4, ge=1, le=16)
    planner_semantic_retries: int = Field(default=1, ge=0, le=3)
    # Agent 1 chấm điểm và dựng báo cáo (Pha 3): ngưỡng ước lượng ban đầu, hiệu chỉnh bằng eval sau
    evaluator_max_concurrency: int = Field(default=4, ge=1, le=16)  # số lời gọi judge song song
    evaluator_semantic_retries: int = Field(default=1, ge=0, le=3)  # thử lại khi đầu ra vi phạm
    evaluator_quote_min_ratio: float = Field(default=85.0, ge=0, le=100)  # thang rapidfuzz
    evaluator_quote_min_chars: int = Field(
        default=8, ge=1, le=100
    )  # độ dài tối thiểu của trích dẫn
    report_jd_strong_min_score: float = Field(default=7.0, ge=0, le=10)  # ngưỡng "khớp mạnh" JD
    report_star_max_rewrites: int = Field(default=2, ge=0, le=2)  # số bản viết lại STAR tối đa
    report_star_regen_attempts: int = Field(default=1, ge=0, le=2)  # số lần sinh lại bản STAR lỗi
    # Kiểm chống rò rubric sang văn bản công khai
    leak_cosine_threshold: float = Field(default=0.90, gt=0, le=1)
    leak_min_overlap_ratio: float = Field(default=0.6, gt=0, le=1)
    leak_truth_ngram: int = Field(default=8, ge=3, le=30)
    leak_rewrite_attempts: int = Field(default=1, ge=0, le=3)

    # Luật bất biến của buổi phỏng vấn
    default_technical_language: Literal["vi", "en"] = "vi"
    max_probes_per_question: int = Field(default=2, ge=0, le=2)
    # Số lần thử lại khi đầu ra của Agent 2 vi phạm ràng buộc ngữ nghĩa (câu hỏi rỗng, quá dài...).
    interviewer_semantic_retries: int = Field(default=1, ge=0, le=2)
    max_main_questions: int = Field(default=10, ge=1, le=15)
    interview_time_limit_minutes: int = Field(default=30, ge=5, le=60)
    # Số câu chính tối đa của từng giai đoạn (không tính lượt hỏi vặn); trần tổng vẫn chặn.
    stage_budget_intro_project: int = Field(default=1, ge=1, le=5)
    stage_budget_project_deep_dive: int = Field(default=2, ge=1, le=5)
    stage_budget_skills: int = Field(default=2, ge=1, le=5)
    stage_budget_technical: int = Field(default=3, ge=1, le=5)
    stage_budget_jd_gap: int = Field(default=2, ge=1, le=5)
    stage_budget_scenario: int = Field(default=1, ge=1, le=5)
    session_ttl_hours: int = Field(default=24, ge=1, le=72)

    # Giới hạn đầu vào từ ứng viên
    jd_min_chars: int = Field(default=50, ge=1)
    jd_max_chars: int = Field(default=10_000, ge=100)
    pitch_min_chars: int = Field(default=50, ge=1)
    pitch_max_chars: int = Field(default=5_000, ge=100)
    skills_max_chars: int = Field(default=1_000, ge=50)
    cv_max_bytes: int = Field(default=5 * 1024 * 1024, ge=1024)
    cv_max_pages: int = Field(default=10, ge=1, le=50)
    # Text CV bị cắt về ngưỡng này trước khi ẩn PII và gửi extractor.
    cv_text_max_chars: int = Field(default=20_000, ge=1_000, le=100_000)
    # Dưới ngưỡng ký tự không trắng này thì coi PDF là bản scan (không có lớp văn bản).
    cv_min_text_chars: int = Field(default=100, ge=1, le=5_000)
    # Khớp InterviewTurn.answer_raw (tối đa 4000 ký tự).
    answer_max_chars: int = Field(default=4_000, ge=100, le=4_000)

    # PostgreSQL: hai database tách biệt. Dịch vụ `api` chỉ được cấp SESSION_DATABASE_URL;
    # SEALED_DATABASE_URL (rubric niêm phong) chỉ cấp cho `worker`.
    # URL chứa mật khẩu nên dùng SecretStr.
    session_database_url: SecretStr | None = None
    sealed_database_url: SecretStr | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,  # không để lộ giá trị (khóa API) trong lỗi cấu hình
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
        if self.embedding_cache_dir is not None:
            self.embedding_cache_dir = _resolve_repo_path(self.embedding_cache_dir)

        if self.app_env == "production" and self.embedding_provider == "fake":
            raise ValueError("embedding_provider='fake' không được dùng ở môi trường production.")
        if self.jd_min_chars > self.jd_max_chars:
            raise ValueError("jd_min_chars không được lớn hơn jd_max_chars.")
        if self.rag_section_min_chars > self.rag_section_max_chars:
            raise ValueError("rag_section_min_chars không được lớn hơn rag_section_max_chars.")
        if self.rag_top_k > self.rag_candidate_pool:
            raise ValueError("rag_top_k không được lớn hơn rag_candidate_pool.")
        if self.pitch_min_chars > self.pitch_max_chars:
            raise ValueError("pitch_min_chars không được lớn hơn pitch_max_chars.")
        if self.stt_min_audio_bytes > self.stt_max_audio_bytes:
            raise ValueError("stt_min_audio_bytes không được lớn hơn stt_max_audio_bytes.")
        if self.stt_min_duration_seconds >= self.stt_max_duration_seconds:
            raise ValueError("stt_min_duration_seconds phải nhỏ hơn stt_max_duration_seconds.")
        return self

    @property
    def concept_questions_path(self) -> Path:
        """Đường dẫn file ngân hàng câu hỏi khái niệm."""
        return self.interview_bank_dir / "concept_questions.json"

    @property
    def probing_patterns_path(self) -> Path:
        """Đường dẫn file khuôn mẫu hỏi xoáy dự án."""
        return self.interview_bank_dir / "project_probing_patterns.json"

    @property
    def ocr_markdown_dir(self) -> Path:
        """Thư mục markdown đã OCR/trích từ các nguồn ghi chú."""
        return self.interview_bank_dir / "ocr_markdown"

    @property
    def source_images_dir(self) -> Path:
        """Thư mục ảnh gốc từng trang của các nguồn ghi chú."""
        return self.interview_bank_dir / "source_notes_and_images"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Trả về thực thể Settings dùng chung (cache cho mỗi tiến trình)."""
    return Settings()
