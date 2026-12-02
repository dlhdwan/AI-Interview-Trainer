"""Port STT: hợp đồng chung cho mọi adapter chuyển giọng nói thành văn bản.

Hợp đồng cho mọi adapter:
- Audio chỉ nằm trong RAM: không ghi đĩa (kể cả file tạm), không log, không giữ tham chiếu
  sau khi trả kết quả.
- Kết quả là văn bản THÔ, chưa ẩn PII. Nơi gọi phải ẩn PII ngay (qua `src/intake/voice.py`)
  trước khi dùng văn bản này ở bất kỳ đâu.
- Lỗi provider hoặc timeout raise `ExternalProviderError`; audio không dùng được (quá nhỏ, quá
  lớn, sai định dạng, quá ngắn, không có lời nói) raise `InputValidationError`.
- Không log nội dung transcript hay prompt; chỉ log tên model và số liệu kỹ thuật.

File này không import `src.schemas.*`.
"""

from dataclasses import dataclass
from typing import Literal, Protocol

from src.core.errors import InputValidationError

AudioFormat = Literal["webm", "ogg", "mp4", "wav", "mp3", "flac"]
SttLanguage = Literal["en", "vi"]


@dataclass(frozen=True)
class SttSegment:
    """Một đoạn lời nói có mốc thời gian (văn bản thô)."""

    start_s: float
    end_s: float
    text: str


@dataclass(frozen=True)
class SttResult:
    """Kết quả nhận dạng giọng nói. `text` là văn bản thô, chưa ẩn PII."""

    text: str
    language: str | None
    duration_s: float | None
    segments: tuple[SttSegment, ...]
    model_id: str


class SpeechToText(Protocol):
    """Chuyển audio một câu trả lời thành văn bản (bất đồng bộ)."""

    @property
    def provider(self) -> str:
        """Tên provider (ví dụ `groq`, `fake`)."""
        ...

    async def transcribe(
        self,
        audio: bytes,
        *,
        language: SttLanguage,
        prompt: str | None = None,
    ) -> SttResult:
        """Nhận dạng `audio`; `prompt` là glossary thuật ngữ gợi ý cho bộ nhận dạng."""
        ...


def sniff_audio_format(audio: bytes) -> AudioFormat | None:
    """Đoán định dạng audio từ magic bytes ở đầu dữ liệu; không nhận ra thì trả `None`."""
    if audio[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if audio[:4] == b"OggS":
        return "ogg"
    if audio[4:8] == b"ftyp":
        return "mp4"
    if audio[:4] == b"RIFF" and audio[8:12] == b"WAVE":
        return "wav"
    if audio[:4] == b"fLaC":
        return "flac"
    if audio[:3] == b"ID3":
        return "mp3"
    if len(audio) >= 2 and audio[0] == 0xFF and (audio[1] & 0xE0) == 0xE0:
        return "mp3"
    return None


def validate_audio(audio: bytes, *, min_bytes: int, max_bytes: int) -> AudioFormat:
    """Kiểm tra kích thước và định dạng audio, trả về định dạng đã nhận ra."""
    size = len(audio)
    if size < min_bytes:
        raise InputValidationError(
            "Đoạn ghi âm quá ngắn hoặc rỗng, hãy ghi âm lại.", code="audio_too_small"
        )
    if size > max_bytes:
        raise InputValidationError(
            f"Đoạn ghi âm vượt quá giới hạn {max_bytes // 1024} KB, hãy trả lời ngắn hơn.",
            code="audio_too_large",
        )
    audio_format = sniff_audio_format(audio)
    if audio_format is None:
        raise InputValidationError(
            "Định dạng ghi âm không được hỗ trợ (cần webm, ogg, mp4, wav, mp3 hoặc flac).",
            code="audio_unsupported_format",
        )
    return audio_format
