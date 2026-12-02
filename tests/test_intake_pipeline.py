"""Unit tests cho luồng nhập liệu hợp nhất và ẩn PII (`src.intake.pipeline`)."""

import asyncio
import dataclasses
import logging
from typing import Any

import pymupdf
import pytest
from pydantic import BaseModel

from src.adapters.fake_llm import FakeLLM
from src.core.config import Settings
from src.core.errors import ConfigurationError, CvNoTextLayerError, InputValidationError
from src.core.logging import SafeJsonFormatter
from src.intake.cv_extractor import CvExtraction
from src.intake.pii_redactor import PiiRedactor, RedactionResult, RedactionSource
from src.intake.pipeline import IntakeResult, build_candidate_input, redact_answer
from src.schemas.public import CandidateInput


def _make_text_pdf(text: str) -> bytes:
    """Dựng PDF văn bản trong bộ nhớ bằng PyMuPDF."""
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 72), text)
        return doc.tobytes()


def _make_image_only_pdf() -> bytes:
    """Dựng PDF chỉ có ảnh trong bộ nhớ để mô phỏng CV dạng scan."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 100), False)
    pix.clear_with(220)
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=pix)
        return doc.tobytes()


def _contains_bytes(obj: Any) -> bool:
    """Kiểm tra đệ quy xem cấu trúc dữ liệu có chứa bytes hay bytearray không."""
    if isinstance(obj, (bytes, bytearray)):
        return True
    if isinstance(obj, BaseModel):
        return any(_contains_bytes(getattr(obj, field)) for field in type(obj).model_fields)
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return any(_contains_bytes(getattr(obj, f.name)) for f in dataclasses.fields(obj))
    if isinstance(obj, dict):
        return any(_contains_bytes(k) or _contains_bytes(v) for k, v in obj.items())
    if isinstance(obj, (list, tuple, set, frozenset)):
        return any(_contains_bytes(item) for item in obj)
    return False


def test_build_candidate_input_without_cv_redacts_canaries() -> None:
    """Không có CV: ẩn toàn bộ canary PII trong JD, Pitch, Skills và trả IntakeResult hợp lệ."""
    settings = Settings(_env_file=None)
    jd = (
        "Tuyển thực tập sinh AI/ML làm việc về PyTorch, RAG, FastAPI và Docker. "
        "Ứng viên gửi hồ sơ tới canary.hr@example.com hoặc gọi 0912 345 678."
    )
    pitch = (
        "Tôi là Nguyễn Văn Canary, sinh viên Đại học Canary. Tôi xây dựng hệ thống "
        "hỏi đáp tài liệu bằng LangChain và FAISS đạt recall tốt."
    )
    canaries = (
        "canary.hr@example.com",
        "0912 345 678",
        "Nguyễn Văn Canary",
        "Đại học Canary",
    )

    result = asyncio.run(
        build_candidate_input(
            jd_text=jd,
            project_pitch=pitch,
            skills_text="PyTorch, RAG; FAISS",
            cv_pdf=None,
            technical_language="vi",
            settings=settings,
        )
    )

    assert isinstance(result, IntakeResult)
    assert result.cv_used is False
    assert isinstance(result.candidate, CandidateInput)
    dumped = result.candidate.model_dump_json()
    for canary in canaries:
        assert canary not in dumped
    assert result.candidate.skills == ["PyTorch", "RAG", "FAISS"]
    assert result.redaction_counts["EMAIL"] >= 1
    assert result.redaction_counts["PHONE"] >= 1
    assert result.redaction_counts["NAME"] >= 1
    assert result.redaction_counts["SCHOOL"] >= 1


def test_build_candidate_input_with_cv_hides_canaries_from_llm_and_merges_skills() -> None:
    """Có CV: prompt gửi LLM không chứa canary PII và skills gộp đúng thứ tự ưu tiên."""
    settings = Settings(_env_file=None)
    cv_text = (
        "Pham Quoc Canary\n"
        "Email: cv.canary@example.com | Phone: 0987 654 321 | Student at HUST\n"
        "Project: Built a Retrieval Augmented Generation pipeline using PyTorch, FAISS, "
        "FastAPI, Docker, and PostgreSQL for internal technical knowledge search."
    )
    cv_pdf = _make_text_pdf(cv_text)
    canaries = ("Pham Quoc Canary", "cv.canary@example.com", "0987 654 321", "HUST")

    llm = FakeLLM(
        structured_responses={
            CvExtraction: [
                CvExtraction(
                    projects=["Xây dựng hệ thống RAG dùng PyTorch, FAISS và FastAPI"],
                    skills=["Docker", "pytorch", "PostgreSQL"],
                )
            ]
        }
    )

    result = asyncio.run(
        build_candidate_input(
            jd_text=(
                "Cần kỹ sư AI/ML có kinh nghiệm PyTorch, RAG, đánh giá mô hình và "
                "triển khai dịch vụ backend ổn định trên Docker."
            ),
            project_pitch=(
                "Em xây dựng trợ lý hỏi đáp tài liệu kỹ thuật bằng RAG, tối ưu truy hồi "
                "và kiểm thử độ trung thực câu trả lời."
            ),
            skills_text="PyTorch, RAG",
            cv_pdf=cv_pdf,
            technical_language="en",
            settings=settings,
            llm=llm,
        )
    )

    assert len(llm.calls) == 1
    prompt_blob = llm.calls[0].system + "\n" + "\n".join(m.content for m in llm.calls[0].messages)
    dumped = result.candidate.model_dump_json()
    for canary in canaries:
        assert canary not in prompt_blob
        assert canary not in dumped

    assert result.cv_used is True
    assert result.candidate.technical_language == "en"
    assert result.candidate.cv_projects == ["Xây dựng hệ thống RAG dùng PyTorch, FAISS và FastAPI"]
    assert result.candidate.skills == ["PyTorch", "RAG", "Docker", "PostgreSQL"]


def test_build_candidate_input_caps_merged_skills_by_count_and_total_chars() -> None:
    """Gộp skills vượt 30 mục hoặc vượt 1000 ký tự sẽ cắt bớt skill từ CV, không lỗi."""
    settings = Settings(_env_file=None)
    jd = "Vị trí AI Engineer Intern yêu cầu nền tảng ML, DL, PyTorch, RAG và triển khai API."
    pitch = "Dự án cá nhân xây dựng pipeline tìm kiếm ngữ nghĩa với FAISS và đánh giá độ phủ."
    cv_pdf = _make_text_pdf(
        "Technical Summary: Built multiple machine learning pipelines with PyTorch, "
        "Transformers, FastAPI, Docker, PostgreSQL, and Kubernetes for scalable inference."
    )

    user_20 = [f"UserSkill{i:02d}" for i in range(20)]
    cv_20 = [f"CvSkill{i:02d}" for i in range(20)]
    llm_count = FakeLLM(structured_responses={CvExtraction: [CvExtraction(skills=cv_20)]})

    res_count = asyncio.run(
        build_candidate_input(
            jd_text=jd,
            project_pitch=pitch,
            skills_text=", ".join(user_20),
            cv_pdf=cv_pdf,
            technical_language="vi",
            settings=settings,
            llm=llm_count,
        )
    )
    assert len(res_count.candidate.skills) == 30
    assert res_count.candidate.skills[:20] == user_20

    user_long = [f"UserLongSkill_{i:02d}_" + ("a" * 34) for i in range(10)]
    cv_long = [f"CvLongSkill_{i:02d}_" + ("b" * 36) for i in range(15)]
    llm_chars = FakeLLM(structured_responses={CvExtraction: [CvExtraction(skills=cv_long)]})

    res_chars = asyncio.run(
        build_candidate_input(
            jd_text=jd,
            project_pitch=pitch,
            skills_text=", ".join(user_long),
            cv_pdf=cv_pdf,
            technical_language="vi",
            settings=settings,
            llm=llm_chars,
        )
    )
    assert len(", ".join(res_chars.candidate.skills)) <= 1_000
    assert res_chars.candidate.skills[: len(user_long)] == user_long


def test_build_candidate_input_with_cv_and_no_llm_raises_configuration_error() -> None:
    """Truyền CV nhưng thiếu LLMClient báo ConfigurationError."""
    settings = Settings(_env_file=None)
    cv_pdf = _make_text_pdf(
        "AI Intern CV content with PyTorch, Transformers, FastAPI, Docker, and SQL experience."
    )

    with pytest.raises(ConfigurationError):
        asyncio.run(
            build_candidate_input(
                jd_text="Yêu cầu kỹ sư AI/ML nắm vững PyTorch, xử lý dữ liệu và mô hình ngôn ngữ.",
                project_pitch=(
                    "Tôi đã xây dựng hệ thống phân tích tài liệu kỹ thuật bằng RAG và BERT."
                ),
                skills_text="PyTorch",
                cv_pdf=cv_pdf,
                technical_language="vi",
                settings=settings,
                llm=None,
            )
        )


def test_build_candidate_input_rejects_oversized_jd_before_redactor() -> None:
    """Kiểm độ dài thô trước khi chạy regex: JD quá dài bị chặn mà không gọi redactor."""

    class _CountingRedactor(PiiRedactor):
        """Redactor giả đếm số lần hàm redact được gọi."""

        def __init__(self) -> None:
            super().__init__()
            self.call_count = 0

        def redact(self, text: str, *, source: RedactionSource = "free_text") -> RedactionResult:
            self.call_count += 1
            return super().redact(text, source=source)

    settings = Settings(_env_file=None)
    counting_redactor = _CountingRedactor()

    with pytest.raises(InputValidationError):
        asyncio.run(
            build_candidate_input(
                jd_text="x" * (settings.jd_max_chars + 500),
                project_pitch="Tôi làm dự án RAG sử dụng PyTorch, FAISS và đánh giá bằng Recall@5.",
                skills_text="PyTorch",
                cv_pdf=None,
                technical_language="vi",
                settings=settings,
                redactor=counting_redactor,
            )
        )

    assert counting_redactor.call_count == 0


def test_build_candidate_input_scan_cv_propagates_cv_no_text_layer() -> None:
    """CV dạng ảnh scan lan truyền CvNoTextLayerError và không gọi LLM."""
    settings = Settings(_env_file=None)
    llm = FakeLLM()

    with pytest.raises(CvNoTextLayerError):
        asyncio.run(
            build_candidate_input(
                jd_text="Yêu cầu kỹ sư AI/ML hiểu rõ PyTorch, RAG, đánh giá mô hình và FastAPI.",
                project_pitch=(
                    "Tôi đã làm hệ thống tìm kiếm văn bản bằng FAISS và mô hình embedding."
                ),
                skills_text="PyTorch, FAISS",
                cv_pdf=_make_image_only_pdf(),
                technical_language="vi",
                settings=settings,
                llm=llm,
            )
        )

    assert llm.calls == []


def test_intake_result_and_candidate_input_hold_no_bytes() -> None:
    """Kết quả IntakeResult và CandidateInput không giữ bytes CV thô."""
    settings = Settings(_env_file=None, cv_min_text_chars=50)
    cv_pdf = _make_text_pdf(
        "AI Intern portfolio featuring PyTorch, LoRA fine-tuning, FAISS retrieval, and FastAPI."
    )
    llm = FakeLLM(
        structured_responses={
            CvExtraction: [
                CvExtraction(
                    projects=["Fine-tune mô hình ngôn ngữ nhỏ bằng LoRA trên tập dữ liệu giả lập"],
                    skills=["PyTorch", "LoRA"],
                )
            ]
        }
    )

    result = asyncio.run(
        build_candidate_input(
            jd_text="Tìm kiếm thực tập sinh AI làm việc với PyTorch, LoRA và hệ thống RAG.",
            project_pitch="Xây dựng pipeline huấn luyện và đánh giá mô hình ngôn ngữ cỡ nhỏ.",
            skills_text="PyTorch",
            cv_pdf=cv_pdf,
            technical_language="vi",
            settings=settings,
            llm=llm,
        )
    )

    assert not _contains_bytes(result)
    assert not _contains_bytes(result.candidate)


def test_redact_answer_redacts_pii_and_enforces_length() -> None:
    """redact_answer ẩn PII trong câu trả lời và chặn đầu vào rỗng hoặc quá 4000 ký tự."""
    settings = Settings(_env_file=None)

    cleaned = redact_answer("Em là Nguyễn Văn An, email an@example.com", settings=settings)
    assert cleaned == "Em là [NAME], email [EMAIL]"

    with pytest.raises(InputValidationError):
        redact_answer("   ", settings=settings)

    with pytest.raises(InputValidationError):
        redact_answer("a" * (settings.answer_max_chars + 1), settings=settings)


def test_build_candidate_input_logs_safe_intake_event_without_canaries(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Log sự kiện intake chỉ chứa latency_ms kỹ thuật, tuyệt đối không chứa canary."""
    settings = Settings(_env_file=None)
    formatter = SafeJsonFormatter()
    canaries = (
        "CANARY_JD_SECRET_TEXT",
        "CANARY_PITCH_SECRET_TEXT",
        "canary.log@example.com",
        "Nguyễn Văn CanaryLog",
    )

    with caplog.at_level(logging.INFO):
        asyncio.run(
            build_candidate_input(
                jd_text=(
                    "CANARY_JD_SECRET_TEXT Tuyển thực tập sinh AI/ML biết PyTorch, RAG, "
                    "liên hệ canary.log@example.com để ứng tuyển ngay."
                ),
                project_pitch=(
                    "CANARY_PITCH_SECRET_TEXT Tôi là Nguyễn Văn CanaryLog làm chatbot RAG "
                    "bằng LangChain và FAISS phục vụ tra cứu."
                ),
                skills_text="PyTorch, LangChain",
                cv_pdf=None,
                technical_language="vi",
                settings=settings,
            )
        )

    intake_records = [r for r in caplog.records if getattr(r, "event", None) == "intake"]
    assert len(intake_records) >= 1
    assert hasattr(intake_records[0], "latency_ms")

    for record in caplog.records:
        formatted = formatter.format(record)
        for canary in canaries:
            assert canary not in formatted


def test_build_candidate_input_drops_person_name_only_skills() -> None:
    """Skill sau khi ẩn chỉ còn nhãn ([NAME], [EMAIL]...) bị loại khỏi CandidateInput.skills."""
    settings = Settings(_env_file=None)
    jd = "Tuyển kỹ sư AI/ML có kinh nghiệm PyTorch, FastAPI, RAG và triển khai dịch vụ."
    pitch = "Em xây dựng hệ thống tìm kiếm tài liệu bằng LangChain và FAISS."

    res_mixed = asyncio.run(
        build_candidate_input(
            jd_text=jd,
            project_pitch=pitch,
            skills_text="PyTorch, Nguyễn Văn An, an@example.com, FastAPI",
            cv_pdf=None,
            technical_language="vi",
            settings=settings,
        )
    )
    assert res_mixed.candidate.skills == ["PyTorch", "FastAPI"]
    for leaked in ("Nguyễn Văn An", "[NAME]", "an@example.com", "[EMAIL]"):
        assert leaked not in res_mixed.candidate.skills

    res_only_pii = asyncio.run(
        build_candidate_input(
            jd_text=jd,
            project_pitch=pitch,
            skills_text="Nguyễn Văn An, Trần Bình",
            cv_pdf=None,
            technical_language="vi",
            settings=settings,
        )
    )
    assert res_only_pii.candidate.skills == []
