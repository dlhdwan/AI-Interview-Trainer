"""Chọn adapter LLM theo cấu hình."""

from src.adapters.gemini_llm import GeminiLLMClient
from src.core.config import Settings
from src.core.errors import ConfigurationError
from src.ports.llm import LLMClient

_SUPPORTED_PROVIDERS = ("gemini",)


def build_llm_client(settings: Settings) -> LLMClient:
    """Tạo LLMClient theo `settings.llm_provider` (FakeLLM cần kịch bản nên không qua factory)."""
    if settings.llm_provider == "gemini":
        return GeminiLLMClient(settings)
    if settings.llm_provider == "unconfigured":
        raise ConfigurationError("llm_provider chưa được cấu hình (đang là 'unconfigured').")
    raise ConfigurationError(
        f"llm_provider không hợp lệ, giá trị hỗ trợ: {', '.join(_SUPPORTED_PROVIDERS)}."
    )
