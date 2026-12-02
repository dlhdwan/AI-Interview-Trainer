"""Chọn adapter STT theo cấu hình."""

from src.adapters.groq_stt import GroqSpeechToText
from src.core.config import Settings
from src.core.errors import ConfigurationError
from src.ports.stt import SpeechToText

_SUPPORTED_PROVIDERS = ("groq",)


def build_stt_client(settings: Settings) -> SpeechToText:
    """Tạo SpeechToText theo `settings.stt_provider` (FakeSpeechToText do test tự dựng)."""
    if settings.stt_provider == "groq":
        return GroqSpeechToText(settings)
    if settings.stt_provider == "unconfigured":
        raise ConfigurationError("stt_provider chưa được cấu hình (đang là 'unconfigured').")
    raise ConfigurationError(
        f"stt_provider không hợp lệ, giá trị hỗ trợ: {', '.join(_SUPPORTED_PROVIDERS)}."
    )
