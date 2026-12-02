"""Cửa nhận dạng giọng nói: gọi STT rồi ẩn PII ngay, chỉ giữ văn bản đã ẩn và số liệu thời gian.

Văn bản từng đoạn của STT bị bỏ hoàn toàn (chỉ giữ mốc thời gian và số từ), để một cái tên bị
tách qua hai đoạn không lọt qua bộ ẩn PII. Audio chỉ đi qua hàm này trong RAM, không được giữ lại.

`wav_duration_seconds` là cổng kiểm audio của API: chỉ nhận WAV PCM 16-bit mono và tính thời
lượng từ header, để từ chối đoạn quá ngắn hoặc quá dài TRƯỚC khi gọi (và tốn tiền) nhà cung
cấp STT. Không tin `Content-Type` do client gửi.
"""

import asyncio
import struct
from dataclasses import dataclass
from typing import Final

from src.core.config import Settings
from src.core.errors import InputValidationError
from src.intake.pii_redactor import PiiRedactor
from src.intake.pipeline import redact_answer
from src.ports.stt import SpeechToText, SttLanguage

_WAV_FORMAT_PCM: Final = 1
_WAV_CHANNELS: Final = 1
_WAV_BITS: Final = 16
_WAV_BYTES_PER_SAMPLE: Final = _WAV_BITS // 8 * _WAV_CHANNELS
_WAV_MIN_RATE: Final = 8_000
_WAV_MAX_RATE: Final = 48_000
_WAV_MIN_FMT_SIZE: Final = 16
_RIFF_HEADER_SIZE: Final = 12
_CHUNK_HEADER_SIZE: Final = 8
# Chunk phụ (LIST...) nằm sau phần âm thanh được chấp nhận trong giới hạn này; thừa nhiều hơn
# thì coi là header khai thấp để lách giới hạn thời lượng.
_WAV_MAX_TRAILING_BYTES: Final = 4_096
# Số chunk tối đa được duyệt (tính cả `fmt ` và `data`): chặn file toàn chunk rỗng làm vòng lặp
# chạy lâu trên event loop.
_WAV_MAX_CHUNKS: Final = 16
_UNSUPPORTED_MESSAGE: Final = (
    "Chỉ nhận ghi âm WAV PCM 16-bit mono (tần số lấy mẫu từ 8000 đến 48000 Hz)."
)
_UNSUPPORTED_CODE: Final = "audio_unsupported_format"


def _unsupported() -> InputValidationError:
    return InputValidationError(_UNSUPPORTED_MESSAGE, code=_UNSUPPORTED_CODE, http_status=415)


def _invalid() -> InputValidationError:
    return InputValidationError("File ghi âm WAV bị hỏng hoặc không đầy đủ.", code="audio_invalid")


def _parse_fmt(body: bytes) -> int:
    """Kiểm chunk `fmt ` là PCM 16-bit mono và trả tần số lấy mẫu."""
    if len(body) < _WAV_MIN_FMT_SIZE:
        raise _invalid()
    audio_format, channels, rate, _byte_rate, block_align, bits = struct.unpack_from(
        "<HHIIHH", body
    )
    if (
        audio_format != _WAV_FORMAT_PCM
        or channels != _WAV_CHANNELS
        or bits != _WAV_BITS
        or block_align != _WAV_BYTES_PER_SAMPLE
        or not _WAV_MIN_RATE <= rate <= _WAV_MAX_RATE
    ):
        raise _unsupported()
    return rate


def _scan_wav(audio: bytes) -> tuple[int, int, int]:
    """Duyệt các chunk RIFF; trả `(sample_rate, data_start, data_size)` hoặc raise."""
    if len(audio) < _RIFF_HEADER_SIZE or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise _unsupported()
    rate: int | None = None
    pos = _RIFF_HEADER_SIZE
    scanned = 0
    while pos + _CHUNK_HEADER_SIZE <= len(audio):
        scanned += 1
        if scanned > _WAV_MAX_CHUNKS:
            raise _invalid()  # quá nhiều chunk mà chưa gặp `data`
        chunk_id = audio[pos : pos + 4]
        (size,) = struct.unpack_from("<I", audio, pos + 4)
        body_start = pos + _CHUNK_HEADER_SIZE
        if chunk_id == b"data":
            if rate is None:
                raise _invalid()  # `data` đứng trước `fmt `: không xác định được tần số
            return rate, body_start, size
        if body_start + size > len(audio):
            raise _invalid()
        if chunk_id == b"fmt ":
            rate = _parse_fmt(audio[body_start : body_start + size])
        pos = body_start + size + (size & 1)  # chunk căn chẵn byte
    raise _invalid()


def wav_duration_seconds(audio: bytes, *, settings: Settings) -> float:
    """Kiểm audio là WAV PCM 16-bit mono và trả thời lượng (giây) tính từ header.

    Raise `InputValidationError`: `audio_unsupported_format` (415) nếu không phải WAV PCM 16-bit
    mono hoặc tần số ngoài 8000 đến 48000 Hz; `audio_invalid` (400) nếu file hỏng, cụt hoặc
    thừa dữ liệu; `audio_too_short` / `audio_too_long` (400) nếu ngoài khoảng thời lượng cho
    phép. Mọi lỗi đều xảy ra trước khi gọi nhà cung cấp STT.
    """
    rate, data_start, declared = _scan_wav(audio)
    available = len(audio) - data_start
    if declared > available:
        raise _invalid()  # header khai nhiều hơn dữ liệu thật (file cụt)
    if available - declared > _WAV_MAX_TRAILING_BYTES:
        raise _invalid()  # header khai ít hơn dữ liệu thật
    duration = declared / (rate * _WAV_BYTES_PER_SAMPLE)
    if duration < settings.stt_min_duration_seconds:
        raise InputValidationError(
            "Đoạn ghi âm quá ngắn, hãy trả lời dài hơn.", code="audio_too_short"
        )
    if duration > settings.stt_max_duration_seconds:
        raise InputValidationError(
            f"Đoạn ghi âm dài quá {settings.stt_max_duration_seconds:g} giây, "
            "hãy trả lời ngắn gọn hơn.",
            code="audio_too_long",
        )
    return duration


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
    require_wav: bool = True,
) -> RedactedTranscription:
    """Nhận dạng một câu trả lời bằng giọng nói và trả transcript đã ẩn PII.

    Mặc định audio phải là WAV PCM 16-bit mono và đủ độ dài (`wav_duration_seconds`); sai thì
    raise `InputValidationError` TRƯỚC khi gọi nhà cung cấp STT. `require_wav=False` chỉ dành cho
    công cụ dòng lệnh chạy thử của lập trình viên (nhận mọi định dạng STT hỗ trợ); API không dùng.
    """
    if require_wav:
        wav_duration_seconds(audio, settings=settings)
    result = await stt.transcribe(audio, language=language, prompt=glossary or None)
    # Regex ẩn PII là việc CPU đồng bộ: chạy ở thread riêng để không chặn event loop.
    text = await asyncio.to_thread(redact_answer, result.text, settings=settings, redactor=redactor)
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
