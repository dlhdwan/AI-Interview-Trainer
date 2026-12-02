"""Adapter STT dùng Groq Whisper (`SpeechToText` của `src/ports/stt.py`).

Phiên bản SDK đã kiểm bằng `inspect` khi viết adapter: `groq` 1.7.0 (httpx 0.28.1).
Đã xác nhận:
- `AsyncGroq(api_key=, timeout=<giây>, max_retries=<n>)`; SDK tự retry 408/409/429/5xx và lỗi
  kết nối, adapter chỉ map lỗi.
- `client.audio.transcriptions.create(file=(tên, bytes), model=, language=, prompt=,
  response_format="verbose_json", temperature=, timestamp_granularities=["segment"])`.
- Kiểu trả về `Transcription` chỉ khai báo `text`, nhưng cho phép trường thừa (`extra="allow"`)
  nên `duration`, `language`, `segments` đọc qua `getattr` hoặc dict, không dựa vào kiểu khai báo.
- Lớp lỗi: `APITimeoutError` (con của `APIConnectionError`), `RateLimitError`,
  `AuthenticationError`, `PermissionDeniedError`, `BadRequestError`, `APIStatusError`.

Audio chỉ nằm trong RAM (truyền thẳng bytes cho SDK), không ghi đĩa, không log. Log chỉ có tên
model, độ trễ và mã lỗi. Kết quả là văn bản thô: nơi gọi phải ẩn PII (`src/intake/voice.py`).
"""

import time
from typing import Any

import groq

from src.core.config import Settings
from src.core.errors import ConfigurationError, ExternalProviderError, InputValidationError
from src.core.logging import get_logger
from src.intake.glossary import trim_glossary
from src.ports.stt import SttLanguage, SttResult, SttSegment, validate_audio

logger = get_logger(__name__)

_ERROR_MESSAGES: dict[str, str] = {
    "stt_timeout": "Dịch vụ nhận dạng giọng nói (groq) quá thời gian chờ.",
    "stt_rate_limited": "Dịch vụ nhận dạng giọng nói (groq) đang bị giới hạn lượt gọi.",
    "stt_auth_error": "Dịch vụ nhận dạng giọng nói (groq) từ chối khóa API.",
    "stt_bad_request": "Dịch vụ nhận dạng giọng nói (groq) từ chối yêu cầu.",
    "stt_provider_error": "Dịch vụ nhận dạng giọng nói (groq) gặp lỗi.",
}


def _read(obj: Any, name: str) -> Any:
    """Đọc trường của phản hồi theo cả dạng thuộc tính lẫn dict (trường thừa của verbose_json)."""
    if isinstance(obj, dict):
        return obj.get(name)
    value = getattr(obj, name, None)
    if value is None:
        extra = getattr(obj, "model_extra", None)
        if isinstance(extra, dict):
            return extra.get(name)
    return value


def _to_segments(raw_segments: Any) -> tuple[SttSegment, ...]:
    """Chuyển danh sách đoạn của verbose_json sang `SttSegment`, bỏ đoạn thiếu mốc thời gian."""
    segments: list[SttSegment] = []
    for raw in raw_segments or ():
        start = _read(raw, "start")
        end = _read(raw, "end")
        if start is None or end is None:
            continue
        segments.append(
            SttSegment(start_s=float(start), end_s=float(end), text=str(_read(raw, "text") or ""))
        )
    return tuple(segments)


def _map_error(error: groq.APIError) -> str:
    """Map lỗi SDK Groq sang mã lỗi ổn định của dự án."""
    if isinstance(error, groq.APITimeoutError):
        return "stt_timeout"
    if isinstance(error, groq.RateLimitError):
        return "stt_rate_limited"
    if isinstance(error, groq.AuthenticationError | groq.PermissionDeniedError):
        return "stt_auth_error"
    if isinstance(error, groq.BadRequestError):
        return "stt_bad_request"
    return "stt_provider_error"


class GroqSpeechToText:
    """Nhận dạng giọng nói bằng Groq Whisper, không giữ state giữa các lời gọi."""

    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        if settings.stt_api_key is None:
            raise ConfigurationError("Thiếu STT_API_KEY cho nhà cung cấp STT 'groq'.")
        self._model = settings.stt_model
        self._min_bytes = settings.stt_min_audio_bytes
        self._max_bytes = settings.stt_max_audio_bytes
        self._min_duration = settings.stt_min_duration_seconds
        self._max_duration = settings.stt_max_duration_seconds
        self._prompt_max_tokens = settings.stt_prompt_max_tokens
        # Khóa chỉ dùng lúc dựng client, không lưu dạng chuỗi trong adapter.
        self._client: Any = (
            client
            if client is not None
            else groq.AsyncGroq(
                api_key=settings.stt_api_key.get_secret_value(),
                timeout=settings.stt_timeout_seconds,
                max_retries=settings.stt_max_retries,
            )
        )

    def __repr__(self) -> str:
        return f"GroqSpeechToText(model={self._model!r})"

    @property
    def provider(self) -> str:
        """Tên provider."""
        return "groq"

    async def transcribe(
        self,
        audio: bytes,
        *,
        language: SttLanguage,
        prompt: str | None = None,
    ) -> SttResult:
        """Nhận dạng `audio`; lỗi provider thành `ExternalProviderError`, audio xấu thành 400."""
        audio_format = validate_audio(audio, min_bytes=self._min_bytes, max_bytes=self._max_bytes)
        kwargs: dict[str, Any] = {
            "file": (f"answer.{audio_format}", audio),
            "model": self._model,
            "language": language,
            "response_format": "verbose_json",
            "temperature": 0.0,
            "timestamp_granularities": ["segment"],
        }
        trimmed = trim_glossary(prompt or "", max_tokens=self._prompt_max_tokens)
        if trimmed:
            kwargs["prompt"] = trimmed

        started = time.perf_counter()
        try:
            response = await self._client.audio.transcriptions.create(**kwargs)
        except groq.APIError as error:
            code = _map_error(error)
            self._log_error(code, started)
            raise ExternalProviderError(_ERROR_MESSAGES[code], code=code) from None
        result = self._build_result(response)
        logger.info(
            "stt_call",
            extra={
                "event": "stt_call",
                "call": "stt.transcribe",
                "model": self._model,
                "latency_ms": round((time.perf_counter() - started) * 1000),
            },
        )
        return result

    def _build_result(self, response: Any) -> SttResult:
        """Đọc phản hồi verbose_json và áp các ngưỡng thời lượng, lời nói."""
        raw_duration = _read(response, "duration")
        duration = float(raw_duration) if raw_duration is not None else None
        if duration is not None and duration < self._min_duration:
            raise InputValidationError(
                "Đoạn ghi âm quá ngắn, hãy trả lời dài hơn.", code="audio_too_short"
            )
        if duration is not None and duration > self._max_duration:
            raise InputValidationError(
                f"Đoạn ghi âm dài quá {self._max_duration:g} giây, hãy trả lời ngắn gọn hơn.",
                code="audio_too_long",
            )
        text = str(_read(response, "text") or "").strip()
        if not text:
            raise InputValidationError(
                "Không nhận ra lời nói trong đoạn ghi âm, hãy ghi âm lại.", code="audio_no_speech"
            )
        language = _read(response, "language")
        return SttResult(
            text=text,
            language=str(language) if language is not None else None,
            duration_s=duration,
            segments=_to_segments(_read(response, "segments")),
            model_id=self._model,
        )

    def _log_error(self, code: str, started: float) -> None:
        """Log lỗi chỉ với mã lỗi, model và độ trễ (không có nội dung lỗi của SDK)."""
        logger.warning(
            "stt_error",
            extra={
                "event": "stt_error",
                "call": "stt.transcribe",
                "model": self._model,
                "error_code": code,
                "latency_ms": round((time.perf_counter() - started) * 1000),
            },
        )
