"""Cấu hình tập trung của ứng dụng, đọc và kiểm tra từ biến môi trường."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]

# Chuỗi ghép vào đường dẫn REST của Cloud Tasks nên chỉ nhận ký tự an toàn (không `/`, `?`, `#`).
_CLOUD_TASKS_PROJECT_RE = re.compile(r"[a-z][a-z0-9-]{0,61}[a-z0-9]")
_CLOUD_TASKS_LOCATION_RE = re.compile(r"[a-z0-9-]{1,63}")
_CLOUD_TASKS_QUEUE_RE = re.compile(r"[A-Za-z0-9_-]{1,100}")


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
    # Ghi đè đường dẫn file khuôn mẫu hỏi xoáy (worker nạp lúc khởi động); để trống thì dùng
    # `interview_bank_dir/project_probing_patterns.json`.
    probing_patterns_file: Path | None = None

    # Provider LLM / STT / Embedding (chưa chốt, cấu hình qua env khi triển khai)
    # "fake" (LLM/STT giả có độ trễ, chỉ để load test và quét bảo mật) bị cấm ở production.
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
    # Độ trễ giả lập (mili giây) mỗi lời gọi của LLM/STT khi provider là "fake".
    fake_llm_latency_ms: int = Field(default=800, ge=0, le=30_000)
    fake_stt_latency_ms: int = Field(default=300, ge=0, le=30_000)
    stt_model: str = "whisper-large-v3"
    stt_timeout_seconds: float = Field(default=30, ge=5, le=120)
    stt_max_retries: int = Field(default=2, ge=0, le=5)
    # Giới hạn audio một câu trả lời (byte và giây) và độ dài glossary gửi làm prompt Whisper.
    # API chỉ nhận WAV PCM 16-bit mono; 5 MB đủ 150 giây ở 16 kHz (thời lượng đọc từ header).
    stt_min_audio_bytes: int = Field(default=1_024, ge=1)
    stt_max_audio_bytes: int = Field(default=5 * 1024 * 1024, ge=10_240, le=25 * 1024 * 1024)
    stt_min_duration_seconds: float = Field(default=1.0, ge=0)
    stt_max_duration_seconds: float = Field(default=150, ge=10, le=600)
    stt_prompt_max_tokens: int = Field(default=224, ge=16, le=224)
    # Trần chi phí theo phiên: số lần gọi POST /answers (mọi lần qua xác thực đều tính, kể cả lỗi)
    # và tổng số giây audio đã gửi cho nhà cung cấp STT. Vượt trần audio vẫn cho gõ văn bản.
    max_answer_attempts_per_session: int = Field(default=40, ge=1, le=500)
    stt_seconds_budget_per_session: float = Field(default=1200, ge=1, le=36_000)

    # Embedding chạy local bằng fastembed (ONNX); "fake" chỉ dành cho test/dev
    embedding_provider: Literal["unconfigured", "fastembed", "fake"] = "fastembed"
    embedding_api_key: SecretStr | None = None
    embedding_model: str = "Xenova/bge-m3"
    embedding_cache_dir: Path | None = None
    embedding_batch_size: int = Field(default=32, ge=1, le=256)

    # RAG: dựng index và tra kho
    rag_section_min_chars: int = Field(default=80, ge=0)
    rag_section_max_chars: int = Field(default=1500, ge=200)
    rag_dedup_ratio: float = Field(default=0.9, gt=0, le=1)
    rag_top_k: int = Field(default=5, ge=1, le=50)
    rag_rrf_k: int = Field(default=60, ge=1, le=1000)
    rag_candidate_pool: int = Field(default=50, ge=1, le=1000)  # số mẩu tối đa mỗi nhánh vào RRF
    # Ưu tiên mẩu đúng topic, tính theo "một danh sách xếp hạng thứ ba" trong RRF:
    # boost = rag_topic_boost_weight / (rag_rrf_k + 1). 1.0 = mọi mẩu đúng topic như đứng hạng 1
    # ở một danh sách thêm; 0 = không ưu tiên topic (xếp hạng toàn kho thuần).
    rag_topic_boost_weight: float = Field(default=1.0, ge=0.0, le=3.0)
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
    # Ngôn ngữ phần HR (giai đoạn 1 và 6) khi ứng viên không chọn.
    default_hr_language: Literal["vi", "en"] = "en"
    max_probes_per_question: int = Field(default=2, ge=0, le=2)
    # Số lần thử lại khi đầu ra của Agent 2 vi phạm ràng buộc ngữ nghĩa (câu hỏi rỗng, quá dài...).
    interviewer_semantic_retries: int = Field(default=1, ge=0, le=2)
    max_main_questions: int = Field(default=10, ge=1, le=15)
    # Trần thời gian buổi phỏng vấn (phút); `None` = không giới hạn (chỉ dừng theo số câu).
    interview_time_limit_minutes: int | None = Field(default=None, ge=5, le=180)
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
    cv_max_bytes: int = Field(default=5 * 1024 * 1024, ge=1024)
    cv_max_pages: int = Field(default=10, ge=1, le=50)
    # Text CV bị cắt về ngưỡng này trước khi ẩn PII và gửi extractor.
    cv_text_max_chars: int = Field(default=20_000, ge=1_000, le=100_000)
    # Dưới ngưỡng ký tự không trắng này thì coi CV là rỗng (PDF thì là bản scan, không có lớp chữ).
    cv_min_text_chars: int = Field(default=100, ge=1, le=5_000)
    # Chặn zip bomb khi đọc DOCX: tổng dung lượng giải nén và số entry tối đa của file zip.
    cv_docx_max_unpacked_bytes: int = Field(default=20 * 1024 * 1024, ge=1024 * 1024)
    cv_docx_max_entries: int = Field(default=1_000, ge=10, le=10_000)
    # Khớp InterviewTurn.answer_raw (tối đa 4000 ký tự).
    answer_max_chars: int = Field(default=4_000, ge=100, le=4_000)

    # PostgreSQL: hai database tách biệt. Dịch vụ `interviewer` chỉ được cấp SESSION_DATABASE_URL;
    # SEALED_DATABASE_URL (rubric niêm phong) chỉ cấp cho `evaluator`.
    # URL chứa mật khẩu nên dùng SecretStr.
    session_database_url: SecretStr | None = None
    sealed_database_url: SecretStr | None = None
    # URL của role chủ sở hữu, chỉ cho `scripts.migrate`; không cấp cho `interviewer`/`evaluator`.
    migration_interview_database_url: SecretStr | None = None
    migration_sealed_database_url: SecretStr | None = None
    db_pool_min_size: int = Field(default=1, ge=1)
    db_pool_max_size: int = Field(default=5, ge=1, le=50)
    # Số lần tối đa một job được chạy (gồm cả lần đầu) trước khi đánh dấu thất bại.
    worker_max_attempts: int = Field(default=4, ge=1, le=10)

    # API công khai: CORS, cookie, chống lạm dụng. Danh sách origin tách bằng dấu phẩy trong env.
    allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    cookie_secure: bool = True
    rate_limit_ip_salt: SecretStr | None = None
    # 0 = tin IP kết nối trực tiếp (api mở thẳng ra máy); đặt 1 khi có reverse proxy phía trước.
    trusted_proxy_hops: int = Field(default=0, ge=0, le=3)
    # Dịch vụ chống bot chưa chốt: bật thì `interviewer` không khởi động.
    bot_check_enabled: bool = False
    # BYOK (người dùng tự nhập khóa API Gemini bắt buộc + Groq tùy chọn cho giọng nói).
    byok_enabled: bool = False
    # Khóa bí mật dùng để mã hóa AES-256-GCM khóa LLM của user khi lưu tạm cho `evaluator`.
    byok_encryption_key: SecretStr | None = None
    sessions_per_ip_per_hour: int = Field(default=3, ge=1)
    # Số lần mỗi giờ một IP được gửi lại sau lỗi đầu vào (CV hỏng, sai định dạng...) mà không
    # bị tính vào `sessions_per_ip_per_hour`. Quá mức này thì lỗi đầu vào cũng tính lượt.
    input_errors_per_ip_per_hour: int = Field(default=10, ge=0)
    answer_min_interval_seconds: float = Field(default=2.0, ge=0)
    answer_grace_seconds: int = Field(default=180, ge=0, le=900)
    default_max_active_sessions: int = Field(default=20, ge=1)
    waiting_room_activity_minutes: int = Field(default=15, ge=1)
    runtime_config_cache_seconds: int = Field(default=30, ge=0)
    request_body_max_bytes: int = Field(default=65_536, ge=1_024)
    feedback_ttl_days: int = Field(default=90, ge=1)
    # Giờ mở cửa theo giờ Việt Nam (ví dụ 8 và 24). Để trống cả hai thì mở cả ngày. Trên cloud,
    # database bị tắt ngoài khung giờ này; `service_last_session_minutes` phút cuối ngày chỉ phục
    # vụ phiên đang chạy, không nhận phiên mới.
    service_open_hour: int | None = Field(default=None, ge=0, le=23)
    service_close_hour: int | None = Field(default=None, ge=1, le=24)
    service_last_session_minutes: int = Field(default=60, ge=0, le=240)

    # Worker (Agent 1): song song, thử lại, dọn dẹp
    worker_concurrency: int = Field(default=2, ge=1, le=16)
    worker_poll_seconds: float = Field(default=1.5, gt=0)
    worker_backoff_base_seconds: int = Field(default=20, ge=1)
    worker_job_stale_seconds: int = Field(default=600, ge=60)
    purge_interval_seconds: int = Field(default=3600, ge=60)
    # File worker chạm (cập nhật mtime) mỗi vài giây để healthcheck của container kiểm sống chết;
    # để trống thì không ghi file.
    worker_liveness_file: Path | None = None
    # Số job tối đa một lần gọi `POST /internal/tasks/drain` của `evaluator` trên Cloud Run; mỗi lần
    # gọi phải xong trong timeout request của Cloud Run (một job `plan` có thể mất cả phút).
    worker_http_max_jobs: int = Field(default=5, ge=1, le=100)

    # Đánh thức `evaluator` khi có job mới (mặc định `none`: evaluator tự hỏi hàng đợi như bản
    # local). `cloud_tasks`: `interviewer` đẩy một tác vụ HTTP rỗng sang Cloud Tasks, Cloud Tasks
    # gọi `{evaluator_internal_url}/internal/tasks/drain` bằng OIDC của service account
    # `cloud_tasks_oidc_service_account`.
    # Cả `interviewer` (job mới) lẫn `evaluator` (hẹn đánh thức job retry) dùng chung các biến này.
    task_dispatcher: Literal["none", "cloud_tasks"] = "none"
    cloud_tasks_project: str | None = None
    cloud_tasks_location: str = "asia-east1"
    cloud_tasks_queue: str | None = None
    evaluator_internal_url: str | None = None
    cloud_tasks_oidc_service_account: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,  # không để lộ giá trị (khóa API) trong lỗi cấu hình
    )

    @field_validator("interview_time_limit_minutes", mode="before")
    @classmethod
    def _empty_time_limit_is_none(cls, value: object) -> object:
        """Chuỗi rỗng, 'none' hoặc '0'/0 trong biến môi trường nghĩa là không giới hạn thời gian."""
        if value is None or value == 0:
            return None
        if isinstance(value, str):
            cleaned = value.strip().lower()
            if cleaned in {"", "none", "null", "0"}:
                return None
        return value

    @field_validator(
        "cloud_tasks_project",
        "cloud_tasks_queue",
        "evaluator_internal_url",
        "cloud_tasks_oidc_service_account",
        "service_open_hour",
        "service_close_hour",
        mode="before",
    )
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        """Chuỗi rỗng trong biến môi trường (`.env.example` để trống) nghĩa là chưa đặt."""
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _split_allowed_origins(cls, value: object) -> object:
        """Tách chuỗi `a,b,c` từ biến môi trường thành danh sách origin (bỏ mục rỗng)."""
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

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
        if self.app_env == "production" and self.llm_provider == "fake":
            raise ValueError("llm_provider='fake' không được dùng ở môi trường production.")
        if self.app_env == "production" and self.stt_provider == "fake":
            raise ValueError("stt_provider='fake' không được dùng ở môi trường production.")
        if self.app_env == "production":
            if not self.cookie_secure:
                raise ValueError("cookie_secure phải bật ở môi trường production.")
            # Compose truyền `RATE_LIMIT_IP_SALT=` rỗng khi người dùng chưa điền: coi như thiếu.
            if self.rate_limit_ip_salt is None or not self.rate_limit_ip_salt.get_secret_value():
                raise ValueError("rate_limit_ip_salt là bắt buộc ở môi trường production.")
            if not self.allowed_origins:
                raise ValueError("allowed_origins không được rỗng ở môi trường production.")
        if self.byok_enabled:
            secret = (
                self.byok_encryption_key.get_secret_value()
                if self.byok_encryption_key is not None
                else ""
            )
            if len(secret.encode("utf-8")) < 16:
                raise ValueError(
                    "byok_encryption_key (tối thiểu 16 ký tự) là bắt buộc khi bật byok_enabled."
                )
        self._validate_task_dispatcher()
        self._validate_service_hours()
        if self.jd_min_chars > self.jd_max_chars:
            raise ValueError("jd_min_chars không được lớn hơn jd_max_chars.")
        if self.rag_section_min_chars > self.rag_section_max_chars:
            raise ValueError("rag_section_min_chars không được lớn hơn rag_section_max_chars.")
        if self.rag_top_k > self.rag_candidate_pool:
            raise ValueError("rag_top_k không được lớn hơn rag_candidate_pool.")
        if self.stt_min_audio_bytes > self.stt_max_audio_bytes:
            raise ValueError("stt_min_audio_bytes không được lớn hơn stt_max_audio_bytes.")
        if self.db_pool_min_size > self.db_pool_max_size:
            raise ValueError("db_pool_min_size không được lớn hơn db_pool_max_size.")
        if self.stt_min_duration_seconds >= self.stt_max_duration_seconds:
            raise ValueError("stt_min_duration_seconds phải nhỏ hơn stt_max_duration_seconds.")
        return self

    def _validate_service_hours(self) -> None:
        """Giờ mở cửa phải đặt đủ cặp và còn thời gian nhận phiên mới trong ngày."""
        if self.service_open_hour is None and self.service_close_hour is None:
            return
        if self.service_open_hour is None or self.service_close_hour is None:
            raise ValueError("service_open_hour và service_close_hour phải đặt cùng nhau.")
        open_minutes = (self.service_close_hour - self.service_open_hour) * 60
        if open_minutes <= self.service_last_session_minutes:
            raise ValueError("Khung giờ mở cửa quá ngắn so với service_last_session_minutes.")

    def _validate_task_dispatcher(self) -> None:
        """Khi dùng Cloud Tasks thì phải đủ thông số, URL evaluator là HTTPS và tên hợp lệ."""
        if self.task_dispatcher != "cloud_tasks":
            return
        required = {
            "cloud_tasks_project": self.cloud_tasks_project,
            "cloud_tasks_queue": self.cloud_tasks_queue,
            "evaluator_internal_url": self.evaluator_internal_url,
            "cloud_tasks_oidc_service_account": self.cloud_tasks_oidc_service_account,
        }
        missing = sorted(name for name, value in required.items() if not value)
        if missing:
            raise ValueError(f"task_dispatcher='cloud_tasks' thiếu cấu hình: {', '.join(missing)}.")
        assert self.evaluator_internal_url is not None
        assert self.cloud_tasks_project is not None
        assert self.cloud_tasks_queue is not None
        assert self.cloud_tasks_oidc_service_account is not None
        self.evaluator_internal_url = self.evaluator_internal_url.rstrip("/")
        if not self.evaluator_internal_url.startswith("https://"):
            raise ValueError("evaluator_internal_url phải bắt đầu bằng https://.")
        if "@" not in self.cloud_tasks_oidc_service_account:
            raise ValueError("cloud_tasks_oidc_service_account phải là email service account.")
        checks = (
            ("cloud_tasks_project", self.cloud_tasks_project, _CLOUD_TASKS_PROJECT_RE),
            ("cloud_tasks_location", self.cloud_tasks_location, _CLOUD_TASKS_LOCATION_RE),
            ("cloud_tasks_queue", self.cloud_tasks_queue, _CLOUD_TASKS_QUEUE_RE),
        )
        for name, value, pattern in checks:
            if pattern.fullmatch(value) is None:
                raise ValueError(f"{name} chứa ký tự không hợp lệ.")

    @property
    def concept_questions_path(self) -> Path:
        """Đường dẫn file ngân hàng câu hỏi khái niệm."""
        return self.interview_bank_dir / "concept_questions.json"

    @property
    def probing_patterns_path(self) -> Path:
        """Đường dẫn file khuôn mẫu hỏi xoáy dự án (mặc định nằm trong `interview_bank_dir`)."""
        if self.probing_patterns_file is not None:
            return _resolve_repo_path(self.probing_patterns_file)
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
