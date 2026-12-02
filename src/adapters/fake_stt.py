"""Adapter STT giả lập cho test và chạy cục bộ: trả kết quả theo kịch bản xếp sẵn.

Không gọi mạng, không log nội dung, không giữ bytes audio (chỉ ghi độ dài) để test kiểm tham số
gọi mà vẫn đúng nguyên tắc audio chỉ nằm trong RAM của lời gọi.
"""

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass

from src.ports.stt import SttLanguage, SttResult, validate_audio

_FAKE_MIN_AUDIO_BYTES = 1
_FAKE_MAX_AUDIO_BYTES = 25 * 1024 * 1024


@dataclass(frozen=True)
class FakeSttCall:
    """Bản ghi một lời gọi tới FakeSpeechToText (không chứa bytes audio)."""

    language: SttLanguage
    prompt: str | None
    audio_len: int


class FakeSpeechToText:
    """STT giả: hàng đợi FIFO gồm `SttResult`, chuỗi văn bản hoặc ngoại lệ."""

    def __init__(
        self,
        responses: Sequence[SttResult | str | Exception] = (),
        *,
        model_id: str = "fake-stt-v1",
    ) -> None:
        self._queue: deque[SttResult | str | Exception] = deque(responses)
        self._model_id = model_id
        self._calls: list[FakeSttCall] = []

    @property
    def provider(self) -> str:
        """Tên provider."""
        return "fake"

    @property
    def calls(self) -> list[FakeSttCall]:
        """Bản sao danh sách lời gọi theo thứ tự."""
        return list(self._calls)

    async def transcribe(
        self,
        audio: bytes,
        *,
        language: SttLanguage,
        prompt: str | None = None,
    ) -> SttResult:
        """Kiểm audio, rồi trả kết quả kế tiếp trong hàng đợi hoặc raise ngoại lệ đã xếp."""
        validate_audio(audio, min_bytes=_FAKE_MIN_AUDIO_BYTES, max_bytes=_FAKE_MAX_AUDIO_BYTES)
        if not self._queue:
            raise RuntimeError("FakeSpeechToText hết kịch bản phản hồi.")
        self._calls.append(FakeSttCall(language=language, prompt=prompt, audio_len=len(audio)))
        item = self._queue.popleft()
        if isinstance(item, Exception):
            raise item
        if isinstance(item, str):
            return SttResult(
                text=item,
                language=language,
                duration_s=None,
                segments=(),
                model_id=self._model_id,
            )
        return item
