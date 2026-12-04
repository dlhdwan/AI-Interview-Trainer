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
from src.core.errors import CvInputError, CvNoTextLayerError, InputValidationError
from src.core.logging import SafeJsonFormatter
from src.intake.cv_extractor import CvExtraction
from src.intake.pii_redactor import PiiRedactor, RedactionResult, RedactionSource
from src.intake.pipeline import IntakeResult, build_candidate_input, redact_answer
from src.schemas.public import CandidateInput

_VALID_JD = (
    "Tuyển thực tập sinh AI/ML có kinh nghiệm PyTorch, RAG, đánh giá mô hình và "
    "triển khai dịch vụ backend ổn định trên Docker."
)
_SAMPLE_CV_TEXT = (
    "Summary: Built a Retrieval Augmented Generation pipeline using PyTorch, FAISS, "
    "FastAPI, Docker, and PostgreSQL for internal technical knowledge search."
)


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


@pytest.mark.parametrize("missing_cv", [None, b""])
def test_build_candidate_input_missing_cv_raises_cv_required(
    missing_cv: bytes | None,
) -> None:
    """Thiếu CV hoặc CV rỗng (0 byte) đều raise CvInputError code='cv_required' (422)."""
    settings = Settings(_env_file=None)
    llm = FakeLLM()

    with pytest.raises(CvInputError) as exc_info:
        asyncio.run(
            build_candidate_input(
                jd_text=_VALID_JD,
                cv_bytes=missing_cv,
                technical_language="vi",
                settings=settings,
                llm=llm,
            )
        )

    assert exc_info.value.code == "cv_required"
    assert exc_info.value.http_status == 422
    assert llm.calls == []


def test_build_candidate_input_redacts_jd_and_cv_canaries_before_llm() -> None:
    """Ẩn PII trên cả JD và CV trước khi gọi LLM; không lộ email/SĐT/họ tên/trường vào prompt."""
    settings = Settings(_env_file=None)
    jd = (
        "Tuyển thực tập sinh AI/ML làm việc về PyTorch, RAG, FastAPI và Docker. "
        "Ứng viên gửi hồ sơ tới canary.hr@example.com hoặc gọi 0912 345 678."
    )
    cv_text = (
        "Pham Quoc Canary\n"
        "Email: cv.canary@example.com | Phone: 0987 654 321 | Student at HUST\n"
        "Project: Built a Retrieval Augmented Generation pipeline using PyTorch, FAISS, "
        "FastAPI, Docker, and PostgreSQL for internal technical knowledge search."
    )
    cv_pdf = _make_text_pdf(cv_text)
    canaries = (
        "canary.hr@example.com",
        "0912 345 678",
        "Pham Quoc Canary",
        "cv.canary@example.com",
        "0987 654 321",
        "HUST",
    )

    llm = FakeLLM(
        structured_responses={
            CvExtraction: [
                CvExtraction(
                    projects=["Xây dựng hệ thống RAG dùng PyTorch, FAISS và FastAPI"],
                    skills=["PyTorch", "RAG", "Docker", "PostgreSQL"],
                )
            ]
        }
    )

    result = asyncio.run(
        build_candidate_input(
            jd_text=jd,
            cv_bytes=cv_pdf,
            cv_filename="resume.pdf",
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

    assert isinstance(result, IntakeResult)
    assert not hasattr(result, "cv_used")
    assert isinstance(result.candidate, CandidateInput)
    assert result.candidate.technical_language == "en"
    assert result.candidate.cv_projects == ["Xây dựng hệ thống RAG dùng PyTorch, FAISS và FastAPI"]
    assert result.candidate.skills == ["PyTorch", "RAG", "Docker", "PostgreSQL"]
    assert result.redaction_counts["EMAIL"] >= 2
    assert result.redaction_counts["PHONE"] >= 2
    assert result.redaction_counts["NAME"] >= 1
    assert result.redaction_counts["SCHOOL"] >= 1


@pytest.mark.parametrize(
    "raw_projects",
    [
        [],
        ["cv.only.email@example.com"],
    ],
    ids=["empty_projects", "pii_only_project_dropped"],
)
def test_build_candidate_input_zero_projects_raises_cv_no_projects(
    raw_projects: list[str],
) -> None:
    """FakeLLM trả 0 dự án (hoặc dự án rỗng sau ẩn PII) raise CvInputError code='cv_no_projects'."""
    settings = Settings(_env_file=None)
    cv_pdf = _make_text_pdf(_SAMPLE_CV_TEXT)
    llm = FakeLLM(
        structured_responses={
            CvExtraction: [CvExtraction(projects=raw_projects, skills=["PyTorch", "RAG"])]
        }
    )

    with pytest.raises(CvInputError) as exc_info:
        asyncio.run(
            build_candidate_input(
                jd_text=_VALID_JD,
                cv_bytes=cv_pdf,
                cv_filename="resume.pdf",
                technical_language="vi",
                settings=settings,
                llm=llm,
            )
        )

    assert exc_info.value.code == "cv_no_projects"
    assert exc_info.value.http_status == 422


def test_build_candidate_input_caps_cv_skills_by_count_and_total_chars() -> None:
    """Skills trích từ CV vượt 30 mục hoặc vượt 1000 ký tự sẽ được cắt bớt, không báo lỗi."""
    settings = Settings(_env_file=None)
    cv_pdf = _make_text_pdf(_SAMPLE_CV_TEXT)

    cv_40 = [f"CvSkill{i:02d}" for i in range(40)]
    llm_count = FakeLLM(
        structured_responses={
            CvExtraction: [CvExtraction(projects=["Dự án phân loại đánh giá"], skills=cv_40)]
        }
    )
    res_count = asyncio.run(
        build_candidate_input(
            jd_text=_VALID_JD,
            cv_bytes=cv_pdf,
            technical_language="vi",
            settings=settings,
            llm=llm_count,
        )
    )
    assert len(res_count.candidate.skills) == 30
    assert res_count.candidate.skills == cv_40[:30]

    cv_long = [f"CvLongSkill_{i:02d}_" + ("b" * 36) for i in range(25)]
    llm_chars = FakeLLM(
        structured_responses={
            CvExtraction: [CvExtraction(projects=["Dự án phân loại đánh giá"], skills=cv_long)]
        }
    )
    res_chars = asyncio.run(
        build_candidate_input(
            jd_text=_VALID_JD,
            cv_bytes=cv_pdf,
            technical_language="vi",
            settings=settings,
            llm=llm_chars,
        )
    )
    assert len(", ".join(res_chars.candidate.skills)) <= 1_000
    assert len(res_chars.candidate.skills) < len(cv_long)


def test_build_candidate_input_rejects_oversized_jd_before_redactor() -> None:
    """Kiểm độ dài thô trước khi chạy regex: JD quá dài bị chặn mà không gọi redactor/LLM."""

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
    llm = FakeLLM()
    cv_pdf = _make_text_pdf(_SAMPLE_CV_TEXT)

    with pytest.raises(InputValidationError):
        asyncio.run(
            build_candidate_input(
                jd_text="x" * (settings.jd_max_chars + 500),
                cv_bytes=cv_pdf,
                technical_language="vi",
                settings=settings,
                llm=llm,
                redactor=counting_redactor,
            )
        )

    assert counting_redactor.call_count == 0
    assert llm.calls == []


def test_build_candidate_input_scan_cv_propagates_cv_no_text_layer() -> None:
    """CV dạng ảnh scan lan truyền CvNoTextLayerError và không gọi LLM."""
    settings = Settings(_env_file=None)
    llm = FakeLLM()

    with pytest.raises(CvNoTextLayerError):
        asyncio.run(
            build_candidate_input(
                jd_text=_VALID_JD,
                cv_bytes=_make_image_only_pdf(),
                cv_filename="scan.pdf",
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
            jd_text=_VALID_JD,
            cv_bytes=cv_pdf,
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
        "CANARY_CV_SECRET_TEXT",
        "canary.log@example.com",
        "Nguyễn Văn CanaryLog",
    )
    cv_pdf = _make_text_pdf(
        "CANARY_CV_SECRET_TEXT Nguyễn Văn CanaryLog built a PyTorch RAG system for internal docs, "
        "with hybrid BM25 and dense retrieval, served by FastAPI in Docker."
    )
    llm = FakeLLM(
        structured_responses={
            CvExtraction: [
                CvExtraction(
                    projects=["Xây dựng hệ thống hỏi đáp tài liệu nội bộ bằng PyTorch"],
                    skills=["PyTorch", "RAG"],
                )
            ]
        }
    )

    with caplog.at_level(logging.INFO):
        asyncio.run(
            build_candidate_input(
                jd_text=(
                    "CANARY_JD_SECRET_TEXT Tuyển thực tập sinh AI/ML biết PyTorch, RAG, "
                    "liên hệ canary.log@example.com để ứng tuyển ngay."
                ),
                cv_bytes=cv_pdf,
                technical_language="vi",
                settings=settings,
                llm=llm,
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
    cv_pdf = _make_text_pdf(_SAMPLE_CV_TEXT)

    llm_mixed = FakeLLM(
        structured_responses={
            CvExtraction: [
                CvExtraction(
                    projects=["Hệ thống tìm kiếm tài liệu bằng LangChain và FAISS"],
                    skills=["PyTorch", "Nguyễn Văn An", "an@example.com", "FastAPI"],
                )
            ]
        }
    )
    res_mixed = asyncio.run(
        build_candidate_input(
            jd_text=_VALID_JD,
            cv_bytes=cv_pdf,
            technical_language="vi",
            settings=settings,
            llm=llm_mixed,
        )
    )
    assert res_mixed.candidate.skills == ["PyTorch", "FastAPI"]
    for leaked in ("Nguyễn Văn An", "[NAME]", "an@example.com", "[EMAIL]"):
        assert leaked not in res_mixed.candidate.skills

    llm_only_pii = FakeLLM(
        structured_responses={
            CvExtraction: [
                CvExtraction(
                    projects=["Hệ thống tìm kiếm tài liệu bằng LangChain và FAISS"],
                    skills=["Nguyễn Văn An", "Trần Bình"],
                )
            ]
        }
    )
    res_only_pii = asyncio.run(
        build_candidate_input(
            jd_text=_VALID_JD,
            cv_bytes=cv_pdf,
            technical_language="vi",
            settings=settings,
            llm=llm_only_pii,
        )
    )
    assert res_only_pii.candidate.skills == []


def test_build_candidate_input_rejects_phone_only_jd_after_redaction_before_llm() -> None:
    """JD toàn số điện thoại bị rút ngắn dưới ngưỡng sau ẩn PII bị chặn trước khi gọi LLM."""
    settings = Settings(_env_file=None)
    llm = FakeLLM()
    cv_pdf = _make_text_pdf(_SAMPLE_CV_TEXT)
    phone_only_jd = "0912345678 " * 6

    with pytest.raises(InputValidationError) as exc_info:
        asyncio.run(
            build_candidate_input(
                jd_text=phone_only_jd,
                cv_bytes=cv_pdf,
                cv_filename="resume.pdf",
                technical_language="vi",
                settings=settings,
                llm=llm,
            )
        )

    assert exc_info.value.code == "jd_too_short"
    assert exc_info.value.http_status == 400
    assert llm.calls == []


def test_build_candidate_input_rejects_jd_expanded_over_max_after_redaction_before_llm() -> None:
    """JD bị kéo dài vượt trần sau khi thay email bằng [EMAIL] bị chặn trước khi gọi LLM."""
    settings = Settings(_env_file=None, jd_min_chars=50, jd_max_chars=100)
    llm = FakeLLM()
    cv_pdf = _make_text_pdf(_SAMPLE_CV_TEXT)
    email_heavy_jd = "a@b.co " * 14

    with pytest.raises(InputValidationError) as exc_info:
        asyncio.run(
            build_candidate_input(
                jd_text=email_heavy_jd,
                cv_bytes=cv_pdf,
                cv_filename="resume.pdf",
                technical_language="vi",
                settings=settings,
                llm=llm,
            )
        )

    assert exc_info.value.code == "jd_too_long"
    assert exc_info.value.http_status == 400
    assert llm.calls == []


def test_build_candidate_input_hr_language_default_and_explicit() -> None:
    """build_candidate_input mặc định hr_language='en' và truyền đúng giá trị chỉ định."""
    settings = Settings(_env_file=None)
    cv_pdf = _make_text_pdf(_SAMPLE_CV_TEXT)
    llm = FakeLLM(
        structured_responses={
            CvExtraction: [
                CvExtraction(
                    projects=["Hệ thống hỏi đáp tài liệu bằng PyTorch và FAISS"],
                    skills=["PyTorch", "FAISS"],
                ),
                CvExtraction(
                    projects=["Hệ thống hỏi đáp tài liệu bằng PyTorch và FAISS"],
                    skills=["PyTorch", "FAISS"],
                ),
            ]
        }
    )

    default_res = asyncio.run(
        build_candidate_input(
            jd_text=_VALID_JD,
            cv_bytes=cv_pdf,
            cv_filename="resume.pdf",
            technical_language="vi",
            settings=settings,
            llm=llm,
        )
    )
    assert default_res.candidate.hr_language == "en"
    assert default_res.candidate.technical_language == "vi"

    explicit_res = asyncio.run(
        build_candidate_input(
            jd_text=_VALID_JD,
            cv_bytes=cv_pdf,
            cv_filename="resume.pdf",
            technical_language="en",
            hr_language="vi",
            settings=settings,
            llm=llm,
        )
    )
    assert explicit_res.candidate.technical_language == "en"
    assert explicit_res.candidate.hr_language == "vi"
