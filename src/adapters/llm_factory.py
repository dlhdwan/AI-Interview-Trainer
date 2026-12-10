"""Chọn adapter LLM theo cấu hình."""

from pydantic import SecretStr

from src.adapters.gemini_llm import GeminiLLMClient
from src.core.config import Settings
from src.core.errors import ConfigurationError
from src.ports.llm import LLMClient

_SUPPORTED_PROVIDERS = ("gemini",)


def build_llm_client(settings: Settings, *, api_key: SecretStr | None = None) -> LLMClient:
    """Tạo LLMClient theo `settings.llm_provider` (có thể ghi đè `api_key` cho BYOK)."""
    effective = (
        settings if api_key is None else settings.model_copy(update={"llm_api_key": api_key})
    )
    provider = effective.llm_provider
    if provider == "unconfigured" and api_key is not None:
        provider = "gemini"
    if provider == "gemini":
        return GeminiLLMClient(effective)
    if provider == "unconfigured":
        raise ConfigurationError("llm_provider chưa được cấu hình (đang là 'unconfigured').")
    raise ConfigurationError(
        f"llm_provider không hợp lệ, giá trị hỗ trợ: {', '.join(_SUPPORTED_PROVIDERS)}."
    )
