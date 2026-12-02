"""Glossary thuật ngữ kỹ thuật làm prompt cho STT (Whisper), giúp nghe đúng tên công nghệ.

Chỉ nhận `CandidateInput` (đã ẩn PII), tuyệt đối không nhận rubric hay dữ liệu từ Agent 1:
glossary mà chứa key/bẫy của rubric sẽ làm lộ đáp án sang đường audio.
"""

import math

from src.intake.tech_terms import find_tech_terms
from src.schemas.public import CandidateInput

_SEPARATOR = ", "


def estimate_whisper_tokens(text: str) -> int:
    """Ước lượng bảo thủ số token Whisper: `ceil(số byte UTF-8 / 3)` (không dùng tokenizer thật)."""
    return math.ceil(len(text.encode("utf-8")) / 3)


def trim_glossary(terms_or_text: str, *, max_tokens: int) -> str:
    """Bỏ bớt thuật ngữ cuối (ngăn bởi dấu phẩy) cho tới khi vừa `max_tokens`, không cắt giữa từ."""
    terms = [item.strip() for item in terms_or_text.split(",") if item.strip()]
    while terms and estimate_whisper_tokens(_SEPARATOR.join(terms)) > max_tokens:
        terms.pop()
    return _SEPARATOR.join(terms)


def build_stt_glossary(candidate: CandidateInput, *, max_tokens: int) -> str:
    """Dựng glossary theo ưu tiên: skills, rồi thuật ngữ trong Pitch, cv_projects, JD."""
    ordered: list[str] = [skill for skill in candidate.skills if "[" not in skill]
    ordered.extend(find_tech_terms(candidate.project_pitch))
    ordered.extend(find_tech_terms("\n".join(candidate.cv_projects)))
    ordered.extend(find_tech_terms(candidate.jd_text))

    seen: set[str] = set()
    unique: list[str] = []
    for term in ordered:
        folded = term.casefold()
        # Dấu phẩy trong một thuật ngữ sẽ làm hỏng việc cắt theo phần tử, nên bỏ qua.
        if folded in seen or "," in term:
            continue
        seen.add(folded)
        unique.append(term)
    return trim_glossary(_SEPARATOR.join(unique), max_tokens=max_tokens)
