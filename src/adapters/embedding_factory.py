"""Chọn adapter embedding theo cấu hình."""

from src.adapters.fake_embedding import FakeEmbeddingClient
from src.adapters.fastembed_embedding import FastEmbedEmbeddingClient
from src.core.config import Settings
from src.core.errors import ConfigurationError
from src.ports.embedding import EmbeddingClient


def build_embedding_client(settings: Settings) -> EmbeddingClient:
    """Tạo EmbeddingClient theo `settings.embedding_provider`."""
    if settings.embedding_provider == "fastembed":
        return FastEmbedEmbeddingClient(
            settings.embedding_model,
            cache_dir=settings.embedding_cache_dir,
            batch_size=settings.embedding_batch_size,
        )
    if settings.embedding_provider == "fake":
        return FakeEmbeddingClient()
    raise ConfigurationError("embedding_provider chưa được cấu hình (đang là 'unconfigured').")
