"""Luồng nhập liệu hợp nhất: kiểm tra, ẩn PII, trích CV rồi dựng `CandidateInput`.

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
from src.core.errors import ConfigurationError, InputValidationError
from src.core.logging import get_logger
from src.intake.cv_extractor import extract_cv_profile
from src.intake.cv_parser import extract_cv_text
from src.intake.pii_redactor import PiiLabel, PiiRedactor, get_default_redactor, has_only_labels
from src.intake.validators import check_answer, check_text_field, parse_skills
from src.ports.llm import LLMClient
from src.schemas.public import CandidateInput, Language

logger: logging.Logger = get_logger(__name__)

_MAX_SKILLS: Final = 30
_MAX_SKILLS_CHARS: Final = 1000  # khớp CandidateInput
_RAW_SKILLS_FACTOR: Final = 2  # văn bản thô có thể dài hơn bản ghép bằng ", "


@dataclass(frozen=True)
class IntakeResult:
    """Kết quả nhập liệu: đầu vào ứng viên đã ẩn PII, không giữ bytes CV."""

    candidate: CandidateInput
    redaction_counts: Mapping[PiiLabel, int]  # tổng mọi ô, chỉ để hiển thị cục bộ, không log
    cv_used: bool


def _merge_skills(user_skills: list[str], cv_skills: list[str], *, max_chars: int) -> list[str]:
    """Skills người dùng đứng trước, rồi skill từ CV; khử trùng, cắt theo số mục và tổng ký tự."""
    merged = list(user_skills)
    seen = {skill.casefold() for skill in merged}
    total = len(", ".join(merged))
    for skill in cv_skills:
        key = skill.casefold()
        if key in seen:
            continue
        added = len(skill) + (2 if merged else 0)
        if len(merged) >= _MAX_SKILLS or total + added > max_chars:
            continue
        seen.add(key)
        merged.append(skill)
        total += added
    return merged


def _failed_fields(exc: ValidationError) -> str:
    """Tên các trường lỗi (không lấy `input` trong lỗi để khỏi lộ nội dung)."""
    names = sorted({str(error["loc"][0]) for error in exc.errors() if error["loc"]})
    return ", ".join(names) or "không rõ"


def _build_candidate(
    *,
    jd: str,
    pitch: str,
    skills: list[str],
    cv_projects: list[str],
    technical_language: Language,
) -> CandidateInput:
    try:
        return CandidateInput(
            jd_text=jd,
            project_pitch=pitch,
            skills=skills,
            cv_projects=cv_projects,
            technical_language=technical_language,
        )
    except ValidationError as exc:
        raise InputValidationError(
            f"Đầu vào không hợp lệ ở trường: {_failed_fields(exc)}.", code="intake_invalid"
        ) from None


@dataclass(frozen=True)
class _TextStage:
    """Kết quả bước kiểm tra và ẩn PII các ô văn bản (jd, pitch, skills)."""

    jd: str
    pitch: str
    user_skills: list[str]
    skills_cap: int
    active: PiiRedactor
    counts: Counter[PiiLabel]


def _redact_text_fields(
    *,
    jd_text: str,
    project_pitch: str,
    skills_text: str | None,
    settings: Settings,
    redactor: PiiRedactor | None,
) -> _TextStage:
    """Kiểm độ dài rồi ẩn PII jd, pitch, skills (đồng bộ, CPU: nơi gọi chạy ở thread riêng)."""
    # Kiểm độ dài thô trước khi chạy regex để chặn đầu vào khổng lồ.
    jd_raw = check_text_field(
        "jd", jd_text, min_chars=settings.jd_min_chars, max_chars=settings.jd_max_chars
    )
    pitch_raw = check_text_field(
        "project_pitch",
        project_pitch,
        min_chars=settings.pitch_min_chars,
        max_chars=settings.pitch_max_chars,
    )
    skills_raw = check_text_field(
        "skills",
        skills_text,
        min_chars=0,
        max_chars=settings.skills_max_chars * _RAW_SKILLS_FACTOR,
    )

    skills_cap = min(settings.skills_max_chars, _MAX_SKILLS_CHARS)
    counts: Counter[PiiLabel] = Counter()
    base = redactor or get_default_redactor()
    skills_result = base.redact(skills_raw)
    counts.update(skills_result.counts)
    # Skill chỉ còn nhãn sau khi ẩn (`[NAME]`...) là rác: bỏ, không cho vào protected_terms.
    user_skills = [
        skill
        for skill in parse_skills(skills_result.text, max_total_chars=skills_cap)
        if not has_only_labels(skill)
    ]
    active = redactor or (PiiRedactor(protected_terms=user_skills) if user_skills else base)

    jd_result = active.redact(jd_raw)
    pitch_result = active.redact(pitch_raw)
    counts.update(jd_result.counts)
    counts.update(pitch_result.counts)
    return _TextStage(
        jd=jd_result.text,
        pitch=pitch_result.text,
        user_skills=user_skills,
        skills_cap=skills_cap,
        active=active,
        counts=counts,
    )


async def build_candidate_input(
    *,
    jd_text: str,
    project_pitch: str,
    skills_text: str | None,
    cv_pdf: bytes | None,
    technical_language: Language,
    settings: Settings,
    llm: LLMClient | None = None,
    redactor: PiiRedactor | None = None,
) -> IntakeResult:
    """Kiểm tra và ẩn PII toàn bộ đầu vào ứng viên, trả `CandidateInput` an toàn cho Agent 1."""
    started = time.perf_counter()
    if cv_pdf is not None and llm is None:
        raise ConfigurationError("Cần cấu hình LLM (vai extractor) để đọc CV.")

    # Regex ẩn PII và đọc PDF là việc CPU đồng bộ: chạy ở thread riêng để không chặn event loop.
    stage = await asyncio.to_thread(
        _redact_text_fields,
        jd_text=jd_text,
        project_pitch=project_pitch,
        skills_text=skills_text,
        settings=settings,
        redactor=redactor,
    )
    active, counts = stage.active, stage.counts

    cv_projects: list[str] = []
    cv_skills: list[str] = []
    if cv_pdf is not None and llm is not None:
        cv_text = await asyncio.to_thread(
            extract_cv_text,
            cv_pdf,
            max_bytes=settings.cv_max_bytes,
            max_pages=settings.cv_max_pages,
            max_chars=settings.cv_text_max_chars,
            min_text_chars=settings.cv_min_text_chars,
        )
        cv_result = await asyncio.to_thread(active.redact, cv_text, source="cv")
        counts.update(cv_result.counts)
        profile = await extract_cv_profile(cv_result.text, llm, redactor=active)
        cv_projects, cv_skills = profile.projects, profile.skills

    candidate = _build_candidate(
        jd=stage.jd,
        pitch=stage.pitch,
        skills=_merge_skills(stage.user_skills, cv_skills, max_chars=stage.skills_cap),
        cv_projects=cv_projects,
        technical_language=technical_language,
    )
    logger.info(
        "intake",
        extra={"event": "intake", "latency_ms": int((time.perf_counter() - started) * 1000)},
    )
    return IntakeResult(
        candidate=candidate, redaction_counts=dict(counts), cv_used=cv_pdf is not None
    )


def redact_answer(text: str, *, settings: Settings, redactor: PiiRedactor | None = None) -> str:
    """Kiểm tra độ dài rồi ẩn PII trong một câu trả lời (gõ phím hoặc transcript STT)."""
    checked = check_answer(text, max_chars=settings.answer_max_chars)
    return (redactor or get_default_redactor()).redact(checked, source="answer").text
