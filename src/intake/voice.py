"""Cửa nhận dạng giọng nói: gọi STT rồi ẩn PII ngay, chỉ giữ văn bản đã ẩn và số liệu thời gian.

Văn bản từng đoạn của STT bị bỏ hoàn toàn (chỉ giữ mốc thời gian và số từ), để một cái tên bị
tách qua hai đoạn không lọt qua bộ ẩn PII. Audio chỉ đi qua hàm này trong RAM, không được giữ lại.
"""

from dataclasses import dataclass

from src.core.config import Settings
from src.intake.pii_redactor import PiiRedactor
from src.intake.pipeline import redact_answer
from src.ports.stt import SpeechToText, SttLanguage


@dataclass(frozen=True)
class SegmentTiming:
    """Thời điểm bắt đầu, kết thúc và số từ của một đoạn lời nói (không có nội dung)."""

    start_s: float
    end_s: float
    word_count: int


@dataclass(frozen=True)
class RedactedTranscription:
    """Transcript đã ẩn PII kèm thời lượng và nhịp nói theo từng đoạn."""

    text: str  # đã ẩn PII
    duration_s: float | None
    segments: tuple[SegmentTiming, ...]
    model_id: str


async def transcribe_answer(
    stt: SpeechToText,
    audio: bytes,
    *,
    language: SttLanguage,
    glossary: str | None,
    settings: Settings,
    redactor: PiiRedactor | None = None,
) -> RedactedTranscription:
    """Nhận dạng một câu trả lời bằng giọng nói và trả transcript đã ẩn PII."""
    result = await stt.transcribe(audio, language=language, prompt=glossary or None)
    text = redact_answer(result.text, settings=settings, redactor=redactor)
    timings = tuple(
        SegmentTiming(
            start_s=segment.start_s,
            end_s=segment.end_s,
            word_count=len(segment.text.split()),
        )
        for segment in result.segments
    )
    return RedactedTranscription(
        text=text,
        duration_s=result.duration_s,
        segments=timings,
        model_id=result.model_id,
    )
