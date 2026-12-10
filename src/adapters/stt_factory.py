"""Chọn adapter STT theo cấu hình."""

from pydantic import SecretStr

from src.adapters.groq_stt import GroqSpeechToText
from src.core.config import Settings
from src.core.errors import ConfigurationError
from src.ports.stt import SpeechToText

_SUPPORTED_PROVIDERS = ("groq",)


def build_stt_client(settings: Settings, *, api_key: SecretStr | None = None) -> SpeechToText:
    """Tạo SpeechToText theo `settings.stt_provider` (có thể ghi đè `api_key` cho BYOK)."""
    effective = (
        settings if api_key is None else settings.model_copy(update={"stt_api_key": api_key})
    )
    provider = effective.stt_provider
    if provider == "unconfigured" and api_key is not None:
        provider = "groq"
    if provider == "groq":
        return GroqSpeechToText(effective)
    if provider == "unconfigured":
        raise ConfigurationError("stt_provider chưa được cấu hình (đang là 'unconfigured').")
    raise ConfigurationError(
        f"stt_provider không hợp lệ, giá trị hỗ trợ: {', '.join(_SUPPORTED_PROVIDERS)}."
    )
