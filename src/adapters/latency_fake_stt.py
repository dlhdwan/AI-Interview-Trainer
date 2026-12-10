"""Adapter STT giả có độ trễ, chỉ dùng cho load test và quét bảo mật (`STT_PROVIDER=fake`).

Mỗi lời gọi ngủ `latency_ms` mili giây rồi trả một transcript cố định không có thông tin cá nhân.
Không giữ hàng đợi hay bytes audio (chỉ kiểm hợp lệ rồi bỏ), nên nhiều phiên dùng chung an toàn.
Cấm dùng ở production: `Settings` và `stt_factory` đều chặn.
"""

import asyncio

from src.ports.stt import SttLanguage, SttResult, validate_audio

_MIN_AUDIO_BYTES = 1
_MAX_AUDIO_BYTES = 25 * 1024 * 1024
_FIXED_TRANSCRIPT = (
    "Em chia dữ liệu thành tập huấn luyện và tập kiểm thử trước khi chuẩn hóa, "
    "để tránh rò rỉ thông tin từ tập kiểm thử vào mô hình."
)


class LatencyFakeSTT:
    """STT giả: ngủ rồi trả transcript cố định."""

    def __init__(self, *, latency_ms: int = 300, model_id: str = "latency-fake-stt-v1") -> None:
        self._latency_s = max(0, latency_ms) / 1000
        self._model_id = model_id

    @property
    def provider(self) -> str:
        """Tên provider."""
        return "fake"

    async def transcribe(
        self,
        audio: bytes,
        *,
        language: SttLanguage,
        prompt: str | None = None,
    ) -> SttResult:
        """Kiểm audio (kích thước, định dạng), ngủ rồi trả transcript cố định."""
        validate_audio(audio, min_bytes=_MIN_AUDIO_BYTES, max_bytes=_MAX_AUDIO_BYTES)
        await asyncio.sleep(self._latency_s)
        return SttResult(
            text=_FIXED_TRANSCRIPT,
            language=language,
            duration_s=None,
            segments=(),
            model_id=self._model_id,
        )
