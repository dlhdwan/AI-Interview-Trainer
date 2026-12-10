"""Luồng nhập liệu hợp nhất: kiểm tra, ẩn PII, trích CV rồi dựng `CandidateInput`.

Đầu vào ứng viên chỉ gồm JD và CV (PDF, DOCX hoặc LaTeX); dự án và kỹ năng lấy hết từ CV.
Đây là cửa duy nhất của dữ liệu người dùng. Chỉ log một sự kiện `intake` với độ trễ;
không log số lần ẩn hay bất kỳ nội dung nào.
"""

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from pydantic import ValidationError

from src.core.config import Settings
from src.core.errors import CvInputError, InputValidationError
from src.core.logging import get_logger
from src.intake.cv_extractor import extract_cv_profile
from src.intake.cv_parser import extract_cv_text
from src.intake.pii_redactor import PiiLabel, PiiRedactor, get_default_redactor
from src.intake.validators import check_answer, check_text_field
from src.ports.llm import LLMClient
from src.schemas.public import CandidateInput, Language

logger: logging.Logger = get_logger(__name__)

_MAX_SKILLS: Final = 30
_MAX_SKILLS_CHARS: Final = 1000  # khớp CandidateInput
_CV_REQUIRED_MESSAGE: Final = "Bạn cần tải lên CV (PDF, Word .docx hoặc LaTeX .tex)."
_NO_PROJECTS_MESSAGE: Final = (
    "Không tìm thấy dự án kỹ thuật nào trong CV, hãy bổ sung mục Projects rồi gửi lại."
)


@dataclass(frozen=True)
class IntakeResult:
    """Kết quả nhập liệu: đầu vào ứng viên đã ẩn PII, không giữ bytes CV."""

    candidate: CandidateInput
    redaction_counts: Mapping[PiiLabel, int]  # tổng mọi ô, chỉ để hiển thị cục bộ, không log


def _cap_skills(skills: list[str]) -> list[str]:
    """Cắt skill từ CV theo số mục và tổng ký tự (ghép bằng ', ') mà `CandidateInput` cho phép."""
    kept: list[str] = []
    total = 0
    for skill in skills:
        added = len(skill) + (2 if kept else 0)
        if len(kept) >= _MAX_SKILLS or total + added > _MAX_SKILLS_CHARS:
            break
        kept.append(skill)
        total += added
    return kept


def _failed_fields(exc: ValidationError) -> str:
    """Tên các trường lỗi (không lấy `input` trong lỗi để khỏi lộ nội dung)."""
    names = sorted({str(error["loc"][0]) for error in exc.errors() if error["loc"]})
    return ", ".join(names) or "không rõ"


def _build_candidate(
    *,
    jd: str,
    skills: list[str],
    cv_projects: list[str],
    technical_language: Language,
    hr_language: Language,
) -> CandidateInput:
    try:
        return CandidateInput(
            jd_text=jd,
            skills=skills,
            cv_projects=cv_projects,
            technical_language=technical_language,
            hr_language=hr_language,
        )
    except ValidationError as exc:
        raise InputValidationError(
            f"Đầu vào không hợp lệ ở trường: {_failed_fields(exc)}.", code="intake_invalid"
        ) from None


@dataclass(frozen=True)
class _RedactedInputs:
    """JD và text CV đã kiểm tra, đã ẩn PII; `active` là bộ ẩn PII dùng lại cho đầu ra LLM."""

    jd: str
    cv_text: str
    active: PiiRedactor
    counts: Counter[PiiLabel]


def _read_and_redact(
    *,
    jd_text: str,
    cv_bytes: bytes,
    cv_filename: str | None,
    settings: Settings,
    redactor: PiiRedactor | None,
) -> _RedactedInputs:
    """Kiểm JD, đọc text CV rồi ẩn PII cả hai (đồng bộ, CPU: nơi gọi chạy ở thread riêng)."""
    # Kiểm độ dài thô trước khi chạy regex để chặn đầu vào khổng lồ.
    jd_raw = check_text_field(
        "jd", jd_text, min_chars=settings.jd_min_chars, max_chars=settings.jd_max_chars
    )
    cv_raw = extract_cv_text(
        cv_bytes,
        max_bytes=settings.cv_max_bytes,
        max_pages=settings.cv_max_pages,
        max_chars=settings.cv_text_max_chars,
        min_text_chars=settings.cv_min_text_chars,
        filename=cv_filename,
        docx_max_unpacked_bytes=settings.cv_docx_max_unpacked_bytes,
        docx_max_entries=settings.cv_docx_max_entries,
    )
    active = redactor or get_default_redactor()
    jd_result = active.redact(jd_raw)
    # Ẩn PII làm JD ngắn đi (số điện thoại → [PHONE]) hoặc dài ra (email → [EMAIL]): kiểm lại
    # độ dài ở đây, TRƯỚC khi gọi LLM, để không tốn lượt LLM rồi mới hỏng ở `CandidateInput`.
    jd_redacted = check_text_field(
        "jd", jd_result.text, min_chars=settings.jd_min_chars, max_chars=settings.jd_max_chars
    )
    cv_result = active.redact(cv_raw, source="cv")
    counts: Counter[PiiLabel] = Counter()
    counts.update(jd_result.counts)
    counts.update(cv_result.counts)
    return _RedactedInputs(jd=jd_redacted, cv_text=cv_result.text, active=active, counts=counts)


async def build_candidate_input(
    *,
    jd_text: str,
    cv_bytes: bytes | None,
    technical_language: Language,
    settings: Settings,
    llm: LLMClient,
    hr_language: Language = "en",
    cv_filename: str | None = None,
    redactor: PiiRedactor | None = None,
) -> IntakeResult:
    """Kiểm tra và ẩn PII JD + CV, trích dự án/kỹ năng từ CV, trả `CandidateInput` cho Agent 1.

    Thứ tự bắt buộc: đọc text CV, ẩn PII, rồi mới gọi LLM vai extractor, sau đó hậu kiểm.
    CV thiếu, không đọc được hoặc không có dự án thì raise `CvInputError` (HTTP 422, ứng viên
    gửi lại được); lỗi LLM tạm thời vẫn là `ExternalProviderError`.
    """
    started = time.perf_counter()
    if not cv_bytes:
        raise CvInputError(_CV_REQUIRED_MESSAGE, code="cv_required")

    # Regex ẩn PII và đọc file CV là việc CPU đồng bộ: chạy ở thread riêng để không chặn event loop.
    stage = await asyncio.to_thread(
        _read_and_redact,
        jd_text=jd_text,
        cv_bytes=cv_bytes,
        cv_filename=cv_filename,
        settings=settings,
        redactor=redactor,
    )
    profile = await extract_cv_profile(stage.cv_text, llm, redactor=stage.active)
    if not profile.projects:
        raise CvInputError(_NO_PROJECTS_MESSAGE, code="cv_no_projects")

    candidate = _build_candidate(
        jd=stage.jd,
        skills=_cap_skills(profile.skills),
        cv_projects=profile.projects,
        technical_language=technical_language,
        hr_language=hr_language,
    )
    logger.info(
        "intake",
        extra={"event": "intake", "latency_ms": int((time.perf_counter() - started) * 1000)},
    )
    return IntakeResult(candidate=candidate, redaction_counts=dict(stage.counts))


def redact_answer(text: str, *, settings: Settings, redactor: PiiRedactor | None = None) -> str:
    """Kiểm tra độ dài rồi ẩn PII trong một câu trả lời (gõ phím hoặc transcript STT)."""
    checked = check_answer(text, max_chars=settings.answer_max_chars)
    return (redactor or get_default_redactor()).redact(checked, source="answer").text
